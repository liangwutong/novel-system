"""E09. The single chapter publication entry point; all authority comes from live book state."""

from dataclasses import replace

from novel.core.material import Domain, Kind, MaterialError, RecordRef, Source
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.storage.commit import Change, Effect
from novel.storage.sqlite import sources
from novel.verify import titles
from novel.workflow import graph
from novel.workflow.lease import Lost

from . import duties, entities, evidence


def _advance(c, req, after, state):
    b, n = after.book_id, after.last_chapter
    titles.publish(c, req.expected, state.title)
    if state.terminal:
        used = c.execute(
            """UPDATE terminal_permits SET state='consumed'
               WHERE book_id=? AND chapter=? AND snapshot_id=? AND digest=? AND state='active'""",
            (b, n, req.expected.snapshot_id, state.terminal.permit),
        )
        check(used.rowcount == 1, "inactive_permit")
    graph.report(c, b, req.task_id, req.fingerprint)
    graph.approve(c, b, req.task_id)
    graph.seal(c, b, (req.task_id,))
    # A second admitted intent loses its authority, even if another worker already claimed it.
    c.execute(
        """UPDATE tasks SET state='stale',reason='chapter_locked'
                 WHERE book_id=? AND chapter=? AND state NOT IN ('done','stale')
                 AND (acceptance='lock' OR kind='write')""",
        (b, n),
    )
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    label, role = ("整书核验", "F05") if state.terminal else ("锁后影响分析", "impact")
    graph.add(
        c, b, req.run_id, (graph.Task(task, "check", after.snapshot_id, label, role, chapter=n),)
    )
    return task


class Publisher:
    def __init__(self, preflight):
        self.gate = preflight
        self.committer = preflight.release.gateway.committer

    def submit(self, req):
        gate = self.gate
        prior = self.committer.lookup("lock", req)
        if prior:
            return prior
        # This is the only step that can wait on the comparison service. Immutable blobs
        # are staged by digest. No book reader sees them before the SQLite commit.
        try:
            state = gate.confirm(req)
            number, revision, _ = req.payload["final"]
            src = Source(Domain.FINAL, gate.book, number, revision)
            text = state.candidate.text.encode("utf-8")
            original = gate.store.put(src, Kind.ORIGINAL, text)
            body = gate.store.put(src, Kind.TEXT, text)
            key = LogicalKey(
                f"{gate.book}.task", req.run_id, "root", "lock", req.branch or "root", req.task_id
            )
            lease = gate.service.claim(req.task_id, "定稿", key)
        except (MaterialError, graph.GraphError, Lost):
            # A worker may have finished while this caller was validating or claiming.
            # Never hide a failure after entering the actual commit.
            prior = self.committer.lookup("lock", req)
            if prior:
                return prior
            raise

        def write(c, current):
            live = gate.fence(c, req)
            check(
                not c.execute(
                    "SELECT 1 FROM chapter_locks WHERE book_id=? AND permit IS NOT NULL",
                    (gate.book,),
                ).fetchone(),
                "book_finished",
            )
            after = replace(
                current,
                snapshot_id=f"locked{number}",
                last_chapter=number,
                memory=current.memory + 1,
            )
            final = sources.register(c, gate.store, original, body)
            rows = evidence.write(c, after, live.review.aggregate, final)
            mapping = entities.write(c, after, live, rows)
            duties.write(c, after, live, rows)
            task = _advance(c, req, after, live)
            moment = evidence.chapter_day(live.candidate.manifest)
            c.execute(
                """INSERT INTO chapter_locks(book_id,chapter,request_id,snapshot_id,heading,
                   volume_title,volume,moment,chars,permit,successor,event_count,events_digest)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    gate.book,
                    number,
                    req.request_id,
                    after.snapshot_id,
                    live.title.digest,
                    live.volume.digest,
                    live.volume.number,
                    moment,
                    live.candidate.chars,
                    live.plan.permit,
                    task,
                    len(rows),
                    evidence.digest(rows),
                ),
            )
            return Change(
                after,
                (
                    RecordRef(gate.book, "定稿", number, revision),
                    RecordRef(gate.book, "章记忆", number, after.memory),
                ),
                mapping=mapping,
                successors=(task,),
                effects=(Effect("chapter_index", after.snapshot_id),),
            )

        return self.committer.lock(req, guard=gate.service.guard(lease, req), write=write)
