"""Serialize admissions for the whole account, independently of book transactions."""

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from novel.core.runtime import Runtime
from novel.prompts.compile.model import canonical
from novel.storage.sqlite import Database

from . import window as live
from .flash import charge, quote
from .rates import FEN, Balance, Policy, Price, Reservation, Wait, require


def _balance(c, book=None):
    sql = "SELECT coalesce(sum(held),0),coalesce(sum(charged),0) FROM model_attempts"
    if book is None:
        return Balance(*c.execute(sql).fetchone())
    return Balance(*c.execute(sql + " WHERE book=?", (book,)).fetchone())


def _row(c, request):
    row = c.execute("SELECT * FROM model_attempts WHERE call_id=?", (request.call_id,)).fetchone()
    require(
        row
        and (row["book"], row["logical"], row["attempt"])
        == (request.book, request.logical, request.attempt),
        "wrong_reservation",
    )
    return row


def _channel(policy):
    # Account is a non-secret profile reference. Never store a key.
    return sha256(canonical([policy.provider, policy.account]).encode()).hexdigest()


def _micros(t):
    return int(t.timestamp()) * 1_000_000 + t.microsecond


def _wait(reason, delta):
    raise Wait(reason, (delta + 999999) // 1000000)


def _admit(c, channel, policy, n, now):
    tick = _micros(now)
    local = now.astimezone(ZoneInfo(policy.timezone))
    start = datetime.combine(local.date(), time.min, local.tzinfo)
    minute = tick - 60_000_000
    day = _micros(start)
    caps = policy.cap
    require(n <= min(caps.tpm, caps.tokens_day), "request_too_large")
    # Only materialize the last minute. Aggregate the service day across all books.
    until, active, latest = c.execute(
        """SELECT max(CASE WHEN rejection IN ('rate_limited','retry_limit') THEN retry_at END),
           max(CASE WHEN state='active' THEN expires END), max(started)
           FROM model_attempts WHERE channel=?""",
        (channel,),
    ).fetchone()
    require(latest is None or latest <= tick, "clock_reversed")
    if until and until > tick:
        _wait("rate_limited", until - tick)
    if active and active > tick:
        _wait("concurrency", active - tick)
    basis = "reserved" if policy.reserved_tokens else "coalesce(consumed,reserved)"
    condition = " FROM model_attempts WHERE channel=? AND rejection IS NOT 'not_sent' AND started"
    count, daily = c.execute(
        f"SELECT count(*),coalesce(sum({basis}),0){condition}>=?", (channel, day)
    ).fetchone()
    if count >= caps.requests_day or daily + n > caps.tokens_day:
        _wait("daily", _micros(start + timedelta(days=1)) - tick)
    recent = c.execute(
        f"SELECT started,{basis}{condition}>? ORDER BY started", (channel, minute)
    ).fetchall()
    total = sum(r[1] for r in recent)
    for i, (issued, amount) in enumerate(recent, 1):
        if len(recent) < caps.rpm and total + n <= caps.tpm:
            break
        total -= amount
        if len(recent) - i < caps.rpm and total + n <= caps.tpm:
            _wait("rolling", issued - minute)


class Ledger:
    def __init__(self, db: Database, runtime: Runtime, *, on_charge=None):
        require(
            db.identity.kind == "catalog" and db.identity.subject == runtime.scope.subject,
            "ledger_scope",
        )
        self.db, self.runtime = db, runtime
        self._on_charge = on_charge
        # Check for a missed event before the first admission, never on a read-only query.
        self._notice_pending = on_charge is not None and runtime.scope.space == "live"

    def _notify_balance(self):
        if self._on_charge is not None and self.runtime.scope.space == "live":
            try:
                self._on_charge(self)
            except (OSError, ValueError, sqlite3.Error, RuntimeError):
                # Delivery cannot invalidate a committed bill or lose the answer.
                self._notice_pending = True
            else:
                self._notice_pending = False

    def balance(self, book):
        return self.db.read(lambda c: _balance(c, book))

    def flash_balance(self, window):
        require(self.runtime.scope.space == "live", "flash_scope")
        return self.db.read(lambda c: live.balance(c, window))

    def reserve(
        self,
        policy: Policy,
        request: Reservation,
        *,
        replace_unknown=False,
        no_intent=False,
        project_fen: int | None = None,
        window=None,
        probe=None,
    ):
        """Never issue a second permit for an existing physical attempt."""
        if self._notice_pending:
            self._notify_balance()
            require(not self._notice_pending, "flash_warning_output")
        amount = policy.price.estimate(request.input_tokens, request.max_output)
        tokens = request.input_tokens + request.max_output
        channel = _channel(policy)

        def admit(c):
            now = self.runtime.clock.utc_now()
            tick = _micros(now)
            if no_intent:
                # The book-side guard confirmed the attempt has no send intent. Expired
                # pre-admission alone never authorizes a send and can be rebuilt atomically.
                c.execute(
                    """DELETE FROM model_attempts WHERE call_id=? AND book=? AND logical=?
                           AND attempt=? AND state='active' AND expires<=?""",
                    (request.call_id, request.book, request.logical, request.attempt, tick),
                )
            previous = c.execute(
                """SELECT * FROM model_attempts WHERE book=? AND logical=?
                ORDER BY attempt DESC LIMIT 1""",
                (request.book, request.logical),
            ).fetchone()
            if previous:
                require(previous["attempt"] < request.attempt, "duplicate_attempt")
                if previous["state"] == "rejected":
                    require(
                        previous["rejection"] in ("rate_limited", "temporary", "not_sent"),
                        previous["rejection"],
                    )
                    require(previous["retry_at"] is not None, "retry_limit")
                    if tick < previous["retry_at"]:
                        _wait("backoff", previous["retry_at"] - tick)
                else:
                    require(
                        previous["state"] == "unknown"
                        and replace_unknown is True
                        and tick >= previous["expires"],
                        "reconcile_required",
                    )
            require(
                not c.execute(
                    "SELECT 1 FROM model_attempts WHERE call_id=?", (request.call_id,)
                ).fetchone(),
                "duplicate_attempt",
            )
            balance = _balance(c, request.book)
            left = request.budget_fen * FEN - balance.held - balance.settled - amount
            require(left >= 0, "budget_exhausted")
            if project_fen is not None:
                require(type(project_fen) is int and project_fen >= 0, "project_budget")
                # A new book, billing channel or day cannot release an unconfirmed charge.
                total = _balance(c)
                remaining = project_fen * FEN - total.held - total.settled - amount
                require(remaining >= 0, "project_budget_exhausted")
                left = min(left, remaining)
            require(not request.optional or left >= request.protected_fen * FEN, "protected")
            rate = quote(policy, now)
            if self.runtime.scope.space in ("live", "production"):
                require(self.runtime.scope.space == "live", "flash_scope")
                live.check(c, policy, window, now, request, probe, amount)
                rate["window"] = window.dates
            _admit(c, channel, policy, tokens, now)
            c.execute(
                """INSERT INTO model_attempts
                (call_id,book,logical,attempt,channel,policy,started,expires,reserved,held,state)
                VALUES(?,?,?,?,?,?,?,?,?,?,'active')""",
                (
                    request.call_id,
                    request.book,
                    request.logical,
                    request.attempt,
                    channel,
                    canonical(rate),
                    tick,
                    tick + request.timeout * 1_000_000,
                    tokens,
                    amount,
                ),
            )

        self.db.write(admit)

    def rejection(self, request):
        return self.db.read(lambda c: _row(c, request)["rejection"])

    def unknown(self, request):
        def hold(c):
            row = _row(c, request)
            if row["state"] == "active":
                c.execute(
                    "UPDATE model_attempts SET state='unknown' WHERE call_id=?", (request.call_id,)
                )

        self.db.write(hold)

    def settle(self, request, usage, *, period=None):
        """Retain the full hold if a billable disjoint input category is missing."""

        def close(c):
            row = _row(c, request)
            value = canonical(asdict(usage)) if usage else None
            plan = json.loads(row["policy"])
            # A late settlement uses its frozen quote even after the model leaves the roster.
            timed = "peak" in plan and "off_peak" in plan
            if period is not None:
                require(
                    timed
                    and row["state"] in ("unknown", "settled")
                    and usage is not None
                    and period in ("peak", "off_peak")
                    and plan.get("period") in (None, period),
                    "conflicting_period",
                )
            if row["state"] == "settled":
                if timed:
                    # T05 may replay an incomplete original after a verified correction.
                    previous = json.loads(row["usage"])
                    if usage is not None:
                        require(
                            all(
                                previous[k] == v for k, v in asdict(usage).items() if v is not None
                            ),
                            "conflicting_usage",
                        )
                else:
                    require(row["usage"] == value, "conflicting_usage")
                return row["charged"]
            require(row["state"] in ("unknown", "active"), "already_rejected")
            if not timed:
                amount = Price(**plan).cost(usage)
            elif usage is not None:
                amount = charge(row, plan, usage, _micros(self.runtime.clock.utc_now()), period)
            else:
                amount = None
            if amount is None:
                c.execute(
                    """UPDATE model_attempts SET state='unknown',policy=?,usage=coalesce(?,usage)
                       WHERE call_id=?""",
                    (canonical(plan), value if timed else None, request.call_id),
                )
                return None
            c.execute(
                """UPDATE model_attempts SET held=0,charged=?,usage=?,consumed=?,policy=?,state='settled'
                        WHERE call_id=?""",
                (amount, value, usage.total_tokens, canonical(plan), request.call_id),
            )
            return amount

        amount = self.db.write(close)
        if amount is not None:
            self._notify_balance()
        return amount

    def reject(self, request, reason, key, *, retry_after=0):
        """Only for confirmed non-acceptance. Unknown outcomes never release a hold."""
        transient = reason in ("temporary", "rate_limited")
        require(
            transient or reason in ("authentication", "permission", "context", "not_sent"),
            "rejection",
        )
        require(type(retry_after) is int and retry_after >= 0, "retry_after")

        def resolve(c):
            row = _row(c, request)
            require(row["state"] in ("active", "unknown") and row["usage"] is None, "not_pending")
            delay = 0 if reason == "not_sent" else None
            if self.runtime.scope.space == "live" and request.book in (live.PROBE, live.DUAL_PROBE):
                delay = None
            elif transient:
                retries = c.execute(
                    """SELECT count(*) FROM model_attempts WHERE book=? AND logical=?
                    AND rejection IN ('rate_limited','temporary')""",
                    (request.book, request.logical),
                ).fetchone()[0]
                if retries < 3:
                    jitter = self.runtime.choices.draw(
                        key, f"retry-{request.logical}-{request.attempt}", 1000
                    )
                    delay = max(retry_after, 2**retries + jitter / 1000)
            retry = (
                None
                if delay is None
                else _micros(self.runtime.clock.utc_now()) + round(delay * 1000000)
            )
            code = reason
            if transient and delay is None:
                code = "retry_limit"
                retry = (
                    _micros(self.runtime.clock.utc_now()) + retry_after * 1000000
                    if reason == "rate_limited"
                    else None
                )
            c.execute(
                """UPDATE model_attempts SET state='rejected',held=0,rejection=?,retry_at=?
                         WHERE call_id=?""",
                (code, retry, request.call_id),
            )
            return delay

        return self.db.write(resolve)
