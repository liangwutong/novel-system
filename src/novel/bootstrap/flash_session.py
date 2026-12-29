"""Open the cumulative project meter only after checking the original two successful receipts."""

import fcntl
import json
import os
import sys
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256

from novel.gateway.budget import Accounting, Ledger
from novel.gateway.budget.window import PROBE
from novel.gateway.dispatch import journal
from novel.gateway.profiles.registry import _answer
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH
from novel.workflow.lease import LeaseService

from .config import _project_root
from .database import book_database, catalog_database
from .flash import ACCOUNT, Permit, config, require, tariff
from .runtime import build_runtime


def settled(ledger, book, call, usage):
    row = ledger.db.read(
        lambda c: c.execute(
            "SELECT charged,usage,policy FROM model_attempts WHERE book=? AND call_id=? AND state='settled'",
            (book, call),
        ).fetchone()
    )
    require(row and usage and json.loads(row["usage"]) == asdict(usage), "unreconciled")
    plan = json.loads(row["policy"])
    require(
        plan.get("model") == FLASH and plan["period"] in ("peak", "off_peak"), "unconfirmed_rate"
    )
    return row["charged"]


def initial(ledger, permit, service):
    state = ledger.flash_balance(permit.window)
    require(
        state.probe_count == state.probe_settled == 2 and service.book == PROBE,
        "connection_incomplete",
    )
    proofs = []
    for n, card in enumerate(("W04", "P07"), 1):
        call = service.latest(n)
        require(call and call.attempt == 1 and call.state == "complete", "connection_attempt")
        saved = journal.load(service.db, call)
        require(
            saved
            and saved.key == RoundKey(card)
            and saved.status == "accepted"
            and saved.result.model == FLASH
            and saved.result.usage
            and saved.result.request_id
            and saved.result.reply
            and _answer(saved.key, saved.result.reply.content)
            and (n == 1 or saved.result.usage.reasoning_tokens),
            "connection_reply",
        )
        proof = service.db.read(
            lambda c, n=n, call=call: c.execute(
                """SELECT p.body FROM receipts r
            JOIN tasks t USING(book_id,task_id)
            JOIN profile_capabilities a USING(book_id,receipt_id)
            JOIN profile_bindings p ON p.book_id=r.book_id AND p.fingerprint=a.profile
            WHERE r.book_id=? AND t.task_id=? AND t.state='done' AND t.result_ref=?
            AND r.operation='dispatch' AND a.packet=? AND r.config_fingerprint=?""",
                (PROBE, n, call.result_ref, call.input_sha256, permit.config.fingerprint),
            ).fetchone()
        )
        require(proof, "connection_receipt")
        profile = json.loads(proof[0])
        require(
            profile["route"]["model"] == FLASH
            and profile["purpose"] == "probe"
            and profile["key"]["card"] == card
            and profile["route"]["reasoning"] == ("off" if n == 1 else "high"),
            "connection_profile",
        )
        settled(ledger, PROBE, call.input_sha256, saved.result.usage)
        proofs.append(saved.result.request_id)
    require(proofs[0] != proofs[1], "reused_response")
    return replace(permit.window, opened=True)


class BudgetNotice:
    """An operator report, not stderr delivery, closes the reminder for this grant."""

    def __init__(self, directory, window):
        identity = [ACCOUNT, *window.dates]
        if hasattr(window, "report_fen"):
            identity.append(window.report_fen)
        self.warning_id = sha256(json.dumps(identity).encode()).hexdigest()
        self.path = directory / f"warning-{self.warning_id}.reported"
        self.window = window
        self.emitted = False

    @classmethod
    def current(cls, window):
        return cls(_project_root() / ".local/flash", window)

    @contextmanager
    def _receipt(self, *, write=False):
        mode = os.O_CREAT | os.O_RDWR if write else os.O_RDONLY
        fd = os.open(self.path, mode | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+b" if write else "rb") as receipt:
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            if os.fstat(fd).st_nlink != 1:
                raise OSError("flash_warning_path")
            yield receipt

    def acknowledge(self, ledger, warning_id):
        require(
            warning_id == self.warning_id and ledger.flash_balance(self.window).warn,
            "flash_warning_mismatch",
        )
        with self._receipt(write=True) as receipt:
            receipt.write(self.warning_id.encode())
            receipt.truncate()
            receipt.flush()
            os.fsync(receipt.fileno())

    def totals(self, ledger):
        state = ledger.flash_balance(self.window)
        due = state.warn
        if due:
            try:
                with self._receipt() as receipt:
                    due = receipt.read(65) != self.warning_id.encode()
            except OSError:
                pass  # Missing or unreadable acknowledgement cannot suppress a report.
        result = dict(
            **asdict(state),
            unit="nanoyuan",
            remaining=state.remaining,
            warn=state.warn,
            report_due=due,
        )
        if due:
            result["warning_id"] = self.warning_id
        return result

    def __call__(self, ledger):
        if self.emitted:
            return
        event = self.totals(ledger)
        if not event["report_due"]:
            return
        if sys.stderr is None:
            raise OSError("flash_warning_output")
        event.update(event="flash_budget_warning", action="report_cost_and_remaining_work")
        print(json.dumps(event), file=sys.stderr, flush=True)
        self.emitted = True


@contextmanager
def session():
    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = config()
    permit = Permit.read(cfg)
    runtime = build_runtime(cfg)
    require(
        cfg.catalog_db.is_file() and (cfg.book_dir(PROBE) / "book.sqlite3").is_file(),
        "restore_ledger",
    )
    with catalog_database(cfg) as catalog:
        notice = BudgetNotice.current(permit.window)
        ledger = Ledger(catalog, runtime, on_charge=notice)
        with book_database(cfg, PROBE) as probe:
            opened = initial(ledger, permit, LeaseService(probe, runtime))
        meter = Accounting(ledger, (tariff(),), flash_window=opened)
        try:
            yield permit, meter
        finally:
            print(json.dumps(notice.totals(ledger)), flush=True)
