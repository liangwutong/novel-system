"""DeepSeek CNY tariffs. Persist the quote before issuing the physical request."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from novel.prompts.routes import FLASH, PRO

from .rates import Limits, Policy, Price, require

_PEAK = Price(2000, 8000, 40)
_OFF_PEAK = Price(1000, 4000, 20)
_TARIFFS = {
    FLASH: (_OFF_PEAK, _PEAK),
    PRO: (Price(4500, 13500, 150), Price(9000, 27000, 300)),
}


@dataclass(frozen=True, slots=True)
class DeepSeekPolicy(Policy):
    """One exact model and tariff. Not a credential or a FlashWindow grant."""

    model: str = ""
    holidays: tuple[tuple[date, bool], ...] = ()

    def __post_init__(self):
        Policy.__post_init__(self)
        require(
            self.provider == "deepseek"
            and self.model in _TARIFFS
            and self.price == _TARIFFS[self.model][1]
            and self.timezone == "Asia/Shanghai",
            "deepseek_tariff",
        )


def deepseek_policy(model: str, service: Limits, local: Limits, *, account="replay", holidays=None):
    require(model in _TARIFFS, "deepseek_tariff")
    return DeepSeekPolicy(
        account,
        "deepseek",
        service,
        local,
        _TARIFFS[model][1],
        model=model,
        holidays=_calendar(holidays),
    )


@dataclass(frozen=True, slots=True)
class FlashPolicy(Policy):
    holidays: tuple[tuple[date, bool], ...] = ()

    def __post_init__(self):
        Policy.__post_init__(self)
        require(
            self.provider == "deepseek"
            and self.price == _PEAK
            and self.timezone == "Asia/Shanghai",
            "flash_tariff",
        )


def flash_policy(
    service: Limits,
    local: Limits,
    *,
    account="deepseek-live",
    holidays: Mapping[date, bool] | None = None,
) -> Policy:
    """Only explicitly verified weekdays may be classified during possible peak hours."""
    return FlashPolicy(account, "deepseek", service, local, _PEAK, holidays=_calendar(holidays))


def _calendar(holidays):
    days = tuple(holidays.items()) if holidays is not None else ()
    require(all(type(d) is date and type(v) is bool for d, v in days), "holiday_calendar")
    return tuple(sorted(days))


def flash_estimate(inputs: int, outputs: int, *, cached=0, copies=1) -> tuple[int, int]:
    return deepseek_estimate(FLASH, inputs, outputs, cached=cached, copies=copies)


def deepseek_estimate(
    model: str, inputs: int, outputs: int, *, cached=0, copies=1
) -> tuple[int, int]:
    """Off-peak and peak amounts in billionths of a yuan, never a bill."""
    require(
        all(type(n) is int and n >= 0 for n in (inputs, outputs, cached, copies))
        and cached <= inputs
        and copies > 0,
        "estimate",
    )

    def amount(p):
        return copies * (p.estimate(inputs - cached, outputs) + cached * p.cached)

    require(model in _TARIFFS, "deepseek_tariff")
    offpeak, peak = _TARIFFS[model]
    return amount(offpeak), amount(peak)


def _window(start, holidays):
    """Stop at the first actual or possible tariff change, even if both endpoints match."""
    day = start.date()
    while True:
        if day.weekday() < 5 and holidays.get(day) is not True:
            for a, b in ((9, 12), (14, 18)):
                begin = datetime.combine(day, time(a), start.tzinfo)
                end = datetime.combine(day, time(b), start.tzinfo)
                if start < begin:
                    return "off_peak", begin
                if start < end:
                    return "peak" if day in holidays else None, end
        day += timedelta(days=1)


def quote(policy, now):
    if not isinstance(policy, (FlashPolicy, DeepSeekPolicy)):
        return asdict(policy.price)
    model = policy.model if isinstance(policy, DeepSeekPolicy) else FLASH
    band, until = _window(now.astimezone(ZoneInfo(policy.timezone)), dict(policy.holidays))
    return {
        "model": model,
        "peak": asdict(policy.price),
        "off_peak": asdict(_TARIFFS[model][0]),
        "initial": band,
        "until": int(until.timestamp()) * 1000000,
    }


def charge(row, plan, usage, tick, period):
    """Return the charge or None. Preserve the first response interval across late fills."""
    if row["usage"]:
        previous = json.loads(row["usage"])
        require(
            all(getattr(usage, k) == v for k, v in previous.items() if v is not None),
            "conflicting_usage",
        )
    if "period" not in plan:
        plan["period"] = plan["initial"] if row["started"] <= tick < plan["until"] else None
    if period is not None:
        require(plan["period"] in (None, period), "conflicting_period")
        plan["period"] = period
    if not plan["period"] or usage.cached_tokens is None or usage.uncached_tokens is None:
        return None
    require(
        usage.cached_tokens + usage.uncached_tokens == usage.prompt_tokens
        and min(usage.cached_tokens, usage.uncached_tokens, usage.completion_tokens) >= 0
        and usage.prompt_tokens + usage.completion_tokens == usage.total_tokens,
        "conflicting_usage",
    )
    return Price(**plan[plan["period"]]).cost(usage)
