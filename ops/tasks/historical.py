"""Read-only compatibility check for the single-model gateway."""

import os

from .resources import Snapshot


def flash_port(code, nonce):
    """Read the local grant and quiescent books, never a credential or a remote endpoint."""
    if os.environ.get("NOVEL_EXECUTION") != "live":
        return Snapshot("深", nonce, "blocked")

    from novel.bootstrap import flash, flash_session
    from novel.bootstrap.runtime import build_runtime
    from novel.gateway.budget import PROBE, Ledger
    from novel.workflow.lease import LeaseService
    from ops.flash_receipts import readonly

    try:
        cfg = flash.config()
        permit = flash.Permit.read(cfg)
        runtime = build_runtime(cfg)
        with readonly(cfg.catalog_db, cfg.subject) as catalog:
            ledger = Ledger(catalog, runtime)
            with readonly(cfg.book_dir(PROBE) / "book.sqlite3", cfg.subject, PROBE) as book:
                window = flash_session.initial(ledger, permit, LeaseService(book, runtime))
            available = ledger.flash_balance(window).remaining
        if flash.Permit.read(flash.config()) != permit:
            return Snapshot("深", nonce, "changed")
        return Snapshot("深", nonce, "ready" if available > 0 else "blocked", permit.proof)
    except PermissionError as exc:
        if exc.args == ("live_permission",):
            # Permit checks share a denial code. Only an explicit switch for this account
            # can invalidate history. A missing, expired or malformed grant cannot.
            raw = flash._read(
                flash._project_root() / ".local/flash/authorization.toml", flash._FIELDS
            )
            if (
                raw.keys() == flash._FIELDS
                and raw["enabled"] is False
                and raw["uid"] == os.geteuid()
                and raw["space"] == "live"
                and raw["provider"] == "deepseek"
                and raw["account"] == flash.ACCOUNT
                and raw["model"] == flash.FLASH
                and raw["endpoint"] == flash.ENDPOINT
            ):
                return Snapshot("深", nonce, "revoked")
        if exc.args in (("database_busy",), ("database_changed",)):
            return Snapshot("深", nonce, "offline")
        return Snapshot("深", nonce, "blocked")
