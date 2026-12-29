"""Visibility approvals are exact. A chapter title is only published by its lock transaction."""

from dataclasses import asdict, dataclass

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.workflow import graph


@dataclass(frozen=True)
class Approved:
    book_id: str
    snapshot_id: str
    kind: str
    number: int
    candidate: str | None
    version: int
    title: str
    digest: str


def item(row):
    return Approved(**{name: row[name] for name in Approved.__annotations__})


def directory(c, book):
    return tuple(
        item(row)
        for row in c.execute(
            "SELECT * FROM title_approvals WHERE book_id=? AND published=1 ORDER BY version",
            (book,),
        )
    )


def before_correction(c, snapshot, writer):
    """Only earlier, actually sent chapter drafts. Volume history belongs to W04."""
    return c.execute(
        """SELECT h.scope,h.candidate,s.task_id,a.input_sha256
           FROM title_approvals h JOIN title_steps s USING(book_id,scope)
           JOIN task_calls a USING(book_id,task_id)
           WHERE h.book_id=? AND h.snapshot_id=? AND h.kind='chapter' AND h.number=?
             AND s.stage='writer' AND s.task_id<? AND a.state='complete'
             AND a.result_ref=s.result_ref ORDER BY s.task_id""",
        (snapshot.book_id, snapshot.snapshot_id, snapshot.last_chapter + 1, writer),
    ).fetchall()


def prefix(entries):
    return fingerprint([asdict(e) for e in entries])


def _proof(data):
    return fingerprint(
        [
            data[k]
            for k in (
                "book_id",
                "snapshot_id",
                "kind",
                "number",
                "candidate",
                "version",
                "title",
                "scope",
                "prefix",
                "proof",
            )
        ]
    )


def published_volume(c, snapshot, approved, volume):
    """Bind a published heading to the adopted volume of the current chapter plan."""
    if (
        not isinstance(approved, Approved)
        or approved.kind != "volume"
        or approved.book_id != snapshot.book_id
        or volume.graph.snapshot.book_id != snapshot.book_id
        or approved.number != volume.index
    ):
        return False
    section = volume.book.proposal.分卷草案[volume.index - 1]
    chapter = snapshot.last_chapter + 1
    if not section.首章 <= chapter <= section.末章:
        return False
    origin = c.execute(
        """SELECT a.version,r.receipt_id FROM volume_adoptions a
           JOIN receipts r USING(book_id,operation,request_id)
           JOIN book_snapshots s ON s.book_id=a.book_id AND s.snapshot_id=a.snapshot_id
           WHERE a.book_id=? AND a.snapshot_id=? AND a.volume=? AND a.book_version=?
             AND a.chapter=? AND s.last_chapter+1=a.chapter AND s.plan<=? AND r.actual=a.snapshot_id""",
        (
            approved.book_id,
            approved.snapshot_id,
            volume.index,
            volume.book.graph.version,
            section.首章,
            snapshot.plan,
        ),
    ).fetchone()
    # The opening keeps D10's exact adoption across D12. Later windows may roll
    # forward, but must carry the heading sealed with the preceding chapter.
    if not origin:
        return False
    if chapter == section.首章 and (
        origin["version"] != volume.graph.version or str(origin["receipt_id"]) != volume.receipt
    ):
        return False
    return _confirm(c, snapshot, approved, bound_volume=True)


def confirm(c, snapshot, approved):
    return _confirm(c, snapshot, approved, bound_volume=False)


def _confirm(c, snapshot, approved, *, bound_volume):
    if (
        not isinstance(approved, Approved)
        or approved.book_id != snapshot.book_id
        or graph.head(c, snapshot.book_id) != snapshot
    ):
        return False
    row = c.execute(
        """SELECT * FROM title_approvals WHERE book_id=? AND version=? ORDER BY id DESC LIMIT 1""",
        (approved.book_id, approved.version),
    ).fetchone()
    if not row or item(row) != approved or row["digest"] != _proof(row):
        return False
    if bound_volume and not row["published"]:
        return False
    old = directory(c, approved.book_id)
    if prefix(old[: approved.version - 1]) != row["prefix"]:
        return False
    if approved.kind == "chapter":
        if (
            approved.snapshot_id != snapshot.snapshot_id
            or approved.number != snapshot.last_chapter + 1
            or len(old) != approved.version - 1
        ):
            return False
    elif approved.snapshot_id != snapshot.snapshot_id:
        prior = c.execute(
            "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?",
            (approved.book_id, approved.snapshot_id),
        ).fetchone()
        if (
            not row["published"]
            or not prior
            or any(
                prior[k] != getattr(snapshot, k)
                for k in ("commission", "instruction", "permission", "service")
            )
        ):
            return False
        if prior["last_chapter"] == snapshot.last_chapter:
            if prior["memory"] != snapshot.memory or (
                not bound_volume and row["proof"] != "ordinal"
            ):
                return False
        elif not c.execute(
            """SELECT 1 FROM chapter_locks l JOIN chapters ch
              ON ch.book_id=l.book_id AND ch.chapter_no=l.chapter
              JOIN receipts r ON r.book_id=l.book_id AND r.receipt_id=ch.receipt_id
              AND r.operation='lock' AND r.request_id=l.request_id AND r.actual=l.snapshot_id
              WHERE l.book_id=? AND l.chapter=? AND l.volume=? AND l.volume_title=?""",
            (approved.book_id, snapshot.last_chapter, approved.number, approved.digest),
        ).fetchone():
            return False
    if row["proof"] == "ordinal":
        return approved.title == ordinal(approved.kind, approved.number)
    return (
        c.execute(
            """SELECT 1 FROM title_steps d JOIN tasks t USING(book_id,task_id)
        JOIN task_calls a USING(book_id,task_id)
        WHERE d.book_id=? AND d.scope=? AND d.stage='directory' AND d.result_ref=?
          AND d.title=? AND d.decision='可发送' AND t.state='done' AND a.state='complete'
          AND a.result_ref=d.result_ref AND t.result_ref=d.result_ref
          AND NOT EXISTS (SELECT 1 FROM title_steps w JOIN send_reviews r
            ON r.book_id=w.book_id AND r.target_task=w.task_id
            WHERE w.book_id=d.book_id AND w.scope=d.scope AND w.turn=d.turn AND r.revoked=1)""",
            (approved.book_id, row["scope"], row["proof"], approved.title),
        ).fetchone()
        is not None
    )


def ordinal(kind, n):
    return f"第{n}" + ("卷" if kind == "volume" else "章")


def publish(c, snapshot, approved):
    check(approved.kind == "chapter" and confirm(c, snapshot, approved), "stale_title")
    c.execute(
        "UPDATE title_approvals SET published=1 WHERE book_id=? AND digest=?",
        (snapshot.book_id, approved.digest),
    )


def save(c, session, title, proof):
    existing = c.execute(
        "SELECT * FROM title_approvals WHERE book_id=? AND scope=?", (session.book, session.scope)
    ).fetchone()
    if existing:
        check(existing["title"] == title and existing["proof"] == proof, "changed_title")
        return item(existing)
    session.current(c)
    values = dict(
        book_id=session.book,
        snapshot_id=session.snap.snapshot_id,
        kind=session.kind,
        number=session.n,
        candidate=session.candidate,
        version=len(session.old) + 1,
        title=title,
    )
    data = dict(values, scope=session.scope, prefix=prefix(session.old), proof=proof)
    approved = Approved(**values, digest=_proof(data))
    c.execute(
        """INSERT INTO title_approvals(book_id,snapshot_id,scope,version,kind,number,candidate,title,prefix,proof,digest,published)
       VALUES(:book_id,:snapshot_id,:scope,:version,:kind,:number,:candidate,:title,:prefix,:proof,:digest,:published)""",
        dict(data, digest=approved.digest, published=int(session.kind == "volume")),
    )
    return approved


def task(c, run, turn, stage):
    args = (run.book, run.scope, turn, stage)
    row = c.execute(
        "SELECT task_id FROM title_steps WHERE (book_id,scope,turn,stage)=(?,?,?,?)", args
    ).fetchone()
    if row:
        return row[0]
    number = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (run.book,)).fetchone()[
        0
    ]
    graph.add(
        c,
        run.book,
        "planning",
        (
            graph.Task(
                number,
                "check",
                run.snap.snapshot_id,
                "题名",
                stage,
                chapter=run.chapter,
                optional=stage == "writer",
            ),
        ),
    )
    c.execute(
        "INSERT INTO title_steps(book_id,scope,turn,stage,task_id) VALUES(?,?,?,?,?)",
        (*args, number),
    )
    return number
