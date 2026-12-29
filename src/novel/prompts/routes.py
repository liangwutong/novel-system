"""Requested model profiles, never claims of measured endpoint capability."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import cache


@dataclass(frozen=True, slots=True)
class Route:
    provider: str
    model: str
    reasoning: str
    max_output: int
    window: int
    format: str


PRO = "deepseek-v4-pro"
PRO_REFERENCE = "DeepSeek-V4-Pro-0813"
FLASH = "deepseek-flash"
_PLAN = ContextVar("model_plan", default="deepseek")


def current_plan():
    return _PLAN.get()


@contextmanager
def model_plan(name):
    """Bind an explicit book scope. Other tasks retain their current plan."""
    if name not in ("deepseek", "gemini"):
        raise ValueError("unknown_model_plan")
    token = _PLAN.set(name)
    try:
        yield
    finally:
        _PLAN.reset(token)


REFERENCE = "DeepSeek-V4.1-Flash-1214"
NOTICE = "https://api-docs.deepseek.com/zh-cn/news/news261214/"
ARGON = "gemini-4-argon"
CARBON = "gemini-4-carbon"
_REPLAY = ContextVar("archived_model_plan", default=None)


def plan_identity():
    return current_plan(), _REPLAY.get()


def archived():
    return _REPLAY.get() is not None


@contextmanager
def flash_replay():
    """Only for replaying archived vectors. No transition from a failed live run."""
    token = _REPLAY.set("flash")
    try:
        yield
    finally:
        _REPLAY.reset(token)


@contextmanager
def compatibility():
    """Explicitly replay the original multi-provider plan. Never entered on failure."""
    token = _REPLAY.set("legacy")
    try:
        yield
    finally:
        _REPLAY.reset(token)


# Architecture §§2.1–2.4. Slots not named here inherit their host, never a fallback.
_PROVIDERS = {
    "q": ("qwen", "qwen4-max", "json_schema"),
    "k": ("kimi", "kimi-k3.1-pro", "json_schema"),
    "d": ("deepseek", "deepseek-v4-pro", "json_object"),
}
_PROFILES = {
    "q4": ("off", 4000, "L04 L05 P04 W02"),
    "q8": ("off", 8000, "I01 L01 V01"),
    "q16": ("high", 16000, "P05 P06 P07 P08 I04 L02 F01 F02 F03"),
    "q32": ("high", 32000, "P01 P03"),
    "k2": ("low", 2048, "V05"),
    "k4": ("low", 4000, "W03"),
    "k16": ("high", 16000, "A01 L06 W04 V04"),
    "k32": ("high", 32000, "P01.alternate P03.alternate"),
    "d8": ("low", 8000, "I02 L03 W01 W06 V02"),
    "d16": ("high", 16000, "L07 I03 P02 P09 A02 W05 V03 V06 F04 F05 V02.escalated"),
}
_BY_CARD = {card: name for name, (_, _, cards) in _PROFILES.items() for card in cards.split()}


def _original(card: str, mode: str, kind: str) -> Route:
    generic = card == "B03"
    if generic:
        card, _, mode = mode.partition(".")
    profile = _BY_CARD.get(f"{card}.{mode}", _BY_CARD[card])
    reasoning, tokens, _ = _PROFILES[profile]
    provider, model, fmt = _PROVIDERS[profile[0]]
    if generic:
        reasoning, tokens = ("off" if provider == "qwen" else "low"), 4000
    if kind == "text":
        fmt = "text"
    if kind == "decision" or card == "V05":
        window = 32000
    elif kind == "text":
        window = 40000
    elif card in ("P01", "L06") or (card == "P02" and mode == "book"):
        window = 96000
    else:
        window = 48000
    return Route(provider, model, reasoning, tokens, window, fmt)


_OFF = {"B03", "L04", "L05", "P04", "W02", "W04", "V04", "V05"}
_LOW = {"W03"}
_REVIEW = {
    "I02",
    "I03",
    "L03",
    "L07",
    "P02",
    "P09",
    "A02",
    "W01",
    "W05",
    "W06",
    "V02",
    "V03",
    "V06",
    "F04",
    "F05",
}


def _flash(card, mode, kind):
    original = _original(card, mode, kind)
    if card == "L01":
        # Bounded extraction. L03 independently reasons over disputed evidence.
        return Route("deepseek", FLASH, "off", 4000, 32000, "json_object")
    effort = "off" if card in _OFF else "low" if card in _LOW else "high"
    return Route(
        "deepseek",
        FLASH,
        effort,
        original.max_output,
        original.window,
        "text" if kind == "text" else "json_object",
    )


# Each row is a local combined window and an output reservation (including thoughts).
# The service limit and the measured role limit may independently lower the window.
_GROUPS = (
    (ARGON, "low", 32768, 8192, "I01 L01"),
    (ARGON, "low", 65536, 16384, "V01 W04 V04"),
    (ARGON, "low", 32768, 4096, "W03"),
    (ARGON, "low", 32768, 2048, "V05"),
    (ARGON, "medium", 65536, 12288, "A01 P08 W06"),
    (CARBON, "low", 32768, 4096, "L04 P04 W02 L05.gather"),
    (CARBON, "medium", 65536, 12288, "I02 L03 L05 W01 V03"),
    (CARBON, "medium", 65536, 16384, "I04 W05 P03.rolling"),
    (CARBON, "high", 65536, 16384, "I03 A02 V06 P09 L07"),
    (CARBON, "high", 98304, 24576, "P02 P05 P06 P07 V02 F01 F03 F04"),
    (CARBON, "high", 131072, 24576, "L02 L06 F02 F05"),
    (CARBON, "high", 131072, 32768, "P01 P03"),
)
_ACTIVE = {
    name: (model, thought, window, output)
    for model, thought, window, output, names in _GROUPS
    for name in names.split()
}


_DEEPSEEK = {
    name: (model, thought, window, output)
    for model, thought, window, output, names in (
        (FLASH, "low", 32768, 8192, "I01 L01"),
        (FLASH, "low", 32768, 4096, "W03"),
        (FLASH, "off", 32768, 2048, "V05"),
        (FLASH, "low", 32768, 4096, "P04 W02 L05.gather"),
        (FLASH, "high", 65536, 12288, "I02 L03 W01 W06 V03"),
        (FLASH, "high", 65536, 16384, "I04 W05 A02 V06 L07"),
        (FLASH, "high", 98304, 24576, "V02 F04"),
        (PRO, "off", 65536, 16384, "W04 V04"),
        (PRO, "low", 65536, 12288, "A01"),
        (PRO, "high", 65536, 12288, "L04 L05 P08"),
        (PRO, "high", 65536, 16384, "I03 P09 P03.rolling"),
        (PRO, "high", 98304, 24576, "P02 P05 P06 P07 V01 F01 F03 V02.escalated"),
        (PRO, "high", 131072, 24576, "L02 L06 F02 F05"),
        (PRO, "high", 131072, 32768, "P01 P03"),
    )
    for name in names.split()
}


def route(card: str, mode: str, kind: str) -> Route:
    if _REPLAY.get() == "legacy":
        return _original(card, mode, kind)
    if _REPLAY.get() == "flash":
        return _flash(card, mode, kind)
    if current_plan() == "gemini":
        plan, provider, fmt = _ACTIVE, "google", "json_schema"
    else:
        plan, provider, fmt = _DEEPSEEK, "deepseek", "json_object"
    if card == "B03":
        host = mode.partition(".")[0]
        return Route(provider, plan.get(mode, plan[host])[0], "low", 4096, 32768, fmt)
    model, thought, window, output = plan.get(f"{card}.{mode}", plan[card])
    return Route(provider, model, thought, output, window, "text" if kind == "text" else fmt)


def streaming(key) -> bool:
    """The stream mode belongs to the registered round, including writer trials."""
    return key.card in ("W04", "V04")


def primary(key):
    spec = _spec(key, _REPLAY.get(), current_plan())
    return spec.route if spec else None


@cache
def _spec(key, archived, plan):
    # Use the checked round catalogue, including B03 host and reserved modes.
    from .registry import load_registry

    return load_registry(key).rounds.get(key)


def flash(key, *, thinking=None):
    """The alternate writer mode is only eligible for an explicitly bound trial."""
    base = primary(key)
    if not base:
        raise ValueError("unknown_round")
    actual = _flash(key.card, key.mode, _spec(key, _REPLAY.get(), current_plan()).kind)
    if thinking is None:
        return actual
    if key.card != "W04" or type(thinking) is not bool:
        raise ValueError("writer_trial_only")
    return replace(actual, reasoning="high" if thinking else "off")


def is_review(key):
    return key.card in _REVIEW


def alternate(key, source=None) -> Route | None:
    """§4.23. Compute the only permitted replacement, not an activation decision."""
    base = primary(key)
    if not archived() or not base or base.model == FLASH:
        return None
    card, mode = key.card, key.mode
    if card == "B03":
        card, _, mode = mode.partition(".")
    if card in ("A01", "A02") or mode == "alternate" or (card, mode) == ("P07", "compare"):
        return None
    if base.provider == "deepseek":
        if source not in ("kimi", "qwen"):
            return None
        dest = "q" if source == "kimi" else "k"
    else:
        dest = "q" if base.provider == "kimi" else "k"
    provider, model, fmt = _PROVIDERS[dest]
    high = base.reasoning == "high" and not (base.provider == "kimi" and base.format == "text")
    level = "high" if high else ("off" if dest == "q" else "low")
    return Route(
        provider,
        model,
        level,
        base.max_output,
        base.window,
        "text" if base.format == "text" else fmt,
    )


def allows(key, candidate) -> bool:
    if type(candidate) is not Route or not (base := primary(key)):
        return False
    if candidate == base:
        return True
    if not archived():
        # Calibration envelopes only. T10 still requires a separately bound trial book.
        return (
            key.card == "W04"
            and key.mode == "trial"
            and candidate
            == replace(base, reasoning="medium" if base.provider == "google" else "high")
        )
    if candidate.model == FLASH:
        return (
            candidate == flash(key) or key.card == "W04" and candidate == flash(key, thinking=True)
        )
    if base.model == FLASH:
        return False
    return any(candidate == alternate(key, s) for s in ("kimi", "qwen"))


def independent(key, source, target) -> bool:
    base = primary(key)
    if not base or not is_review(key):
        return False
    if not archived():
        return source == target == base.provider
    if base.model == FLASH:
        return source == target == "deepseek"
    if base.provider != "deepseek" or source not in ("kimi", "qwen"):
        return False
    fallback = alternate(key, source)
    return target == base.provider or bool(fallback and target == fallback.provider)
