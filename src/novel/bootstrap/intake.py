"""Catalog routing and the book-local U05 commit are separate durable steps."""

import json
import uuid
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from novel.book.intake import analysis, freeze, paragraphs
from novel.book.intake.documents import Submission, clear_pending, read_submission
from novel.core.material import Domain, MaterialError, RecordRef, Request, Source, Versions
from novel.core.material.model import identifier
from novel.core.runtime import RuntimeViolation, Scope
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import StorageError
from novel.storage.sqlite.sources import load, register
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .config import RuntimeConfig, checked_path
from .database import book_database, catalog_database
from .material import book_store
from .runtime import build_runtime


class IntakeError(ValueError):
    """A public diagnostic code that does not disclose a title, text or path."""


def _runtime(cfg, runtime):
    if runtime is None:
        if cfg.gateway.replay:
            raise IntakeError("replay_ports_required")
        return build_runtime(cfg)
    runtime.require_scope(Scope(cfg.space, cfg.subject, cfg.fingerprint))
    return runtime


def _reserve(c, subject, key, digest):
    row = c.execute(
        """SELECT r.book_id,r.input_sha256,f.receipt_id FROM reservations r
      LEFT JOIN confirmations f USING(subject,request_id,input_sha256,book_id)
      WHERE r.subject=? AND r.request_id=?""",
        (subject, key),
    ).fetchone()
    if row:
        if row["input_sha256"] != digest:
            raise IntakeError("changed_submission")
        return row["book_id"], row["receipt_id"]
    book = "b" + uuid.uuid4().hex
    c.execute("INSERT INTO reservations VALUES(?,?,?,?)", (subject, key, digest, book))
    return book, None


def _confirm(c, subject, key, digest, book, receipt):
    found = c.execute(
        "SELECT receipt_id FROM confirmations WHERE subject=? AND request_id=?", (subject, key)
    ).fetchone()
    if found is None:
        c.execute(
            "INSERT INTO confirmations VALUES(?,?,?,?,?)", (subject, key, digest, book, receipt)
        )
    elif found[0] != receipt:
        raise IntakeError("restore_required")


def _request(book, key, digest):
    return Request(
        book,
        "intake",
        1,
        key,
        Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0),
        {"submission": digest},
    )


def _accept_book(cfg, rt, book, key, submission: Submission, confirmed):
    req = _request(book, key, submission.fingerprint)
    if confirmed and not (cfg.book_dir(book) / "book.sqlite3").is_file():
        raise IntakeError("restore_required")
    with book_database(cfg, book) as db:
        service = Committer(db, rt)
        previous = service.lookup("accept", req)
        if previous:
            if confirmed and confirmed != previous.receipt_id:
                raise IntakeError("restore_required")
            return previous
        if confirmed:
            raise IntakeError("restore_required")
        store = book_store(cfg, book)
        pairs = submission.store(store)

        def write(c, current):
            versions = tuple(
                register(c, store, *pair, document=doc)
                for pair, doc in zip(pairs, submission.files, strict=True)
            )
            initial = replace(current, snapshot_id="intake1", commission=1, instruction=1)
            graph.create(c, book, req.run_id, initial.snapshot_id)
            task = graph.Task(
                req.task_id,
                "intake",
                initial.snapshot_id,
                "大纲与附件",
                "I01 按责任段提取委托依据",
                depends=("commission", "instruction"),
            )
            graph.add(c, book, req.run_id, (task,))
            c.execute(
                """INSERT INTO submissions(book_id,request_id,input_sha256,manifest,budget_fen,task_id)
                    VALUES(?,?,?,?,?,?)""",
                (book, key, submission.fingerprint, submission.manifest, cfg.budget_fen, task.id),
            )
            freeze(c, submission, versions, budget_fen=cfg.budget_fen)
            return Change(initial, (RecordRef(book, "commission", 1, 1),), successors=(task.id,))

        return service.accept(req, reserved_book=book, write=write)


def submit(
    config: RuntimeConfig,
    request_id: str,
    outline: Path,
    attachments: Path,
    output: Path,
    *,
    target_origin: str | None = None,
    target_chars: int | None = None,
    chapters: int | None = None,
    viewpoint: str | None = None,
    form: str | None = None,
    presentation: dict | None = None,
    title_rules: dict | None = None,
    runtime=None,
):
    identifier(request_id)
    if target_origin is None:
        target_origin = "config" if target_chars is None else "submit"
    if target_chars is not None and target_origin != "submit":
        raise IntakeError("invalid_submission")
    rt = _runtime(config, runtime)
    try:
        pending = checked_path(config.workspace.parent, config.workspace / "pending")
    except ValueError:
        raise IntakeError("restore_required") from None
    staging = pending / sha256((config.subject + "\0" + request_id).encode()).hexdigest()
    item = read_submission(
        outline,
        attachments,
        output,
        target_chars=config.target_chars if target_chars is None else target_chars,
        subject=config.subject,
        target_origin=target_origin,
        chapters=chapters,
        viewpoint=viewpoint,
        form=form,
        presentation=presentation,
        title_rules=title_rules,
        staging=staging,
    )
    # One routing catalog per space. A lost catalog cannot authorize a new book identity.
    books = config.workspace / "books"
    if books.exists() and any(books.iterdir()) and not config.catalog_db.is_file():
        raise IntakeError("restore_required")
    with catalog_database(config) as catalog:
        book, confirmed = catalog.write(
            lambda c: _reserve(c, config.subject, request_id, item.fingerprint)
        )
        try:
            with config.activate():
                receipt = _accept_book(config, rt, book, request_id, item, confirmed)
        except RuntimeViolation:
            raise IntakeError("changed_configuration") from None
        if not confirmed:
            catalog.write(
                lambda c: _confirm(
                    c, config.subject, request_id, item.fingerprint, book, receipt.receipt_id
                )
            )
    clear_pending(staging)
    return {
        "status": "accepted",
        "book_id": book,
        "receipt_id": receipt.receipt_id,
        "stage": "intake",
    }


def _route(cfg, book):
    if not cfg.catalog_db.is_file():
        raise IntakeError("not_found")
    try:
        with catalog_database(cfg) as catalog:
            entry = catalog.read(
                lambda c: c.execute(
                    """SELECT request_id,input_sha256,receipt_id
                FROM confirmations WHERE subject=? AND book_id=?""",
                    (cfg.subject, book),
                ).fetchone()
            )
    except StorageError as e:
        if str(e) == "wrong_identity":
            raise IntakeError("not_found") from None
        raise
    if entry is None:
        raise IntakeError("not_found")
    return entry


@contextmanager
def _opened(cfg, book):
    route = _route(cfg, book)
    if not (cfg.book_dir(book) / "book.sqlite3").is_file():
        raise IntakeError("restore_required")
    with book_database(cfg, book) as db:
        row = db.read(
            lambda c: c.execute(
                """SELECT s.manifest,s.input_sha256,r.receipt_id,r.config_fingerprint,
            r.input_sha256 AS request_hash FROM submissions s JOIN receipts r USING(book_id,operation,request_id)
            WHERE book_id=? AND request_id=?""",
                (book, route["request_id"]),
            ).fetchone()
        )
        expected = _request(book, route["request_id"], route["input_sha256"])
        if (
            not row
            or str(row["receipt_id"]) != route["receipt_id"]
            or row["input_sha256"] != route["input_sha256"]
            or row["request_hash"] != expected.fingerprint
            or sha256(row["manifest"]).hexdigest() != row["input_sha256"]
        ):
            raise IntakeError("restore_required")
        yield db, row


def _progress(db):
    from novel.memory.replay import progress

    def read(c):
        head = graph.head(c, db.identity.book_id)
        last = c.execute("SELECT max(receipt_id) FROM receipts").fetchone()[0]
        if not head or not last:
            raise IntakeError("restore_required")
        stage, task = progress(c, head)
        step = graph.current(c, head.book_id, task)
        return {
            "status": "waiting" if step["state"] in ("blocked", "waiting") else step["state"],
            "stage": stage,
            "last_chapter": head.last_chapter,
            "reason": step["reason"],
            "receipt_id": str(last),
        }

    return db.read(read)


def status(config, book_id):
    with _opened(config, book_id) as (db, _):
        return _progress(db)


def resume(config, book_id, *, runtime=None):
    with _opened(config, book_id) as (db, entry):
        manifest = json.loads(entry["manifest"])
        # Per-book targets live in the signed submission. Legacy CLI runs also bound
        # the target in their runtime configuration, which must still match exactly.
        cfg = config
        if cfg.fingerprint != entry["config_fingerprint"]:
            cfg = replace(config, target_chars=manifest["target_chars"])
        if cfg.fingerprint != entry["config_fingerprint"]:
            raise IntakeError("changed_configuration")
        store = book_store(cfg, book_id)

        def verify(c):
            analysis(c, book_id)
            for item in manifest["files"]:
                source = Source(Domain.COMMISSION, book_id, item["local_id"], item["revision"])
                version = load(c, store, source)
                if (
                    version.original.sha256 != item["original_sha256"]
                    or version.text.sha256 != item["text_sha256"]
                ):
                    raise IntakeError("restore_required")
                paragraphs(c, version)

        from novel.memory.replay import Replay

        try:
            with cfg.activate():
                db.read(verify)
                Replay(LeaseService(db, _runtime(cfg, runtime)), store).resume()
        except MaterialError:
            raise IntakeError("restore_required") from None
        return _progress(db)


def collect(config, book_id):
    with _opened(config, book_id) as (db, _):
        from novel.delivery import export

        result = export.collect(db, book_store(config, book_id))
        if not result:
            raise IntakeError("not_published")
        return {
            "status": "published",
            "book_id": result.book,
            "version": result.version,
            "receipt_id": result.receipt,
            "files": result.files,
        }
