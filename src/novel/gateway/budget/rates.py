"""Immutable account limits and prices. Ledger unit is a billionth of one yuan."""

from dataclasses import astuple, dataclass
from zoneinfo import ZoneInfo

from novel.gateway.providers.response import Usage

FEN = 10_000_000


class BudgetError(RuntimeError):
    """Stable reason, never provider payloads or credentials."""


class Wait(BudgetError):
    def __init__(self, reason, seconds):
        self.seconds = seconds
        super().__init__(reason)


def require(condition, reason):
    if not condition:
        raise BudgetError(reason)


@dataclass(frozen=True, slots=True)
class Timeouts:
    total: int
    connect: int = 10
    idle: int = 180


def timeouts(key):
    return Timeouts(1800 if key.card in {"W04", "V04", "P01", "P03"} else 600)


@dataclass(frozen=True, slots=True)
class Price:
    input: int
    output: int
    cached: int | None = None
    write: int | None = None

    def __post_init__(self):
        require(
            all(type(n) is int and n >= 0 for n in astuple(self) if n is not None)
            and self.input is not None
            and self.output is not None,
            "price",
        )

    def estimate(self, inputs, outputs):
        return max(self.input, self.cached or 0, self.write or 0) * inputs + self.output * outputs

    def cost(self, usage: Usage | None):
        if usage is None:
            return None
        # Hit, initial write and ordinary input partition the prompt. Reasoning is in output.
        amount = self.input * usage.prompt_tokens + self.output * usage.completion_tokens
        for tokens, rate in (
            (usage.cached_tokens, self.cached),
            (usage.cache_write_tokens, self.write),
        ):
            if rate is None or rate == self.input:
                continue
            if tokens is None:
                return None
            amount += (rate - self.input) * tokens
        return amount


@dataclass(frozen=True, slots=True)
class Limits:
    rpm: int
    tpm: int
    requests_day: int
    tokens_day: int

    def __post_init__(self):
        require(all(type(n) is int and n > 0 for n in astuple(self)), "limits")


@dataclass(frozen=True, slots=True)
class Policy:
    account: str
    provider: str
    service: Limits
    local: Limits
    price: Price
    timezone: str = "Asia/Shanghai"
    reserved_tokens: bool = True

    def __post_init__(self):
        require(self.account and self.provider and type(self.reserved_tokens) is bool, "channel")
        ZoneInfo(self.timezone)

    @property
    def cap(self):
        return Limits(*map(min, astuple(self.service), astuple(self.local)))


@dataclass(frozen=True, slots=True)
class Reservation:
    book: str
    logical: str
    call_id: str
    attempt: int
    input_tokens: int
    max_output: int
    budget_fen: int
    protected_fen: int
    optional: bool = False
    timeout: int = 600

    def __post_init__(self):
        require(
            self.logical
            and self.book
            and len(self.call_id) == 64
            and all(
                type(n) is int and n > 0
                for n in (self.attempt, self.input_tokens, self.max_output, self.timeout)
            )
            and type(self.protected_fen) is int
            and type(self.budget_fen) is int
            and self.protected_fen >= 0
            and self.budget_fen >= 0
            and type(self.optional) is bool,
            "reservation",
        )


@dataclass(frozen=True, slots=True)
class Balance:
    held: int
    settled: int
