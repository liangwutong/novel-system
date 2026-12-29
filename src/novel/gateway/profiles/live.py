"""One authorized model account. The gateway owns all physical sends and retries."""

import asyncio
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from novel.core.runtime import Scope
from novel.gateway.budget import DeepSeekPolicy, Policy, Unaccepted, timeouts
from novel.prompts.routes import archived, current_plan

from .registry import Profile


@dataclass(frozen=True, slots=True)
class Grant:
    """Explicit approval from the operator, never constructed from model output or dotenv."""

    profile: Profile
    policy: Policy = field(repr=False)
    budget_fen: int
    expires: datetime
    evidence: str

    def verify(self, config, profile, active):
        # Receiver includes region, logging, retention and cache policy.
        if not (
            profile == self.profile
            and (
                (archived() and profile.plan is None)
                or (
                    profile.plan == config.model_plan == current_plan() == "deepseek"
                    and profile.endpoint == "https://api.deepseek.com"
                    and profile.receiver.role == profile.key.card
                    and type(self.policy) is DeepSeekPolicy
                    and self.policy.model == profile.route.model
                )
            )
            and config.space in ("live", "production")
            and config.subject == f"{config.space}:uid:{os.geteuid()}"
            and profile.scope == Scope(config.space, config.subject, config.fingerprint)
            and profile.purpose in config.gateway.purposes
            and any(
                e.provider == profile.route.provider
                and e.base_url == profile.endpoint
                and e.credential_ref == profile.credential_ref
                for e in config.gateway.endpoints
            )
            # A cache miss may still write the prefix. Reject impossible recipient
            # claims even for book-only inputs, before the credential lookup.
            and (
                profile.route.provider != "deepseek"
                or (profile.receiver.cache and profile.receiver.retention_seconds != 0)
            )
            and self.policy.provider == profile.route.provider
            and self.policy.account == profile.account
            and type(self.budget_fen) is int
            and 0 < self.budget_fen <= config.budget_fen
            and self.expires.tzinfo
            and datetime.now(UTC) < self.expires
            and re.fullmatch("[0-9a-f]{64}", self.evidence)
            and callable(active)
            and active(self) is True
        ):
            raise PermissionError("grant_denied")


def _credential(profile):
    # Only the selected system keychain entry. Never an environment variable or CLI value.
    try:
        result = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                profile.credential_ref,
                "-a",
                profile.account,
                "-w",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
            env={},
        )
        token = result.stdout.rstrip(b"\r\n")
        if token and all(33 <= byte <= 126 for byte in token):
            return token.decode("ascii")
    except (OSError, subprocess.SubprocessError):
        pass
    raise Unaccepted("authentication")


async def _exchange(client, wire, token, seconds):
    """One POST. Only complete SSE events may reach the protocol decoder."""
    frames = []
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    try:
        async with (
            asyncio.timeout(seconds),
            client.stream(
                "POST", wire.url, content=wire.body, headers=headers, follow_redirects=False
            ) as response,
        ):
            status = response.status_code
            if status in (401, 403, 429):
                delay = response.headers.get("retry-after", "")
                raise Unaccepted(
                    {401: "authentication", 403: "permission", 429: "rate_limited"}[status],
                    retry_after=int(delay) if re.fullmatch("[0-9]{1,9}", delay) else 0,
                )
            if status != 200:
                raise ConnectionError("acceptance_unknown")
            if not wire.stream:
                return (await response.aread(),)
            data = []
            response.encoding = "utf-8"
            async for line in response.aiter_lines():
                if "\ufffd" in line:
                    raise ConnectionError("invalid_stream")
                if line.startswith(":"):
                    continue
                if line:
                    data.append(line)
                elif data:
                    frames.append("\n".join(data).encode())
                    data.clear()
            return tuple(frames)
    except (TimeoutError, httpx.HTTPError, OSError):
        # A provider may already be charging. No resend and no false completion.
        if frames:
            return tuple(frames)
    raise ConnectionError("acceptance_unknown")


class LiveTransport:
    def __init__(self, config, grant, active):
        self.config, self.grant, self.active = config, grant, active
        if type(grant) is not Grant:
            raise PermissionError("live_disabled")
        self.authorize(grant.profile)

    def authorize(self, profile):
        if (
            os.environ.get("NOVEL_EXECUTION") != "live"
            or not self.config.gateway.outbound
            or archived()
        ):
            raise PermissionError("live_disabled")
        try:
            self.grant.verify(self.config, profile, self.active)
        except Exception:
            raise PermissionError("grant_denied") from None

    def require_scope(self, config, service):
        p = self.grant.profile
        self.authorize(p)
        if (
            config != self.config.gateway
            or p.scope != service.runtime.scope
            or p.book_id != service.book
        ):
            raise PermissionError("wrong_scope")

    def send(self, profile, wire, deadline):
        def before_post():
            try:
                self.authorize(profile)
            except PermissionError:
                raise Unaccepted("permission") from None

        before_post()
        if (
            wire.url != profile.endpoint + "/chat/completions"
            or wire.key != profile.key
            or wire.route != profile.route
            or wire.stream != profile.stream
        ):
            raise Unaccepted("not_sent")
        token = _credential(profile)
        limits = timeouts(wire.key)

        async def post():
            async with httpx.AsyncClient(
                transport=httpx.AsyncHTTPTransport(trust_env=False, retries=0),
                timeout=httpx.Timeout(limits.idle, connect=limits.connect),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                before_post()
                remaining = (deadline - datetime.now(UTC)).total_seconds()
                if remaining <= 0:
                    raise Unaccepted("not_sent")
                return await _exchange(client, wire, token, min(limits.total, remaining))

        return asyncio.run(post())
