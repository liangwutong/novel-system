"""D14. Prepare a single replacement, preserving the first physical reply as evidence."""

from dataclasses import dataclass, replace
from hashlib import sha256

from novel.core.material import Domain, Kind, RecordRef, Request, Source
from novel.core.material.model import check
from novel.gateway.dispatch import journal
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.storage.sqlite import sources
from novel.workflow import graph
from novel.writing import receive

from . import seam

CONTENT_FAILURES = frozenset({"empty", "mixed", "schema_error", "interrupted", "truncated"})


def _sha(s):
    return sha256(s.encode()).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class Continuation(receive.Scene):
    @property
    def key(self):
        return RoundKey("W04", "continue")

    def instruction(self, viewpoint):
        return (
            f"第{self.chapter}章第{self.number}场，{viewpoint}视角。只补齐未完内容，勿重复、扩写或匆忙跳过转折。"
            f"下方接续位置是本场已写正文。沿着未完的动作接下去，不重写已经发生的部分。"
            f"全场委托为“{self.required}”。续完所缺的部分，写至“{self.stop}”即止。可自行决定“{self.freedom}”。"
        )


def lookup(c, book, original):
    return c.execute(
        """SELECT t.*,r.decision,r.revoked,r.packet FROM draft_retries t
       LEFT JOIN send_reviews r ON r.book_id=t.book_id AND r.target_task=t.writer
          AND r.request_id='审补稿'||t.reviewer
       WHERE t.book_id=? AND t.original=?""",
        (book, original),
    ).fetchone()


def _origin(original):
    req = original.job.request
    return Source(Domain.CANDIDATE, req.book_id, req.task_id, original.scene.revision, req.branch)


def _register(r, original, call, saved):
    kept = seam.prefix(original.scene, saved)
    files = ()
    if kept:
        files = tuple(
            r.store.put(_origin(original), k, kept.encode()) for k in (Kind.ORIGINAL, Kind.TEXT)
        )

    def record(c):
        plan, _, release, _ = r._read(c)
        check(release["writer"] == call.task_id and r._status(release) == "W04", "draft_changed")
        existing = lookup(c, r.book, call.task_id)
        if existing:
            check(existing["result_ref"] == saved.result_ref, "changed_response")
            return
        row = c.execute(
            """SELECT t.input_sha256,t.result_ref,t.state,d.status FROM task_calls t
          JOIN dispatch_replies d USING(book_id,task_id,attempt,result_ref)
          WHERE t.book_id=? AND t.task_id=? ORDER BY attempt DESC LIMIT 1""",
            (r.book, call.task_id),
        ).fetchone()
        check(
            row
            and tuple(row) == (original.fingerprint, saved.result_ref, call.state, saved.status)
            and call.state in ("complete", "fragment")
            and saved.status in CONTENT_FAILURES,
            "unresolved_draft",
        )
        r.gateway.approval.require_packet(
            original.job.request, plan.chapter, original.fingerprint, connection=c
        )
        if files:
            sources.register(c, r.store, *files, branch=plan.branch)
        graph.skip(c, r.book, call.task_id, "empty")
        reviewer = c.execute(
            "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (r.book,)
        ).fetchone()[0]
        writer = reviewer + 1
        snap = r.snapshot.snapshot_id
        graph.add(
            c,
            r.book,
            "planning",
            (
                graph.Task(reviewer, "check", snap, "补稿合读", "W01", chapter=plan.chapter),
                graph.Task(
                    writer,
                    "write",
                    snap,
                    "断点续写" if kept else "重写本场",
                    "W04",
                    chapter=plan.chapter,
                    revision=original.scene.revision + 1,
                    optional=True,
                ),
            ),
            (graph.Edge(reviewer, release["task_id"]), graph.Edge(writer, reviewer)),
        )
        c.execute(
            "INSERT INTO draft_retries VALUES(?,?,?,?,?,?,?,?)",
            (
                r.book,
                call.task_id,
                call.attempt,
                saved.result_ref,
                len(kept),
                _sha(kept),
                reviewer,
                writer,
            ),
        )

    r.db.write(record)


def schedule(r, original):
    call = r.service.latest(original.job.request.task_id)
    check(call and call.input_sha256 == original.fingerprint, "unrelated_response")
    saved = journal.load(r.db, call)
    check(
        saved
        and saved.key == original.scene.key
        and saved.status in CONTENT_FAILURES
        and (saved.result.usage or r.service.runtime.scope.space == "replay"),
        "reconcile_required",
    )
    _register(r, original, call, saved)


def _retained(r, original, row):
    if not row["prefix_end"]:
        check(row["prefix_sha256"] == _sha(""), "bad_prefix")
        return "", None
    src = _origin(original)
    version = r.db.read(lambda c: sources.load(c, r.store, src, branch=src.branch))
    kept = r.store.read(version.text).decode()
    check(
        len(kept) == row["prefix_end"] and version.text.sha256 == row["prefix_sha256"], "bad_prefix"
    )
    # Reuse the last complete paragraphs. Never include the incomplete tail.
    usable = [p for p in version.paragraphs if p.start < p.end]
    first, last = usable[-3:][0], usable[-1]
    quote = version.excerpt(first.number, 0, last.number, last.end - last.start)
    return kept, Block("接缝", quote.quote, quote, scope="draft")


def replacement(r, plan, view, original, row):
    kept, end = _retained(r, original, row)
    scene = original.scene
    revision = scene.revision + 1
    blocks = view.writer_blocks
    if kept:
        scene = Continuation(
            scene.chapter,
            scene.number,
            revision,
            scene.minimum,
            scene.maximum,
            "接上本场已写末段",
            scene.stop,
            scene.required,
            scene.freedom,
        )
        blocks = tuple(b for b in blocks if b.slot != "接缝") + (end,)
    else:
        scene = replace(scene, revision=revision)
    writer = row["writer"]
    req = Request(
        r.book,
        "planning",
        writer,
        f"补稿{writer}",
        r.snapshot,
        dict(parent=original.fingerprint, reply=row["result_ref"], prefix=row["prefix_sha256"]),
        branch=plan.branch,
    )
    last = r.service.latest(writer)
    draft = receive.prepare(
        r.writing,
        req,
        scene,
        blocks=blocks,
        receiver=original.job.receiver,
        reviewer=original.job.reviewer,
        viewpoint=view.viewpoint,
        cutoff=r.snapshot.last_chapter,
        moment=r.moment,
        profile=r.profiles.get(scene.key),
        attempt=last.attempt + int(last.state == "rejected") if last else 1,
    )
    first = r.writing.prepare(original.job)
    fresh = r.writing.prepare(draft.job)
    check(
        first.wire.route == fresh.wire.route and first.frozen.fingerprint == original.fingerprint,
        "writer_changed",
    )
    return draft, kept


def prior_text(compiled):
    """A later reviewer needs the book disclosure. Original examples stay on the approved packet."""
    if compiled.reading:
        from novel.writing.scenes.ledger import disclosure

        return disclosure(compiled)
    return compiled.system + "\n" + compiled.user


def after_decision(release):
    """Joint approval excludes its own W03, but the next W01 must see it."""
    unit = getattr(release, "resolution", None)
    return unit.followup(release.history) if unit else release.history


def review(r, plan, view, original, row, draft):
    first = r.writing.prepare(original.job)
    prior = Block(
        "既发材料",
        prior_text(first.compiled),
        RecordRef(r.book, "首稿实发", row["original"], original.scene.revision),
        scope="private",
        reason=original.fingerprint,
    )
    task = row["reviewer"]
    request = Request(
        r.book,
        "planning",
        task,
        f"审补稿{task}",
        r.snapshot,
        dict(packet=draft.fingerprint),
        branch=plan.branch,
    )
    origin = RecordRef(r.book, "章计划", plan.chapter, plan.version)
    return r.gateway.approval.prepare(
        r.gateway,
        request,
        (draft.job,),
        limits=Block("限制", view.limits, origin, scope="private"),
        basis=Block("私有依据", view.basis, origin, scope="private"),
        history=(*after_decision(r), prior),
        profile=r.profiles.get(RoundKey("W01")),
    )


def refresh(r, row):
    """Re-approve a changed transport attempt. This never allocates another revision."""

    def attach(c):
        p, _, _, _ = r._read(c)
        current = lookup(c, r.book, row["original"])
        check(
            current["reviewer"] == row["reviewer"]
            and current["decision"] == "可发送"
            and not current["revoked"]
            and not c.execute(
                "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=? AND state!='rejected'",
                (r.book, row["writer"]),
            ).fetchone(),
            "unresolved_call",
        )
        task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (r.book,)).fetchone()[
            0
        ]
        graph.add(
            c,
            r.book,
            "planning",
            (
                graph.Task(
                    task, "check", r.snapshot.snapshot_id, "补稿重审", "W01", chapter=p.chapter
                ),
            ),
            (graph.Edge(row["writer"], task),),
        )
        c.execute(
            "UPDATE draft_retries SET reviewer=? WHERE book_id=? AND original=?",
            (task, r.book, row["original"]),
        )

    r.db.write(attach)
