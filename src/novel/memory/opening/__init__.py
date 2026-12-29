"""D06. Publish a verified, versioned initial memory in a single book commit."""

from dataclasses import replace
from hashlib import sha256

from novel.book import extract, intent, verify
from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change, Committer
from novel.workflow import graph

from .model import Entity, Grant, Knowledge, Line, Mention, Plan, Record, Scene
from .query import disclosable, evidence, happened, known, planning, writer
from .write import issue

__all__ = [
    "Opening",
    "planning",
    "evidence",
    "writer",
    "Scene",
    "Plan",
    "Record",
    "Entity",
    "Mention",
    "Knowledge",
    "Grant",
    "Line",
    "happened",
    "known",
    "disclosable",
]


def _basis(c, book):
    selected = verify.results(c, book)
    check(selected.publishable, "verification_paused")
    interpretation = intent.results(c, book)
    submission = c.execute(
        "SELECT input_sha256 FROM submissions WHERE book_id=?", (book,)
    ).fetchone()[0]
    material = [submission, selected.receipts, interpretation.receipts]
    return selected, sha256(canonical(material).encode()).hexdigest()


class Opening:
    def __init__(self, service, store, *, worker="opening"):
        self.service = service
        self.store = store
        self.db = service.db
        self.book = service.book
        self.worker = worker
        self.committer = Committer(self.db, service.runtime)

    def publish(self, request_id="opening1"):
        book = self.book
        initial = self.committer.snapshot("intake1")
        basis = self.db.read(lambda c: _basis(c, book)[1])
        request = Request(book, "intake", 1, request_id, initial, {"basis": basis})
        saved = self.committer.lookup("opening", request)
        if saved:
            return saved
        check(self.committer.current().memory == 0, "opening_already_published")
        rows = self.db.read(lambda c: extract.read(c, book, self.store))
        lease = self.service.claim(
            1, self.worker, LogicalKey(f"{book}.task", "intake", "root", "opening", "main", 1)
        )

        def publish(c, current):
            verified, actual = _basis(c, book)
            check(
                actual == basis and not current.last_chapter and current.memory == 0,
                "opening_basis_changed",
            )
            after = replace(current, snapshot_id="opening1", memory=1)
            task = c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)
            ).fetchone()[0]
            c.execute(
                """INSERT INTO memory_publications
                  (book_id,revision,commission,snapshot_id,verify_step,intent_step,request_id,plan_task,basis)
                  VALUES(?,?,?,?,(SELECT max(step) FROM verify_outputs WHERE book_id=?),
                        (SELECT max(step) FROM intent_outputs WHERE book_id=?),?,?,?)""",
                (
                    book,
                    after.memory,
                    current.commission,
                    after.snapshot_id,
                    book,
                    book,
                    request_id,
                    task,
                    basis,
                ),
            )
            mapping = issue(c, book, after.memory, verified, rows)
            graph.report(c, book, 1, basis)
            graph.approve(c, book, 1)
            graph.seal(c, book, (1,))
            graph.create(c, book, "planning", after.snapshot_id)
            graph.add(
                c, book, "planning", (graph.Task(task, "plan", after.snapshot_id, "全书", "P01"),)
            )
            return Change(after, (RecordRef(book, "开书记忆", 1, after.memory),), mapping, (task,))

        return self.committer.apply(
            "opening",
            request,
            guard=self.service.guard(lease, request),
            write=publish,
            depends=frozenset(("commission", "last_chapter", "memory", "plan", "instruction")),
        )
