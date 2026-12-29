"""One non-renewable live grant across the whole catalog. No daily budget reset."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from novel.prompts.routes import FLASH, PRO, archived

from .flash import DeepSeekPolicy, FlashPolicy
from .rates import FEN, Balance, require

PROBE = "FlashProbe"
DUAL_PROBE = "DeepSeekProbe"


@dataclass(frozen=True, slots=True)
class FlashWindow:
    start: datetime
    end: datetime
    opened: bool = False

    def __post_init__(self):
        require(
            self.start.utcoffset() is not None
            and self.end.utcoffset() is not None
            and self.end.astimezone(UTC) - self.start.astimezone(UTC) == timedelta(days=30)
            and type(self.opened) is bool,
            "flash_window",
        )

    @property
    def dates(self):
        return [t.astimezone(UTC).isoformat() for t in (self.start, self.end)]


@dataclass(frozen=True, slots=True, kw_only=True)
class DeepSeekWindow(FlashWindow):
    """Both current tariffs draw from one non-renewable authorization."""

    limit_fen: int
    report_fen: int

    def __post_init__(self):
        FlashWindow.__post_init__(self)
        require(
            type(self.limit_fen) is int
            and type(self.report_fen) is int
            and 0 < self.report_fen <= self.limit_fen,
            "deepseek_limits",
        )


@dataclass(frozen=True, slots=True)
class FlashBalance(Balance):
    probe_count: int
    probe_settled: int
    probe_cost: int
    unknown: int
    limit_fen: int
    report_fen: int

    @property
    def remaining(self):
        return max(0, self.limit_fen * FEN - self.held - self.settled)

    @property
    def warn(self):
        return self.settled >= self.report_fen * FEN


def balance(c, window):
    require(isinstance(window, FlashWindow), "flash_window")
    # New proof, same catalog. Bind dates to either set of probes, but never
    # filter the financial totals by model, probe, book, date or grant revision.
    for row in c.execute(
        "SELECT policy FROM model_attempts WHERE book IN (?,?)", (PROBE, DUAL_PROBE)
    ):
        require(json.loads(row[0]).get("window") == window.dates, "flash_window")
    if isinstance(window, DeepSeekWindow):
        probe, limit, report = DUAL_PROBE, window.limit_fen, window.report_fen
    else:
        # Reproduce archived single-model receipts only.
        probe, limit, report = PROBE, 7000, 6000
    return FlashBalance(
        *c.execute(
            """
        SELECT coalesce(sum(held),0),coalesce(sum(charged),0),
               count(*) FILTER(WHERE book=?1),
               count(*) FILTER(WHERE book=?1 AND state='settled'),
               coalesce(sum(charged) FILTER(WHERE book=?1),0),
               coalesce(sum(held) FILTER(WHERE state='unknown'),0)
        FROM model_attempts""",
            (probe,),
        ).fetchone(),
        limit,
        report,
    )


def check(c, policy, window, now, request, probe, amount):
    dual = isinstance(window, DeepSeekWindow)
    require(
        policy.account == "deepseek-live"
        and (
            (dual and isinstance(policy, DeepSeekPolicy) and not archived())
            or (not dual and isinstance(policy, FlashPolicy) and archived())
        ),
        "flash_account",
    )
    state = balance(c, window)
    require(window.start <= now < window.end, "flash_expired")
    require(amount <= state.remaining, "flash_budget_exhausted")
    require(
        not request.optional or state.remaining - amount >= request.protected_fen * FEN, "protected"
    )
    if request.book in (PROBE, DUAL_PROBE):
        require(
            request.book == (DUAL_PROBE if dual else PROBE)
            and state.probe_count == state.probe_settled < 2
            and request.attempt == 1
            and request.input_tokens <= 12000,
            "flash_probe",
        )
        if dual:
            card, model, ceiling = (("W01", FLASH, 12288), ("W04", PRO, 16384))[state.probe_count]
            require(policy.model == model, "flash_probe")
        else:
            card, ceiling = ("W04", "P07")[state.probe_count], 16000
        require(
            probe == (state.probe_count + 1, card, "probe") and request.max_output <= ceiling,
            "flash_probe",
        )
    else:
        require(
            window.opened and state.probe_count == state.probe_settled == 2,
            "flash_probe_required",
        )
