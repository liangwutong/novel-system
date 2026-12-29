"""E05. Read-only admission estimate. T07 still reserves every actual physical call."""

import sqlite3

from novel.core.material import MaterialError
from novel.core.material.model import check
from novel.gateway.budget import BudgetError, Ledger, Price
from novel.gateway.budget.rates import FEN
from novel.prompts import RoundKey
from novel.storage.sqlite import StorageError

# One complete single-scene pass. Include one comparison per stage and both title checks.
_CHAPTER = (
    RoundKey("P07"),
    RoundKey("P02", "chapter"),
    RoundKey("L07", "plan"),
    RoundKey("P08"),
    RoundKey("W01"),
    RoundKey("W04"),
    RoundKey("V01"),
    RoundKey("V02", "independent"),
    RoundKey("V02", "compare"),
    RoundKey("L07"),
    RoundKey("W01"),
    RoundKey("V05", "chapter"),
    RoundKey("W01", "title"),
)
_END = (
    RoundKey("F03"),
    RoundKey("P02", "closing"),
    RoundKey("F04"),
    RoundKey("F05"),
    RoundKey("L07", "book"),
)


def check_budget(release, chapter_remaining_fen, *, closing: bool, rounds=None) -> int:
    """Check the remaining chapter allocation and the smaller shared account ceiling."""
    check(
        type(chapter_remaining_fen) is int and chapter_remaining_fen >= 0 and type(closing) is bool,
        "budget_unknown",
    )
    ledger = None
    cost = protected = 0
    limits = []
    runtime = release.service.runtime
    try:
        if rounds is None:
            rounds = _CHAPTER + (_END if closing else ())
        check(rounds, "budget_unknown")
        for key in rounds:
            gateway = release.writing if key.card in ("W04", "V04", "V05") else release.gateway
            profile = release.profiles.get(key)
            route = gateway.route_for(key, profile)
            meter, limit = gateway.billing(key, profile)
            check(
                meter
                and meter.policies
                and isinstance(meter.ledger, Ledger)
                and meter.ledger.runtime is runtime
                and (ledger is None or meter.ledger is ledger)
                and type(limit) is int
                and limit >= 0
                and type(meter.protected_fen) is int
                and meter.protected_fen >= 0,
                "budget_unknown",
            )
            ledger = meter.ledger
            policy = meter.policy_for(route)
            check(
                profile is None
                or (
                    policy.account == profile.account
                    and profile.book_id == release.book
                    and profile.scope == runtime.scope
                ),
                "budget_unknown",
            )
            price = policy.price
            check(
                isinstance(price, Price) and price.input > 0 and price.output > 0, "budget_unknown"
            )
            # T04's bound plus reserved output must fit in this route's window.
            cost += price.estimate(route.window - route.max_output, route.max_output)
            protected = max(protected, meter.protected_fen)
            limits.append(limit)
        balance = ledger.balance(release.book)
    except (PermissionError, StorageError, sqlite3.Error, BudgetError):
        raise MaterialError("budget_unknown") from None
    available = (min(limits) - protected) * FEN - balance.held - balance.settled
    check(cost <= min(chapter_remaining_fen * FEN, available), "budget_insufficient")
    return (cost + FEN - 1) // FEN
