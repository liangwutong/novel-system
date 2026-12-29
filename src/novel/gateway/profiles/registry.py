"""Book-local model bindings and short-lived evidence from committed probes."""

import json
import re
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from functools import cache
from hashlib import sha256

from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.probes import lookup, seam
from novel.prompts import RoundKey, Route, load_registry
from novel.prompts.compile.model import canonical
from novel.prompts.routes import (
    FLASH,
    NOTICE,
    PRO,
    PRO_REFERENCE,
    REFERENCE,
    allows,
    archived,
    current_plan,
    primary,
    streaming,
)
from novel.workflow import graph
from novel.workflow.lease import LeaseService

_REPROBE = {"book", "volume", "resume", "daily"}
_STOP = {"drift", "parameters", "revoked", "type", "seam"}


def voice_book(book):
    """An independent DeepSeek trial workbook cannot share a D01 book identity."""
    return bool(re.fullmatch(r"DeepSeekVoice_[0-9a-f]{32}", book))


class ProfileError(PermissionError):
    """Safe diagnostics. No endpoint payloads, account aliases or credentials."""


def _check(value, cause):
    if not value:
        raise ProfileError(cause)


def _digest(text):
    return sha256(text.encode()).hexdigest()


def _pin(s):
    return type(s) is str and re.fullmatch("[a-f0-9]{64}", s) is not None


@cache
def _templates(key, route):
    templates = load_registry()
    return tuple(
        templates.resolve(key, external=flag, route=route).digest for flag in (False, True)
    )


@cache
def _attachments(key, route):
    """Name each reviewed choice, so changing its text invalidates the same slot."""
    source = load_registry(key)
    if key.card == "P05":
        names = [None, *(c for c in source.cards if c.startswith("S"))]
        return {
            source.resolve(
                key,
                route=route,
                addons=(name,) if name else (),
                external=source.rounds[key].external == "required",
            ).digest: name
            for name in names
        }
    return {
        source.resolve(key, route=route, focus=focus).digest: focus
        for focus in (None, *source.questions)
    }


@dataclass(frozen=True, slots=True)
class Profile:
    scope: Scope
    book_id: str
    key: RoundKey
    route: Route
    receiver: Receiver
    endpoint: str
    account: str = field(repr=False)
    purpose: str
    template: str
    contract: str
    version: str
    stream: bool = False
    tools: tuple[str, ...] = ()
    credential_ref: str | None = field(default=None, repr=False)

    plan: str | None = field(
        init=False, default_factory=lambda: None if archived() else current_plan()
    )

    def __post_init__(self):
        provider = self.route.provider
        if provider == "google":
            from novel.gateway.providers.gemini import valid_endpoint
            from novel.prompts.routes import ARGON, CARBON

            _check(
                valid_endpoint(self.endpoint)
                and self.receiver.region == "global"
                and self.version in (ARGON, CARBON),
                "invalid_profile",
            )
        ref = (
            f"novel/{self.scope.space}/gateway/{provider}"
            if self.scope.space in ("live", "production")
            else None
        )
        _check(
            self.credential_ref == ref
            and self.receiver.provider == provider
            and self.purpose in ("probe", "writer", "review", "summary", "planning")
            and type(self.account) is str
            and self.account.isprintable()
            and self.account.strip()
            and self.account.strip() == self.account
            and re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_-]+)*", self.endpoint)
            and self.version == self.route.model
            and type(self.stream) is bool
            and (self.plan is None or self.stream is streaming(self.key))
            and type(self.tools) is tuple
            and _pin(self.template)
            and _pin(self.contract),
            "invalid_profile",
        )

    @property
    def isolated_trial(self):
        if self.key != RoundKey("W04", "trial"):
            return False
        if self.plan is None:
            return self.route.model == FLASH and self.book_id.startswith("FlashVoice_")
        if self.plan == "deepseek" and voice_book(self.book_id):
            return self.scope.space in ("replay", "live")
        prefix = {"deepseek": "DeepSeekVoice_", "gemini": "GeminiVoice_"}[self.plan]
        return self.scope.space == "replay" and self.book_id.startswith(prefix)

    @property
    def variant(self):
        if (self.purpose == "writer" and self.key.card == "W04") or (
            self.purpose == "planning" and self.key == RoundKey("P07", "merge")
        ):
            local, external = _templates(self.key, self.route)
            _check(self.template in (local, external), "invalid_template")
            return self.template == external
        return False

    @property
    def slot(self):
        parts = [self.key.card, self.key.mode, self.purpose, self.variant]
        if self.tools and (self.key.card == "B03" or self.key == RoundKey("L05", "gather")):
            parts.append(self.tools)
        if self.plan and (
            self.key.card in ("P05", "L02")
            or (self.key.card == "L06" and self.key.mode in ("batch", "merge"))
        ):
            attachments = _attachments(self.key, self.route)
            _check(self.template in attachments, "invalid_template")
            if name := attachments[self.template]:
                parts.append(name)
        slot = canonical(parts)
        # A failed candidate probe must never replace the primary probe's identity.
        if self.purpose == "probe" and self.route != primary(self.key):
            return slot + ":" + self.route.provider
        return slot

    @property
    def _metadata(self):
        data = asdict(self)
        if self.plan is None:
            del data["plan"]
        data["account"] = _digest(self.account)
        if self.route.provider == "google":
            data["announced"] = {
                "source": "https://docs.cloud.google.com/gemini/platform/models/model-versions",
                "release": self.route.model,
                "snapshot": False,
            }
        if self.route.model == FLASH:
            data["announced"] = {"source": NOTICE, "release": REFERENCE, "snapshot": False}
        if self.plan and self.route.model == PRO:
            data["announced"] = {
                "source": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing",
                "release": PRO_REFERENCE,
                "snapshot": False,
            }
        return data

    @property
    def body(self):
        return canonical(self._metadata)

    @property
    def fingerprint(self):
        return _digest(self.body)

    @property
    def mode(self):
        # A probe proves service behavior. It grants no role, schema or template.
        data = self._metadata
        for name in ("key", "template", "contract", "purpose"):
            del data[name]
        del data["receiver"]["role"]
        return _digest(canonical(data))


@dataclass(frozen=True, slots=True)
class Capability:
    mode: str
    receipt_id: str
    profile: str
    packet: str
    model: str
    issued: datetime
    expires: datetime


def _answer(key, text, book=""):
    if book.startswith("FlashObject_"):
        from novel.gateway.probes import objects

        case = next(
            (
                c
                for c in objects.CASES
                if book.startswith("FlashObject_" + c + "_") and book == objects.book(c)
            ),
            None,
        )
        return bool(case and objects.schema(case).key == key and objects.answer(case, text))
    if key == RoundKey("W01"):
        from novel.gateway.approval.document import Verdicts

        try:
            verdict = Verdicts.model_validate_json(text)
        except ValueError:
            return False
        return verdict.model_dump() == {"条目": [{"范围": "件1", "决定": "可发送"}]}
    if key == RoundKey("P07"):
        # T03 already accepted the strict schema, but a permissive business check
        # must not certify an unrelated chapter.
        from .probes import ChapterProbe

        try:
            value = ChapterProbe.model_validate_json(text)
        except ValueError:
            return False
        return value.章号 == 1 and value.行动 == "沈禾亲手将原账册交给许川。"
    if key == RoundKey("W04") or (key == RoundKey("W04", "trial") and voice_book(book)):
        return text == "春雨"
    from . import story

    return story.answer(key, text, book)


class Registry:
    def __init__(self, service: LeaseService):
        self.service = service
        self.db = service.db
        self.book = service.book
        self.clock = service.runtime.clock

    def _scope(self, p):
        _check(
            type(p) is Profile
            and p.scope == self.service.runtime.scope
            and p.book_id == self.book
            and p.plan == (None if archived() else current_plan()),
            "profile_scope",
        )

    def _lookup(self, c, slot, chapter):
        return c.execute(
            """SELECT * FROM profile_bindings WHERE book_id=? AND slot=COALESCE(
               (SELECT binding FROM profile_switches WHERE book_id=? AND slot=?
                AND first_chapter<=? ORDER BY service DESC LIMIT 1),?)
               AND first_chapter<=? ORDER BY first_chapter DESC LIMIT 1""",
            (self.book, self.book, slot, chapter, slot, chapter),
        ).fetchone()

    def _slot_for(self, c, p, chapter):
        # Keep the first probe and its receipt intact. An explicitly staged
        # receiver with a different physical mode must prove its own capability.
        slot = p.slot
        if p.plan and p.purpose == "probe":
            first = self._lookup(c, slot, chapter)
            if first and first["mode"] != p.mode:
                return slot + ":" + p.mode
        return slot

    def _binding(self, c, p, chapter):
        current = graph.next_chapter(c, self.book)
        _check(
            type(chapter) is int
            and (chapter == current or (chapter == 0 and (current == 1 or p.purpose == "probe"))),
            "chapter_boundary",
        )
        # The optional L08 variant must match every other field of the base profile.
        if p.variant:
            base = replace(p, template=_templates(p.key, p.route)[0])
            local = self._binding(c, base, chapter)
            _check(local and _pin(local["authorization"]), "base_profile_required")
        row = self._lookup(c, self._slot_for(c, p, current), current)
        if row:
            _check(
                row["fingerprint"] == p.fingerprint
                and row["body"] == p.body
                and row["mode"] == p.mode,
                "profile_changed",
            )
        return row

    def freeze(self, profile: Profile, chapter: int, *, authorization=None):
        """Trusted setup only. No in-place editing or implicit book migration."""
        self._scope(profile)
        if profile.plan and voice_book(self.book):
            _check(
                profile.plan == "deepseek"
                and (
                    (profile.key == RoundKey("W01") and profile.purpose in ("review", "probe"))
                    or (profile.isolated_trial and profile.purpose in ("writer", "probe"))
                )
                and not profile.tools,
                "trial_scope",
            )
        _check(
            (
                allows(profile.key, profile.route)
                or lookup.eligible(profile.key, profile.route, profile.purpose)
                or seam.eligible(profile)
            )
            and (
                profile.purpose == "probe"
                or profile.route == primary(profile.key)
                or (
                    profile.isolated_trial
                    and (
                        profile.template == _templates(profile.key, profile.route)[0]
                        or (
                            profile.plan == "deepseek"
                            and voice_book(profile.book_id)
                            and profile.variant
                        )
                    )
                    and profile.purpose == "writer"
                    and profile.stream
                    and not profile.tools
                )
            ),
            "migration_required",
        )
        _check(
            authorization is None if profile.purpose == "probe" else _pin(authorization),
            "role_authorization",
        )

        def bind(c):
            row = self._binding(c, profile, chapter)
            if row:
                _check(row["authorization"] == authorization, "role_changed")
                return
            c.execute(
                "INSERT INTO profile_bindings VALUES(?,?,?,?,?,?,?)",
                (
                    self.book,
                    self._slot_for(c, profile, graph.next_chapter(c, self.book)),
                    graph.next_chapter(c, self.book),
                    profile.fingerprint,
                    profile.mode,
                    profile.body,
                    authorization,
                ),
            )

        self.db.write(bind)

    def validate(self, profile: Profile, packet):
        self._scope(profile)
        p, wire, compiled = profile, packet.wire, packet.compiled
        if p.route.provider == "google":
            from novel.gateway.providers.gemini import url

            endpoint = url(p.endpoint, p.route.model, p.stream)
        else:
            endpoint = p.endpoint + "/chat/completions"
        raw = json.loads(packet.frozen.data)
        context = raw["context"]
        base = compiled
        if packet.original is not None:
            base = packet.original.compiled
            _check(
                packet.correction
                and packet.correction.prompt == compiled
                and compiled.template
                == load_registry(base.template.key).format_retry(base.template, reason="structure")
                and not compiled.tools
                and context.get("correction_of") == packet.original.frozen.fingerprint,
                "repair_profile",
            )
        _check(
            p.key == compiled.template.key == wire.key
            and p.route == compiled.template.route == wire.route
            and endpoint == wire.url == context["url"]
            and p.stream == wire.stream
            and p.tools == base.tools
            and p.purpose == compiled.purpose == context["purpose"]
            and p.receiver == compiled.receiver
            and context["receiver"] == asdict(p.receiver)
            and tuple(context["permission"]) == packet.permissions
            and p.template == base.template.digest
            and compiled.template.digest == context["template"]
            and p.contract == _digest(compiled.output_format) == context["contract"]
            and context.get("profile") == p.fingerprint
            and context["compiled"] == compiled.fingerprint
            and context["snapshot"]["book_id"] == p.book_id
            and context["scope"] == p.scope.space
            and raw["body"].encode() == wire.body,
            "profile_packet",
        )

    def _state(self, c, p):
        return c.execute(
            "SELECT * FROM profile_state WHERE book_id=? AND mode=?", (self.book, p.mode)
        ).fetchone()

    def _active(self, c, p, chapter):
        row = self._binding(c, p, chapter)
        _check(row is not None, "unbound_profile")
        if p.purpose != "probe":
            _check(_pin(row["authorization"]), "role_authorization")
        return self._floor(c, p)

    def _floor(self, c, p):
        state = self._state(c, p)
        _check(not state or state["reason"] not in _STOP, "profile_paused")
        return state["floor"] if state else 0

    def _cap(self, c, p, floor):
        row = c.execute(
            """SELECT a.*, r.committed_utc FROM profile_capabilities a
               JOIN receipts r USING(book_id,receipt_id)
               JOIN profile_bindings p ON p.book_id=a.book_id AND p.mode=a.mode
                    AND p.fingerprint=a.profile AND p.authorization IS NULL
               JOIN task_calls t ON t.book_id=r.book_id AND t.task_id=r.task_id
                    AND t.input_sha256=a.packet AND t.state='complete'
               WHERE a.book_id=? AND a.mode=? AND a.receipt_id>? AND r.operation='dispatch'
               ORDER BY a.receipt_id DESC LIMIT 1""",
            (self.book, p.mode, floor),
        ).fetchone()
        _check(row and row["model"] == p.version, "probe_required")
        issued = datetime.fromisoformat(row["committed_utc"])
        expires = issued + timedelta(days=1)
        now = self.clock.utc_now()
        _check(issued <= now, "probe_not_yet_valid")
        _check(now < expires, "probe_expired")
        return Capability(
            p.mode,
            str(row["receipt_id"]),
            row["profile"],
            row["packet"],
            row["model"],
            issued,
            expires,
        )

    def require(self, profile: Profile, chapter: int, *, connection=None) -> Capability | None:
        self._scope(profile)

        def read(c):
            floor = self._active(c, profile, chapter)
            if profile.purpose == "probe":
                return None
            return self._cap(c, profile, floor)

        return read(connection) if connection is not None else self.db.read(read)

    def issue(self, profile: Profile, packet, delivery) -> Capability:
        """Only a T05 accepted and committed probe can create evidence."""
        from novel.gateway.dispatch import journal

        self.validate(profile, packet)
        receipt = delivery.receipt
        _check(
            profile.purpose == "probe"
            and receipt.operation == "dispatch"
            and receipt.actual.book_id == self.book
            and delivery.material == packet.compiled.fingerprint
            and delivery.fingerprint == packet.frozen.fingerprint,
            "probe_only",
        )
        row = self.db.read(
            lambda c: c.execute(
                """SELECT r.task_id,t.result_ref FROM receipts r JOIN tasks t USING(book_id,task_id)
               WHERE r.book_id=? AND r.operation='dispatch' AND r.receipt_id=?
               AND r.request_id=? AND r.input_sha256=? AND r.space=? AND r.subject=?
               AND r.config_fingerprint=? AND r.actual=? AND t.state='done'""",
                (
                    self.book,
                    receipt.receipt_id,
                    receipt.request_id,
                    receipt.input_sha256,
                    profile.scope.space,
                    profile.scope.subject,
                    profile.scope.config_fingerprint,
                    receipt.actual.snapshot_id,
                ),
            ).fetchone()
        )
        _check(row, "probe_receipt")
        call = self.service.latest(row["task_id"])
        _check(
            call
            and call.state == "complete"
            and call.result_ref == row["result_ref"]
            and call.input_sha256 == delivery.fingerprint,
            "probe_attempt",
        )
        saved = journal.load(self.db, call)
        _check(
            saved
            and saved.key == profile.key
            and saved.status == "accepted"
            and saved.fingerprint == delivery.material
            and saved.result.status == "ok"
            and saved.result.model == profile.version
            and saved.result.usage
            and saved.result.request_id
            and saved.result.reply
            and saved.result.reply.finish_reason == "stop"
            and _answer(saved.key, saved.result.reply.content, self.book),
            "probe_response",
        )
        chapter = json.loads(packet.frozen.data)["locator"]["chapter"]

        def store(c):
            floor = self._active(c, profile, chapter)
            _check(int(receipt.receipt_id) > floor, "probe_retired")
            c.execute(
                """INSERT INTO profile_capabilities VALUES(?,?,?,?,?,?)
                         ON CONFLICT(book_id,receipt_id) DO NOTHING""",
                (
                    self.book,
                    receipt.receipt_id,
                    profile.mode,
                    profile.fingerprint,
                    delivery.fingerprint,
                    profile.version,
                ),
            )
            cap = self._cap(c, profile, floor)
            _check(
                cap.receipt_id == receipt.receipt_id
                and cap.profile == profile.fingerprint
                and cap.packet == delivery.fingerprint,
                "probe_superseded",
            )
            return cap

        return self.db.write(store)

    def _event(self, profile, reason, request_id=None, *, expired_for=None):
        self._scope(profile)

        def change(c):
            if expired_for is not None:
                # Recheck under the write lock. A concurrent renewal must not
                # be retired by a worker still acting on yesterday's evidence.
                try:
                    return self.require(profile, expired_for, connection=c)
                except ProfileError as exc:
                    if str(exc) not in ("probe_required", "probe_expired"):
                        raise
            row = self._state(c, profile)
            if row and row["reason"] in _STOP:
                return
            if request_id is not None and (
                not row or not row["first_miss"] or row["first_miss"] == request_id
            ):
                c.execute(
                    """INSERT INTO profile_state(book_id,mode,first_miss) VALUES(?,?,?)
                             ON CONFLICT(book_id,mode) DO UPDATE SET first_miss=excluded.first_miss""",
                    (self.book, profile.mode, request_id),
                )
                return
            c.execute(
                """INSERT INTO profile_state(book_id,mode,floor,reason)
                         VALUES(?,?,(SELECT COALESCE(MAX(receipt_id),0) FROM receipts),?)
                         ON CONFLICT(book_id,mode) DO UPDATE SET floor=excluded.floor,
                         reason=excluded.reason""",
                (self.book, profile.mode, reason),
            )

        return self.db.write(change)

    def invalidate(self, profile, event, *, expired_for=None):
        _check(event in _STOP or event in _REPROBE, "unknown_profile_event")
        _check(expired_for is None or event == "daily", "unknown_profile_event")
        return self._event(profile, event, expired_for=expired_for)

    def miss(self, profile, request_id):
        _check(type(request_id) is str and request_id.strip(), "invalid_probe_id")
        self._event(profile, "seam", _digest(request_id))

    def hit(self, profile):
        """Only after an independently accepted seam check, not an endpoint probe."""
        self._scope(profile)

        def clear(c):
            c.execute(
                "UPDATE profile_state SET first_miss=NULL WHERE book_id=? AND mode=?",
                (self.book, profile.mode),
            )

        self.db.write(clear)
