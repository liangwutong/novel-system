"""Withdraw before cleaning. A failed step never authorizes re-use."""

from dataclasses import dataclass

from novel.core.rights.policy import require
from novel.storage.rights import Cleanup


@dataclass(frozen=True, slots=True)
class Withdrawal:
    readings: tuple[str, ...]
    tasks: tuple[int, ...]
    copies: Cleanup


def revoke(publisher, grant, ledger, owner, db, book) -> Withdrawal:
    from novel.library.review.rights import withdraw

    require(
        grant.project == book == db.identity.book_id and grant.subject == db.identity.subject,
        "withdraw_scope",
    )
    # Attempt each independent stop even when a custodian is unavailable.
    try:
        ledger.revoke(grant)
    finally:
        try:
            tasks = withdraw(db, book, grant.fingerprint)
        finally:
            readings = publisher.revoke(grant)
    return Withdrawal(readings, tasks, ledger.clean(grant, owner))
