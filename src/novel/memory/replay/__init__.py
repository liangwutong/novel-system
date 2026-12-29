"""Recover published work, project verified evidence and leave pending effects to their owners."""

from dataclasses import dataclass

from novel.core.material import Versions
from novel.core.material.model import check
from novel.storage.commit import Committer, Delivery, Receipt, pending
from novel.workflow import graph

from .ledger import Frame, frames

__all__ = ["Replay", "Frame", "frames", "Checkpoint", "progress"]


@dataclass(frozen=True, repr=False)
class Checkpoint:
    snapshot: Versions
    frames: tuple[Frame, ...]
    stage: str
    task: int | None
    receipt: Receipt | None
    pending: tuple[Delivery, ...]


def progress(c, snapshot):
    """Find existing work only. A restart never schedules a second action."""
    b = snapshot.book_id
    active = c.execute(
        """SELECT p.task_id FROM chapter_preflights p JOIN tasks t USING(book_id,task_id)
        WHERE p.book_id=? AND p.snapshot_id=? AND p.chapter=? AND t.state NOT IN ('done','stale')
        ORDER BY p.task_id DESC LIMIT 1""",
        (b, snapshot.snapshot_id, snapshot.last_chapter + 1),
    ).fetchone()
    if active:
        return "lock", active[0]
    if not snapshot.last_chapter:
        return "intake", 1
    row = c.execute(
        """SELECT l.permit,l.successor,t.acceptance,t.snapshot_id,l.snapshot_id
        FROM chapter_locks l JOIN tasks t ON t.book_id=l.book_id AND t.task_id=l.successor
        WHERE l.book_id=? AND l.chapter=?""",
        (b, snapshot.last_chapter),
    ).fetchone()
    check(
        row and row[2] == ("F05" if row[0] else "impact") and row[3] == row[4], "missing_successor"
    )
    from novel.memory.correction.ledger import post_lock

    root, basis = post_lock(c, snapshot)
    if row[0]:
        export = c.execute(
            """SELECT f.successor,t.acceptance,t.snapshot_id FROM delivery_freezes f
            JOIN tasks t ON t.book_id=f.book_id AND t.task_id=f.successor
            WHERE f.book_id=?""",
            (b,),
        ).fetchone()
        if export:
            check(export[1] == "export" and export[2] == basis, "wrong_delivery")
            return "export", export[0]
    if not row[0]:
        handoff = c.execute(
            """SELECT t.task_id,t.snapshot_id,t.chapter FROM receipts r
               JOIN successors s USING(book_id,receipt_id)
               JOIN tasks t ON t.book_id=s.book_id AND t.task_id=s.task_id
               WHERE r.book_id=? AND r.operation='impact' AND r.task_id=?
                 AND r.actual=? AND t.acceptance='F02'""",
            (b, root, basis),
        ).fetchall()
        if handoff:
            check(
                len(handoff) == 1
                and handoff[0][1] == basis
                and handoff[0][2] == snapshot.last_chapter,
                "wrong_volume_handoff",
            )
            opened = c.execute(
                """SELECT t.task_id,t.acceptance,t.snapshot_id,t.chapter FROM receipts r
                   JOIN successors z USING(book_id,receipt_id)
                   JOIN tasks t ON t.book_id=z.book_id AND t.task_id=z.task_id
                   WHERE r.book_id=? AND r.task_id=? AND r.operation='handoff' AND r.actual=?""",
                (b, handoff[0][0], basis),
            ).fetchall()
            if opened:
                check(
                    len(opened) == 1
                    and tuple(opened[0])[1:] == ("P03", basis, snapshot.last_chapter + 1),
                    "wrong_next_volume",
                )
                adopted = c.execute(
                    """SELECT t.task_id,t.acceptance,t.chapter FROM volume_adoptions a
                    JOIN receipts r USING(book_id,operation,request_id)
                    JOIN successors z ON z.book_id=r.book_id AND z.receipt_id=r.receipt_id AND z.task_id=a.next_task
                    JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.next_task AND t.snapshot_id=r.actual
                    WHERE a.book_id=? AND a.parent=? AND r.actual=a.snapshot_id""",
                    (b, opened[0][0]),
                ).fetchone()
                if not adopted:
                    check(snapshot.snapshot_id == basis, "missing_volume_adoption")
                    return "P03", opened[0][0]
                check(
                    adopted[1] in ("P07", "F03") and adopted[2] == snapshot.last_chapter + 1,
                    "wrong_next_volume",
                )
                return _progress(c, snapshot, adopted[1], adopted[0])
            return "F02", handoff[0][0]
        next_root = c.execute(
            """SELECT t.acceptance,t.task_id FROM chapter_impacts i
             JOIN receipts r USING(book_id,operation,request_id)
             JOIN successors s ON s.book_id=r.book_id AND s.receipt_id=r.receipt_id AND s.task_id=i.root
             JOIN tasks t ON t.book_id=i.book_id AND t.task_id=i.root
             WHERE i.book_id=? AND i.chapter=? AND r.task_id=? AND r.actual=?""",
            (b, snapshot.last_chapter + 1, root, basis),
        ).fetchone()
        if next_root:
            return _progress(c, snapshot, *next_root)
    return row[2], root


def _progress(c, snapshot, role, next_id):
    b = snapshot.book_id
    from novel.planning.volume.ledger import dispatch

    task = dispatch(c, b)
    if task:
        adoption = c.execute(
            """SELECT a.next_task FROM chapter_plan_adoptions a
            WHERE a.book_id=? AND a.parent=? AND a.snapshot_id=?""",
            (b, task, snapshot.snapshot_id),
        ).fetchone()
        if adoption:
            return "P08", adoption[0]
        if graph.current(c, b, task)["acceptance"] == "F03":
            closed = c.execute(
                """SELECT 1 FROM closing_steps u JOIN tasks t USING(book_id,task_id,parent,result_ref)
                WHERE u.book_id=? AND u.parent=? AND u.step=2 AND t.state='done'
                AND json_extract(u.decision,'$.next')='P07'""",
                (b, task),
            ).fetchone()
            if not closed:
                return "F03", task
        return "P07", task
    return role, next_id


class Replay:
    def __init__(self, service, store):
        self.service, self.store = service, store
        self.db, self.book = service.db, service.book
        self.committer = Committer(self.db, service.runtime)

    def lookup(self, req):
        return self.committer.lookup("lock", req)

    def resume(self):
        self.service.recover()

        def read(c):
            s = graph.head(c, self.book)
            check(s, "missing_book")
            return s, frames(c, self.store, s), progress(c, s)

        s, pages, (stage, task) = self.db.read(read)
        receipt = None
        if pages:
            last = pages[-1]
            receipt = self.lookup(last.request)
            check(
                receipt
                and receipt.receipt_id == last.receipt
                and receipt.actual == last.snapshot
                and receipt.successors == (last.successor,),
                "wrong_lock_receipt",
            )
        jobs = pending(self.db)
        check(self.committer.current() == s, "advanced_during_recovery")
        return Checkpoint(s, pages, stage, task, receipt, jobs)

    def project(self, snapshot, *, day=None, cutoff=None):
        from .projection import project

        check(snapshot.book_id == self.book, "wrong_book")
        check(cutoff is None or type(cutoff) is tuple and len(cutoff) == 3, "invalid_cutoff")

        def read(c):
            pages = frames(c, self.store, snapshot, through=None if cutoff is None else cutoff[0])
            return project(c, snapshot, pages, day=day, cutoff=cutoff)

        return self.db.read(read)
