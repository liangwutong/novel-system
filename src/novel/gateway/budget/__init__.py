"""Shared endpoint quotas, protected per-book reserves and metered recovery."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from novel.prompts.compile.model import canonical
from novel.prompts.routes import FLASH, archived, primary, streaming

from .flash import (
    DeepSeekPolicy,
    FlashPolicy,
    deepseek_estimate,
    deepseek_policy,
    flash_estimate,
    flash_policy,
)
from .ledger import Ledger
from .rates import Balance, BudgetError, Limits, Policy, Price, Reservation, Wait, require, timeouts
from .window import DUAL_PROBE, PROBE, DeepSeekWindow, FlashBalance, FlashWindow

__all__ = [
    "DUAL_PROBE",
    "DeepSeekWindow",
    "FlashWindow",
    "FlashBalance",
    "Accounting",
    "Balance",
    "BudgetError",
    "Ledger",
    "Limits",
    "Policy",
    "Price",
    "Reservation",
    "Unaccepted",
    "Wait",
    "deepseek_estimate",
    "deepseek_policy",
    "flash_estimate",
    "flash_policy",
    "timeouts",
]


class Unaccepted(Exception):
    """Transport attestation of definite refusal, never a timeout or dropped connection."""

    def __init__(self, reason, *, retry_after=0):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class Accounting:
    ledger: Ledger
    policies: tuple[Policy, ...]
    protected_fen: int = 0
    lookup: Callable | None = None
    replace_unknown: bool = False
    flash_window: FlashWindow | None = None

    def policy_for(self, route):
        eligible = [p for p in self.policies if p.provider == route.provider]
        if route.provider == "deepseek" and not archived():
            eligible = [
                p for p in eligible if isinstance(p, DeepSeekPolicy) and p.model == route.model
            ]
        else:
            eligible = [p for p in eligible if not isinstance(p, DeepSeekPolicy)]
        require(len(eligible) == 1, "missing_profile")
        return eligible[0]

    def request(self, job, packet, budget_fen):
        req = job.request
        logical = sha256(
            canonical([req.run_id, req.task_id, req.request_id, job.step]).encode()
        ).hexdigest()
        wire = packet.wire
        return Reservation(
            req.book_id,
            logical,
            packet.frozen.fingerprint,
            job.attempt,
            wire.input_bound,
            wire.route.max_output,
            budget_fen,
            self.protected_fen,
            job.optional,
            timeouts(wire.key).total,
        )

    def admit(
        self,
        job,
        packet,
        budget_fen,
        runtime,
        *,
        supersede=False,
        no_intent=False,
        project_fen=None,
    ):
        require(self.ledger.runtime is runtime, "ledger_scope")
        policy = self.policy_for(packet.wire.route)
        if runtime.scope.space in ("live", "production"):
            if isinstance(policy, DeepSeekPolicy):
                require(
                    isinstance(self.flash_window, DeepSeekWindow)
                    and policy.account == "deepseek-live",
                    "flash_tariff",
                )
                if job.request.book_id == DUAL_PROBE:
                    wire = packet.wire
                    require(
                        wire.key.mode == "main"
                        and wire.route == primary(wire.key)
                        and wire.stream == streaming(wire.key),
                        "flash_probe",
                    )
            else:
                require(
                    packet.wire.route.model == FLASH and isinstance(policy, FlashPolicy),
                    "flash_tariff",
                )
        request = self.request(job, packet, budget_fen)
        self.ledger.reserve(
            policy,
            request,
            replace_unknown=supersede and self.replace_unknown,
            no_intent=no_intent,
            project_fen=project_fen if isinstance(policy, DeepSeekPolicy) else None,
            window=self.flash_window,
            probe=(job.request.task_id, packet.wire.key.card, job.purpose)
            if request.book in (PROBE, DUAL_PROBE) and runtime.scope.space == "live"
            else None,
        )
        return request
