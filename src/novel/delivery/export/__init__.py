"""E12. One export receipt authorizes all subsequent reads of one verified bundle."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.delivery.check import ledger, manifest
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change, Committer
from novel.workflow import graph

from . import bundle


@dataclass(frozen=True, repr=False)
class Published:
    book: str
    directory: Path
    receipt: str
    version: str
    files: tuple


def _directory(c, book):
    row = c.execute(
        "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (book,)
    ).fetchone()
    check(row and sha256(row[0]).hexdigest() == row[1], "changed_submission")
    return bundle.destination(json.loads(row[0])["output"], book)


def _request(doc, task, freeze, files):
    return Request(
        doc.snapshot.book_id,
        "planning",
        task,
        f"交付{task}",
        doc.snapshot,
        dict(version=doc.digest, freeze=str(freeze), files=files),
    )


def collect(db, store):
    """A receipt is required even when a complete-looking directory already exists."""
    b = db.identity.book_id

    def load(c):
        row = c.execute(
            """SELECT e.*,r.receipt_id,r.input_sha256,r.actual,r.subject,r.task_id,
          f.successor,f.approval,f.basis,z.input_sha256 AS original,z.actual AS frozen,d.manifest
          FROM delivery_exports e JOIN receipts r USING(book_id,operation,request_id)
          JOIN delivery_freezes f USING(book_id)
          JOIN delivery_reads d ON d.book_id=f.book_id AND d.basis=f.basis AND d.turn=f.turn
          JOIN receipts z ON z.book_id=f.book_id AND z.operation=f.operation
             AND z.request_id=f.request_id AND z.receipt_id=e.freeze_id WHERE e.book_id=?""",
            (b,),
        ).fetchone()
        if not row:
            return None
        doc = manifest.read(c, store, graph.head(c, b))
        check(
            row["subject"] == db.identity.subject
            and row["version"] == doc.digest
            and row["manifest"] == doc.manifest
            and row["approval"] == row["original"]
            and doc.basis == row["basis"]
            and row["task_id"] == row["successor"]
            and row["actual"] == doc.snapshot.snapshot_id == row["frozen"],
            "changed_edition",
        )
        return row, doc, _directory(c, b)

    saved = db.read(load)
    if not saved:
        return None
    row, doc, path = saved
    parts = bundle.render(doc, store)
    files = bundle.entries(parts)
    req = _request(doc, row["task_id"], row["freeze_id"], files)
    check(
        row["request_id"] == req.request_id
        and row["input_sha256"] == req.fingerprint
        and canonical(files) == row["files"],
        "changed_export_receipt",
    )
    bundle.publish(path, parts)
    return Published(b, path, str(row["receipt_id"]), doc.digest, files)


class Export:
    def __init__(self, service, store):
        self.service, self.store = service, store
        self.db, self.book = service.db, service.book
        self.committer = Committer(self.db, service.runtime)

    def directory(self):
        return self.db.read(lambda c: _directory(c, self.book))

    def _read(self, c):
        s = graph.head(c, self.book)
        check(s and s.last_chapter, "not_frozen")
        doc = manifest.read(c, self.store, s)
        edition = ledger.frozen(c, self.committer, doc)
        check(edition, "not_frozen")
        return edition

    def publish(self):
        edition = self.db.read(self._read)
        doc = edition.candidate
        (task,) = edition.receipt.successors
        b = self.book
        parts = bundle.render(doc, self.store)
        files = bundle.entries(parts)
        req = _request(doc, task, edition.receipt.receipt_id, files)
        prior = self.committer.lookup("export", req)
        if prior:
            issued = collect(self.db, self.store)
            check(issued and issued.receipt == prior.receipt_id, "missing_export")
            return issued
        key = LogicalKey(f"{b}.task", "planning", "root", "export", "main", task)
        path = self.directory()
        lease = self.service.claim(task, "交付", key)

        def register(c, s):
            check(
                self._read(c) == edition and _directory(c, b) == path and bundle.same(path, parts),
                "changed_edition",
            )
            graph.report(c, b, task, req.fingerprint)
            graph.approve(c, b, task)
            graph.seal(c, b, (task,))
            c.execute(
                """INSERT INTO delivery_exports(book_id,request_id,freeze_id,version,files)
                 VALUES(?,?,?,?,?)""",
                (b, req.request_id, int(edition.receipt.receipt_id), doc.digest, canonical(files)),
            )
            return Change(s, (RecordRef(b, "交付文件", task, 1),))

        with self.service.heartbeat(lease):
            bundle.publish(path, parts)
            result = self.committer.apply(
                "export", req, guard=self.service.guard(lease, req), write=register
            )
        return Published(b, path, result.receipt_id, doc.digest, files)
