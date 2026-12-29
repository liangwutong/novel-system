"""D13. Turn one authorized scene into an exact W04 packet, with a separate W01 decision."""

import json
from dataclasses import asdict, replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import chapter, ending
from novel.planning.book.materials import digest
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph
from novel.writing import receive

from .projection import Assignment, Missing, _project


class Release:
    """The chapter root remains usable for evidence rechecks until candidate handoff."""

    def __init__(
        self,
        gateway,
        store,
        receivers,
        snapshot,
        *,
        scene=1,
        moment=0,
        history=(),
        profiles=None,
        examples=None,
        allow_questions=False,
        resolution=None,
        segment=None,
        trial=None,
        seam_authority=None,
        **context,
    ):
        self.gateway = gateway
        self.writing = gateway.writer_gateway or gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.store = store
        self.receivers = receivers
        self.snapshot = snapshot
        self.scene = scene
        self.moment = moment
        self.history = tuple(history)
        self.chapter_title_rule = None  # Set on the chapter root for post-title corrections.
        self.profiles = profiles or {}
        self.examples = examples
        self.allow_questions = allow_questions
        self.resolution = resolution
        self.segment = segment
        self.trial = trial
        check(
            seam_authority is None or (not trial and snapshot.last_chapter and scene == 1),
            "wrong_seam_view",
        )
        self.seam_authority = seam_authority
        self.context = context
        check(gateway.approval and snapshot.book_id == self.book, "release_scope")

    def enable_questions(self):
        """Open P08 for an approved chapter awaiting its J01 decision review."""
        check(self.allow_questions or self.resolution is not None, "question_path_required")

        def enable(c):
            p = chapter.results(c, self.snapshot)
            self._permit(c, p)
            root = graph.current(c, self.book, p.task)
            check(
                p.pending
                and graph.head(c, self.book) == self.snapshot
                and root["acceptance"] == "P08"
                and root["kind"] == "prepare"
                and root["snapshot_id"] == self.snapshot.snapshot_id
                and graph.valid(c, root),
                "wrong_question_root",
            )
            if root["reason"] == "pending_questions":
                graph.resume(c, self.book, p.task, "question_handler_ready")
            return p.pending

        return self.db.write(enable)

    def _claim(self, task):
        return self.service.claim(
            task,
            "release",
            LogicalKey(f"{self.book}.task", "planning", "root", "P08", "main", task),
        )

    def _permit(self, c, plan):
        if plan.permit:
            permit = ending.active(c, self.snapshot, plan.permit)
            check(
                (permit.chapter, permit.version, permit.start_receipt)
                == (plan.chapter, plan.version, plan.start_receipt),
                "wrong_permit",
            )

    def restore(self, c, parent):
        """Reconstruct a finished scene for a new review. Do not claim or reopen its root."""
        h = c.execute(
            """SELECT h.manifest,h.original,h.branch,h.revision,r.input_sha256,t.result_ref
              FROM candidate_handoffs h
              JOIN receipts r ON r.book_id=h.book_id AND r.task_id=h.parent
                AND r.operation='candidate_handoff' AND r.request_id=?
                AND r.expected=h.snapshot_id AND r.actual=h.snapshot_id
              JOIN tasks t ON t.book_id=h.book_id AND t.task_id=h.parent
                AND t.snapshot_id=h.snapshot_id AND t.state='done' AND t.outcome='value'
              WHERE h.book_id=? AND h.parent=? AND h.snapshot_id=?
              ORDER BY h.revision ASC LIMIT 1""",
            (f"候选{parent}", self.book, parent, self.snapshot.snapshot_id),
        ).fetchone()
        check(h, "missing_history")
        m = json.loads(h["manifest"])
        signed = Request(
            self.book,
            "planning",
            parent,
            f"候选{parent}",
            self.snapshot,
            dict(manifest=fingerprint(m)),
            branch=h["branch"],
        )
        check(
            signed.fingerprint == h["input_sha256"] == h["result_ref"]
            and h["original"] == m["original"]
            and h["revision"] == m["revision"]
            and h["branch"] == m["branch"],
            "changed_history",
        )
        if "selection" in m:
            from novel.writing.select.evidence import restore

            plan, view, row, key = restore(c, self, m)
            check(plan.task == parent and m["plan"] == plan.receipt, "changed_history")
            return plan, view, row, key
        p, view, row, key = self._read(c, completed=parent)
        check(
            p.task == parent
            and p.receipt == m["plan"]
            and p.chapter == m["chapter"]
            and p.branch == m["branch"]
            and self.scene == m["scene"]
            and key == m["context"]
            and row
            and row["result_ref"] == m["assignment"]
            and row["writer"] == m["original"]
            and self._status(row) == "W04",
            "changed_history",
        )
        self.gateway.approval.require_packet(
            self._writer_request(p, row),
            p.chapter,
            m["calls"][0]["packet"],
            history=tuple(x.reason for x in self.history),
            connection=c,
            review_request=f"审直写{row['reviewer']}",
        )
        return p, view, row, key

    def _read(self, c, *, completed=None):
        if self.trial:
            check(not completed and not self.segment, "trial_scope")
            row = self._latest(c, self.trial.root)
            task = row["task_id"] if row and row["result_ref"] is None else self.trial.root
            p, view = self.trial.project(c, self, task)
        else:
            p = chapter.results(c, self.snapshot)
            self._permit(c, p)
            if p.trial_end:
                # Only a later scene of the selected branch may be newly assigned.
                check(
                    self.segment
                    and self.scene > p.trial_end
                    and self.segment.prior
                    and "selection" in self.segment.prior[0].candidate.manifest,
                    "selected_trial_only",
                )
            if self.segment:
                from novel.writing.scenes.ledger import current, signature

                u = self.segment
                current(c, self.snapshot, u, store=self.store)
                check(u.root == p.task, "wrong_scene_parent")
                check(
                    signature(
                        p,
                        u.first,
                        u.last,
                        u.epoch,
                        u.prior,
                        self.moment,
                        (u.minimum, u.maximum),
                        self.context,
                    )
                    == u.chain,
                    "changed_scene",
                )
                p = replace(p, task=self.segment.parent)
            row = self._latest(c, p.task)
            working = p
            if row and row["result_ref"] is None:
                working = replace(p, task=row["task_id"])
            view = _project(
                c,
                self.store,
                self.snapshot,
                working,
                completed,
                scene=self.scene,
                moment=self.moment,
                _questions=self.allow_questions or self.resolution is not None,
                seam_authority=self.seam_authority,
                **({"segment": self.segment} if self.segment else {}),
                **self.context,
            )
        key = digest(
            [
                self.scene,
                self.moment,
                self.context,
                asdict(self.snapshot),
                p.receipt,
                p.permit,
                [asdict(self.receivers[r]) for r in ("P08", "W01", "W04")],
                [b.text for b in (*view.blocks, *view.writer_blocks)],
                view.limits,
                view.basis,
                *([self.segment.chain] if self.segment else []),
            ]
        )
        if row:
            check(row["context"] == key, "changed_projection")
            if row["response"]:
                check(
                    row["state"] == "done"
                    and row["chosen"] == row["result_ref"]
                    and row["selected_text"]
                    and canonical(json.loads(row["selected_text"])) == row["response"],
                    "missing_assignment",
                )
        return p, view, row, key

    def _latest(self, c, parent):
        return c.execute(
            """SELECT s.*,t.state,t.result_ref AS chosen,r.decision,r.revoked,d.content AS selected_text,e.status AS example_status
          FROM release_steps s JOIN tasks t USING(book_id,task_id,parent)
          LEFT JOIN writer_examples e ON e.book_id=s.book_id AND e.writer=s.writer
          LEFT JOIN dispatch_replies d ON d.book_id=s.book_id AND d.task_id=s.task_id
            AND d.result_ref=s.result_ref AND d.status='accepted'
          LEFT JOIN send_reviews r ON r.book_id=s.book_id AND r.target_task=s.writer
            AND r.request_id='审直写'||s.reviewer
          WHERE s.book_id=? AND s.parent=? AND s.scene=? ORDER BY s.turn DESC,r.review_id DESC LIMIT 1""",
            (self.book, parent, self.scene),
        ).fetchone()

    def _state(self):
        return self.db.read(self._read)

    @staticmethod
    def _status(row):
        if not row or not row["response"]:
            return "P08"
        if row["revoked"]:
            return "revoked"
        if not row["writer"] or row["decision"] in ("需改写", "需补证"):
            return "read" if row["turn"] == 1 else "replan"
        return "W04" if row["decision"] == "可发送" else "W01"

    def status(self):
        p, view, row, _ = self._state()
        status = self._status(row)
        if status == "revoked" and row["example_status"] == "chosen":
            return "withdraw"
        if self.examples and status == "W01":
            return self.examples.status(self, row)
        if status == "W04":
            call = self.service.latest(row["writer"])
            if call and call.state == "rejected" and row["example_status"] == "chosen":
                return "withdraw"
            if call is None or call.state == "rejected":
                draft = self._draft(p, view, row)
                try:
                    self.gateway.approval.require(draft.job, self.writing.prepare(draft.job))
                except DispatchError as err:
                    if str(err) == "history_changed" or (
                        str(err) == "missing_approval" and call is not None
                    ):
                        return "refresh"
                    raise
        if status in ("read", "replan", "revoked") and row["writer"]:
            # A crash after the W01 commit may leave an unissued optional job ready.
            def retire(c):
                writer = graph.current(c, self.book, row["writer"])
                latest = c.execute(
                    "SELECT decision,revoked FROM send_reviews WHERE book_id=? AND target_task=? ORDER BY review_id DESC LIMIT 1",
                    (self.book, row["writer"]),
                ).fetchone()
                if (
                    writer["state"] in ("ready", "waiting")
                    and latest
                    and (latest["revoked"] or latest["decision"] != "可发送")
                ):
                    graph.skip(c, self.book, row["writer"], "empty")

            self.db.write(retire)
        return status

    def refresh(self):
        """A changed disclosure set or a new physical attempt needs a separate W01 receipt."""
        check(self.status() == "refresh", "review_not_due")

        def schedule(c):
            p, _, row, _ = self._read(c)
            writer = row["writer"]
            current = graph.current(c, self.book, writer)
            check(
                self._status(row) == "W04"
                and current["state"] in ("waiting", "ready")
                and not c.execute(
                    "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=? AND state<>'rejected'",
                    (self.book, writer),
                ).fetchone(),
                "already_sent",
            )
            self._reschedule(c, p, row)

        self.db.write(schedule)

    def _reschedule(self, c, p, row):
        writer = row["writer"]
        reviewer = c.execute(
            "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
        ).fetchone()[0]
        graph.add(
            c,
            self.book,
            "planning",
            (
                graph.Task(
                    reviewer,
                    "check",
                    self.snapshot.snapshot_id,
                    "实发变化重审",
                    "W01",
                    chapter=p.chapter,
                ),
            ),
            (graph.Edge(reviewer, row["task_id"]), graph.Edge(writer, reviewer)),
        )
        c.execute(
            "UPDATE release_steps SET reviewer=? WHERE book_id=? AND task_id=?",
            (reviewer, self.book, row["task_id"]),
        )

    def _public(self, plan, view, job_id, turn, key):
        card = RoundKey("P08", "trial" if self.trial else "main")
        profile = self.profiles.get(card)
        schema = ReplySchema(
            card, (Assignment, Missing), selector=None, route=self.gateway.route_for(card, profile)
        )
        blocks = view.blocks
        if turn == 2:
            reminder = Block(
                "必要行动",
                "已按当前时点重新核过本场原句。仅用所给内容，不能补证则逐条交缺项。",
                RecordRef(self.book, "章计划", plan.chapter, plan.version),
            )
            blocks = (*blocks, reminder)
        request = Request(
            self.book,
            "planning",
            job_id,
            f"公开{job_id}",
            self.snapshot,
            dict(context=key, turn=turn),
            parent=plan.task,
            branch=plan.branch,
        )
        return Job(
            request,
            schema,
            blocks,
            self.receivers["P08"],
            "planning",
            view.viewpoint,
            self.snapshot.last_chapter,
            self.moment,
            chapter=plan.chapter,
            scene=self.scene,
            step=turn,
            profile=profile,
        )

    def _enroll(self, p, view, old, key):
        turn = old["turn"] + 1 if old else 1
        task = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )
        job = self._public(p, view, task, turn, key)
        packet = self.gateway.prepare(job).frozen.fingerprint

        def enroll(c, s):
            self._permit(c, p)
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "prepare",
                        s.snapshot_id,
                        "公开任务",
                        "P08",
                        chapter=p.chapter,
                        parent=p.task,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO release_steps(book_id,parent,scene,turn,task_id,packet,context) VALUES(?,?,?,?,?,?,?)",
                (self.book, p.task, self.scene, turn, task, packet, key),
            )
            return Change(s, (RecordRef(self.book, "公开轮", task, turn),), successors=(task,))

        request = Request(
            self.book,
            "planning",
            p.task,
            f"公开派{p.task}_{self.scene}_{turn}",
            self.snapshot,
            dict(packet=packet),
            branch=p.branch,
        )
        self.gateway.committer.apply(
            "release_schedule",
            request,
            guard=self.service.guard(self._claim(p.task), request),
            write=enroll,
        )

    def reread(self):
        check(self.status() == "read", "reread_not_allowed")
        p, view, old, key = self._state()
        self._enroll(p, view, old, key)

    def _save(self, p, row):
        def save(c, s, answer, ref):
            self._permit(c, p)
            writer = reviewer = None
            if isinstance(answer.value, Assignment):
                reviewer = c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
                ).fetchone()[0]
                writer = reviewer + 1
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            reviewer,
                            "check",
                            s.snapshot_id,
                            "主笔实发审核",
                            "W01",
                            chapter=p.chapter,
                        ),
                        graph.Task(
                            writer,
                            "trial" if self.trial else "write",
                            s.snapshot_id,
                            "主笔直写",
                            "W04",
                            chapter=p.chapter,
                            revision=self._revision(row),
                            optional=True,
                        ),
                    ),
                    (graph.Edge(reviewer, row["task_id"]), graph.Edge(writer, reviewer)),
                )
            c.execute(
                "UPDATE release_steps SET result_ref=?,response=?,reviewer=?,writer=? WHERE book_id=? AND task_id=?",
                (
                    ref,
                    canonical(answer.value.model_dump()),
                    reviewer,
                    writer,
                    self.book,
                    row["task_id"],
                ),
            )
            return Change(
                s,
                (RecordRef(self.book, "公开任务", row["task_id"], row["turn"]),),
                successors=(reviewer,) if reviewer else (),
            )

        return save

    def _writer_request(self, p, row):
        return Request(
            self.book,
            "planning",
            row["writer"],
            f"直写{row['writer']}",
            self.snapshot,
            dict(assignment=row["result_ref"], scope=row["context"]),
            branch=p.branch,
        )

    def _draft(self, p, view, row, *, received=None):
        base = self._plain(p, view, row)
        mode = row["example_status"]
        check(mode not in ("select", "lookup"), "examples_pending")
        if received is not None:
            check(bool(received["origins"]["reading"]) == (mode == "chosen"), "changed_example")
        if mode == "chosen":
            check(self.examples, "missing_study")
            if received is None:
                base = self.examples.draft(self, p, view, row, base)
            else:
                from novel.writing.examples.selection import restore

                base = restore(self, base, received)
        return self.resolution.amend(self, base) if self.resolution is not None else base

    def _revision(self, row):
        return self.segment.revision(row["turn"]) if self.segment else row["turn"]

    def _plain(self, p, view, row):
        text = Assignment.model_validate_json(row["response"])
        check(view.accept(text), "assignment_out_of_scope")
        scene = receive.Scene(
            p.chapter,
            self.scene,
            self._revision(row),
            view.minimum,
            view.maximum,
            view.start,
            view.stop,
            text.给主笔的任务,
            view.freedom,
            trial=self.trial is not None,
        )
        req = self._writer_request(p, row)
        last = self.service.latest(row["writer"])
        return receive.prepare(
            self.writing,
            req,
            scene,
            blocks=view.writer_blocks,
            receiver=self.receivers["W04"],
            reviewer=self.receivers["W01"],
            viewpoint=view.viewpoint,
            cutoff=self.snapshot.last_chapter,
            moment=self.moment,
            profile=self.profiles.get(scene.key),
            attempt=last.attempt + int(last.state == "rejected") if last else 1,
        )

    def _review(self, p, view, row):
        target = self._draft(p, view, row)
        req = Request(
            self.book,
            "planning",
            row["reviewer"],
            f"审直写{row['reviewer']}",
            self.snapshot,
            dict(packet=target.fingerprint),
            branch=p.branch,
        )
        origin = RecordRef(self.book, "章计划", p.chapter, p.version)
        return self.gateway.approval.prepare(
            self.gateway,
            req,
            (target.job,),
            limits=Block("限制", view.limits, origin, scope="private"),
            basis=Block("私有依据", view.basis, origin, scope="private"),
            history=self.history,
            profile=self.profiles.get(RoundKey("W01")),
        )

    def _next(self):
        p, view, row, key = self._state()
        if not row:
            self._enroll(p, view, None, key)
            p, view, row, key = self._state()
        status = self._status(row)
        if status == "P08":
            return self._public(p, view, row["task_id"], row["turn"], key), None, p, view, row
        check(status == "W01", "no_release_round")
        if self.examples:
            check(self.examples.status(self, row) == "W01", "examples_pending")
        review = self._review(p, view, row)
        return review.job, review, p, view, row

    def job(self):
        return self._next()[0]

    def _guard_questions(self, plan, row):
        if self.resolution is not None or self.trial:
            return
        batch = self.db.read(
            lambda c: c.execute(
                """SELECT decision_task FROM question_batches WHERE book_id=? AND writer=?
                AND active ORDER BY revision DESC LIMIT 1""",
                (self.book, row["writer"]),
            ).fetchone()
        )
        check(not (batch and batch[0]) and (not plan.pending or batch), "question_path_required")

    def execute(self):
        if self.examples and self.status() in ("learning", "L05"):
            return self.examples.execute(self)
        job, review, p, view, row = self._next()
        if review:
            self._guard_questions(p, row)
            delivered = review.run(self.gateway, self._claim)
            self.status()
            return delivered
        return submit(
            self.gateway,
            job,
            self._claim,
            expected=row["packet"],
            check=view.accept,
            write=self._save(p, row),
        )

    def draft(self):
        p, view, row, _ = self._state()
        check(self._status(row) == "W04", "unapproved_assignment")
        self._guard_questions(p, row)
        draft = self._draft(p, view, row)
        self.gateway.approval.require(draft.job, self.writing.prepare(draft.job))
        if draft.job.external:
            self.examples.ready(draft)
        return draft
