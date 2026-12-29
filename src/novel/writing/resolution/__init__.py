"""J04. Bind the optional choice to its own evidence and actual writer packet."""

import json
from dataclasses import dataclass, field

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.planning.book.materials import digest
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.workflow import graph
from novel.writing.dispatch import Verdict
from novel.writing.questions import lookup


@dataclass(frozen=True)
class Outcome:
    status: str
    decision: int
    question: int | None
    task: int | None
    receipt: str | None
    raw: bytes | None = field(default=None, repr=False)


def history(work):
    """Include the actual W03 exposure on subsequent W01 reviews."""
    req = work.req
    packet = work.gateway.prepare_target(work.batch.decision)
    call = work.gateway.service.latest(req.task_id)
    check(
        work.receipt()
        and call
        and call.state == "complete"
        and call.input_sha256 == work.batch.packet == packet.frozen.fingerprint,
        "wrong_disclosure",
    )
    return (
        Block(
            "既发材料",
            packet.compiled.system + "\n" + packet.compiled.user,
            RecordRef(req.book_id, "执笔决策", req.task_id, work.batch.revision),
            scope="private",
            reason=packet.frozen.fingerprint,
        ),
    )


class Resolution:
    def __init__(self, work, review, *, inquiry=None):
        self.work, self.review, self.inquiry = work, review, inquiry
        ((self.writer, self.packet),) = review.review_items
        check(
            self.writer.request.task_id == work.req.payload["writer"]
            and self.packet.frozen.fingerprint == work.batch.writer_packet
            and work.gateway.prepare_target(self.writer).frozen.fingerprint
            == work.batch.writer_packet,
            "wrong_writer",
        )

    def _record(self, c):
        return c.execute(
            "SELECT * FROM writing_resolutions WHERE book_id=? AND request_id=?", self.work.ids
        ).fetchone()

    def _bound(self, c):
        work = self.work
        row = work._row(c)
        check(row and row["status"] != "stale" and work._live(c, row), "writing_revoked")
        saved = self._record(c)
        if saved:
            check(
                saved["decision_id"] == row["decision_id"]
                and saved["task_id"] == row["task_id"]
                and digest(json.loads(saved["evidence"])) == saved["result_ref"]
                and (row["result_ref"] is None or row["result_ref"] == saved["result_ref"]),
                "changed_resolution",
            )
        return row, saved

    def _save(self, choice, evidence):
        def save(c):
            row = self.work._active(c)
            check(
                row["task_id"] == choice.task and row["state"] == "running", "different_operation"
            )
            c.execute(
                """INSERT INTO writing_resolutions
                (book_id,request_id,decision_id,task_id,evidence,result_ref) VALUES(?,?,?,?,?,?)""",
                (
                    *self.work.ids,
                    choice.decision,
                    choice.task,
                    canonical(evidence),
                    digest(evidence),
                ),
            )
            return self._record(c)

        return self.work.db.write(save)

    def run(self, release=None):
        work = self.work
        choice = work.current()
        check(choice and work.receipt(), "writing_revoked")
        row, saved = work.db.read(self._bound)
        if choice.status == "accepted":
            if not saved:
                if choice.destination in ("P07", "V02"):
                    lease = work.claim()
                    evidence = dict(
                        packet=work.batch.packet,
                        reply=row["reply_ref"],
                        issuing=choice.destination,
                        params=digest(row["params"]),
                        outcome="部分",
                    )
                else:
                    lease, evidence = self._investigate(choice, release)
                    if lease is None:
                        return Outcome(
                            "L05", choice.decision, choice.question_id, choice.task, None, evidence
                        )
                saved = self._save(choice, evidence)
            else:
                lease = work.claim()
            ref = saved["result_ref"]
            evidence = json.loads(saved["evidence"])
            work.collect(lease, ref)
            work.finish(
                lease,
                ref,
                Verdict(evidence["outcome"], changed=choice.destination in ("P07", "V02")),
            )
            choice = work.current()
            check(choice, "writing_revoked")
        if choice.status == "closed":
            work.gateway.approval.require(self.writer, self.packet)
            target = self.writer.schema.key.card
        elif choice.status == "held":
            target = "held"
        elif choice.destination in ("P07", "V02"):
            check(saved and choice.result_ref == saved["result_ref"], "missing_handoff")
            target = choice.destination
        else:
            target = self._renew(release, choice, saved)
        return Outcome(target, choice.decision, choice.question_id, choice.task, choice.result_ref)

    def amend(self, run, base):
        check(
            run.service is self.work.gateway.service
            and base.fingerprint == self.work.batch.writer_packet,
            "different_writer",
        )
        row, saved = self.work.db.read(self._bound)
        if row["status"] == "closed":
            return base
        check(row["status"] == "recheck" and saved and saved["packet"], "pending_resolution")
        draft = self._restore(run, base, json.loads(saved["evidence"]))
        check(draft.fingerprint == saved["packet"], "changed_replacement")
        return draft

    def followup(self, prior):
        if prior and prior[-1].reason == self.work.batch.packet:
            return tuple(prior)
        return (*prior, *history(self.work))

    def fence(self, c, plan, step, packet):
        row, saved = self._bound(c)
        check(
            step["writer"] == self.writer.request.task_id
            and plan.chapter == self.work.chapter
            and plan.branch == self.writer.request.branch,
            "wrong_resolution",
        )
        if row["status"] == "closed":
            check(packet == self.work.batch.writer_packet, "changed_original")
        else:
            check(
                row["status"] == "recheck"
                and saved
                and saved["packet"] == packet
                and saved["reviewer"] == step["reviewer"],
                "unapproved_resolution",
            )
        prior = tuple(x.reason for x in self.review.blocks[6:] if x.reason)
        self.work.gateway.approval.require_packet(
            self.work.req, plan.chapter, self.work.batch.packet, connection=c, history=prior
        )
        if row["status"] == "recheck":
            if row["destination"] == "W02":
                from .evidence import quotes

                check(self.inquiry and self.inquiry.db is self.work.db, "missing_inquiry")
                quotes(c, self.inquiry, self.writer, json.loads(saved["evidence"]))
            prior = (*prior, self.work.batch.packet)
        self.work.gateway.approval.require_packet(
            self.writer.request,
            plan.chapter,
            packet,
            connection=c,
            history=prior,
            review_request=f"审直写{step['reviewer']}",
        )

    def _investigate(self, choice, run):
        from . import evidence

        items = self.work.db.read(lambda c: lookup(c, self.work.req, self.work.batch.packet).items)
        item = next(x for x in items if x.question_id == choice.question_id)
        check(choice.action in item.actions, "unapproved_operation")
        if choice.destination == "W02":
            return evidence.recall(self, choice, item)
        check(
            choice.destination == "L04"
            and self.writer.schema.key.card == "W04"
            and not self.writer.external,
            "no_writer_example",
        )
        return evidence.example(self, run, choice, item)

    def _restore(self, run, base, source):
        from . import evidence

        if "scope" in source:
            return evidence.restore_example(self, run, base, source)
        return evidence.restore_quotes(self, run, base, source)

    def _renew(self, run, choice, saved):
        check(
            run
            and saved
            and choice.status == "recheck"
            and saved["result_ref"] == choice.result_ref,
            "missing_resolution",
        )
        check(
            run.service is self.work.gateway.service and run.resolution is self, "different_writer"
        )
        check(
            run.history
            == tuple(b for b in self.review.blocks[6:] if b.reason) + history(self.work),
            "missing_history",
        )
        p, view, step, _ = run._state()
        if not saved["packet"]:
            base = run._plain(p, view, step)
            check(base.fingerprint == self.work.batch.writer_packet, "changed_original")
            target = self._restore(run, base, json.loads(saved["evidence"]))

            def renew(c):
                current = self._bound(c)[1]
                check(
                    current
                    and not current["packet"]
                    and run._read(c)[2]["reviewer"] == step["reviewer"],
                    "already_changed",
                )
                writer = step["writer"]
                check(
                    not c.execute(
                        "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?", (run.book, writer)
                    ).fetchone(),
                    "already_sent",
                )
                graph.resume(c, run.book, writer, "decision_applied")
                run._reschedule(c, p, step)
                reviewer = run._read(c)[2]["reviewer"]
                c.execute(
                    "UPDATE send_reviews SET revoked=1 WHERE book_id=? AND target_task=? AND packet=?",
                    (run.book, writer, base.fingerprint),
                )
                c.execute(
                    "UPDATE writing_resolutions SET reviewer=?,packet=? WHERE book_id=? AND request_id=?",
                    (reviewer, target.fingerprint, *self.work.ids),
                )

            run.db.write(renew)
            p, view, step, _ = run._state()
        if run._status(step) == "W01":
            run._review(p, view, step).run(run.gateway, run._claim)
            step = run._state()[2]
        if run._status(step) != "W04":
            return "held"
        run.draft()
        return "W04"


def require_decided(c, snapshot, plan, writer, packet):
    """A static plan can retain optional questions. Verify their actual frozen handling."""
    key = snapshot.book_id, writer, snapshot.snapshot_id
    batch = c.execute(
        """SELECT * FROM question_batches
       WHERE book_id=? AND writer=? AND snapshot_id=? AND active""",
        key,
    ).fetchone()
    check(
        batch and json.loads(batch["scope"])[1:3] == [plan.position.task, plan.branch],
        "missing_question_batch",
    )
    ids = (snapshot.book_id, batch["request_id"])
    entries = dict(
        c.execute(
            """SELECT question_id, disposition FROM question_entries
         WHERE book_id=? AND request_id=?""",
            ids,
        )
    )
    check(
        set(plan.pending) <= entries.keys()
        and not set(entries.values()) & {"入选", "已选择", "处理中", "待复核"},
        "pending_resolution",
    )
    if not batch["decision_task"]:
        check(batch["writer_packet"] == packet, "changed_original")
        return None
    decision = c.execute(
        """SELECT d.*,o.state,o.result_ref,x.packet AS changed,x.evidence,x.result_ref AS receipt
       FROM writing_decisions d JOIN send_reviews a ON a.review_id=d.review_id
       LEFT JOIN writing_operations o ON o.book_id=d.book_id AND o.task_id=d.task_id
       LEFT JOIN writing_resolutions x ON x.book_id=d.book_id AND x.decision_id=d.decision_id
       WHERE d.book_id=? AND d.request_id=? AND NOT a.revoked AND a.packet=d.packet""",
        ids,
    ).fetchone()
    check(
        decision
        and decision["packet"] == batch["packet"]
        and decision["status"] in ("closed", "recheck"),
        "missing_decision",
    )
    if decision["task_id"]:
        check(
            decision["state"] == "done"
            and decision["result_ref"] == decision["receipt"]
            and decision["receipt"] == digest(json.loads(decision["evidence"]))
            and decision["destination"] in ("L04", "W02"),
            "missing_resolution",
        )
    expected = batch["writer_packet"] if decision["status"] == "closed" else decision["changed"]
    check(expected == packet, "changed_resolution")
    return batch["packet"]


def committed(c, release, plan, step, packet):
    """E08 rechecks the wire and current authority without reopening completed tasks."""
    pin = require_decided(c, release.snapshot, plan, step["writer"], packet)
    if pin:
        unit = release.resolution
        check(
            unit and unit.work.db is release.db and pin == unit.work.batch.packet,
            "missing_resolution",
        )
        unit.fence(c, plan, step, packet)
    return pin
