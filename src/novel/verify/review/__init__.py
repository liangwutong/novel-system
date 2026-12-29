"""E03. Each reading has an isolated request and only the final comparison decides eligibility."""

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Budget
from novel.storage.commit import Change
from novel.workflow import graph

from . import judgment
from .ledger import Chain, Report, assessed, effective, enroll, overlap_verdicts, results, task_id

__all__ = ["Audit", "Report", "results", "assessed", "effective", "overlap_verdicts"]


class Audit:
    def __init__(
        self,
        gateway,
        store,
        receiver,
        snapshot,
        parent,
        *,
        questions=(),
        semantic=None,
        profiles=None,
        budget=None,
    ):
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.store = store
        self.receiver = receiver
        self.snapshot = snapshot
        self.book = snapshot.book_id
        self.parent = parent
        self.questions = tuple(questions)
        self.semantic = semantic
        self.profiles = profiles or {}
        self.budget = budget or Budget()
        check(self.book == self.service.book and receiver.role == "V02", "review_scope")

    def _read(self, c):
        return Chain(c, self.store, self.snapshot, self.parent, self.questions)

    def _claim(self, task):
        return self.service.claim(
            task, "审校", LogicalKey(f"{self.book}.task", "planning", "root", "V02", "main", task)
        )

    def _job(self, state, task, packet):
        draft = state.aggregate.candidate
        req = Request(
            self.book,
            "planning",
            task,
            f"核章{task}",
            self.snapshot,
            dict(step=state.step, basis=state.basis, mode=state.mode),
            parent=state.root,
            branch=draft.branch,
        )
        key = RoundKey("V02", state.mode)
        profile = self.profiles.get(state.mode)
        schema = ReplySchema(key, state.model, route=self.gateway.route_for(key, profile))
        blocks = packet.blocks
        if self.semantic is not None and state.mode == "compare":
            from novel.prompts.compile import Block

            blocks += (
                Block(
                    "必核项",
                    "只在证据不足且影响行动、披露资格或重要关系时补查。逐题在待查处填本稿引句中的人物原称，缺哪一步用“关系｜问题”“知情｜问题”或“未完事项｜问题”。问题不含预期结论。普通细节随本项核实。",
                    RecordRef(self.book, "语义查证", state.root, self.snapshot.memory),
                    "private",
                ),
            )
        return Job(
            req,
            schema,
            blocks,
            self.receiver,
            "review",
            packet.viewpoint,
            self.snapshot.last_chapter,
            packet.moment,
            chapter=draft.chapter,
            scene=1,
            step=state.step,
            profile=profile,
            budget=self.budget,
        )

    def supplement(self):
        """Only evidence-backed questions can reopen a sealed lookup, once."""
        from novel.verify.semantic.handoff import supplement

        self.db.write(lambda c: supplement(c, self.store, self.snapshot, self.parent))
        return self.schedule()

    def recheck_reading(self):
        """Re-open only the selected original passage referred back by W06 or W05."""
        from .ledger import reopen_reading

        self.db.write(lambda c: reopen_reading(c, self.store, self.snapshot, self.parent))
        return self.schedule()

    def schedule(self):
        from novel.writing.draft.handoff import ACTIVE

        if not self.db.read(
            lambda c: c.execute(
                f"""SELECT 1 FROM candidate_reviews r JOIN candidate_handoffs h USING(book_id,writer)
            WHERE h.book_id=? AND h.parent=? AND h.snapshot_id=?
              AND h.revision=(SELECT max(revision) FROM {ACTIVE} WHERE book_id=h.book_id AND parent=h.parent)""",
                (self.book, self.parent, self.snapshot.snapshot_id),
            ).fetchone()
        ):
            self.db.write(
                lambda c: enroll(c, self.store, self.snapshot, self.parent, self.questions)
            )
        state = self.db.read(self._read)
        if state.pending:
            return (state.step,)
        if state.status:
            self._finish(state)
            return ()
        draft = state.aggregate.candidate
        task = self.db.read(lambda c: task_id(c, self.book))
        job = self._job(state, task, state.packet())
        packet = self.gateway.prepare(job).frozen.fingerprint
        root = state.root
        req = Request(
            self.book,
            "planning",
            root,
            f"派核章{root}_{state.step}",
            self.snapshot,
            dict(basis=state.basis, packet=packet),
            branch=draft.branch,
        )

        def add(c, current):
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "check",
                        current.snapshot_id,
                        f"审校第{state.step}轮",
                        "V02",
                        parent=root,
                        chapter=draft.chapter,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO candidate_review_turns VALUES(?,?,?,?,?,?,?)",
                (self.book, draft.writer, state.step, task, state.mode, state.basis, packet),
            )
            return Change(current, (RecordRef(self.book, "审校轮", task, 1),), successors=(task,))

        self.gateway.committer.apply(
            "candidate_review_schedule",
            req,
            guard=self.service.guard(self._claim(root), req),
            write=add,
        )
        return (state.step,)

    def _prepare(self, step, state=None):
        state = state or self.db.read(self._read)
        check(type(step) is int and state.pending and step == state.step, "inactive_review_step")
        packet = state.packet()
        return self._job(state, state.pending["task_id"], packet), packet, state.pending["packet"]

    def job(self, step):
        return self._prepare(step)[0]

    def packet(self, step):
        return self._prepare(step)[1]

    def execute(self, step):
        check(type(step) is int and step > 0, "unknown_review")
        state = self.db.read(self._read)
        if step <= len(state.refs):
            return state.refs[step - 1]
        job, packet, pin = self._prepare(step, state)

        def valid(value):
            try:
                judgment.assess(packet, value)
                if self.semantic is not None and packet.mode == "compare":
                    from novel.verify.semantic.handoff import concerns

                    concerns(value)
            except ValueError:
                return False
            return True

        def receive(c, current, accepted, ref):
            # T05 has already verified the selected response and fenced the actual call.
            live = self._read(c)
            check(
                live.step == step and live.pending and live.pending["packet"] == pin,
                "review_changed",
            )
            return Change(current, (RecordRef(self.book, "审校回复", job.request.task_id, 1),))

        submit(self.gateway, job, self._claim, expected=pin, check=valid, write=receive)
        return self.db.read(self._read).refs[step - 1]

    def _finish(self, state):
        req = state.request()
        if state.receipt:
            return

        def save(c, current):
            latest = self._read(c)
            check(latest.request() == req, "review_changed")
            obj = latest.aggregate.candidate
            graph.report(c, self.book, state.root, state.basis)
            graph.approve(c, self.book, state.root)
            table = (
                "reading_rechecks"
                if state.reading_check
                else "semantic_rechecks"
                if state.recheck
                else "candidate_reviews"
            )
            c.execute(
                f"""UPDATE {table} SET status=?,digest=?,effective=?
                       WHERE book_id=? AND task_id=?""",
                (state.status, state.basis, state.aggregate.digest, self.book, state.root),
            )
            follow = ()
            if latest.new_comparison:
                n = task_id(c, self.book)
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            n,
                            "check",
                            current.snapshot_id,
                            "复核更正后的重合",
                            "C08",
                            chapter=obj.chapter,
                        ),
                    ),
                    (graph.Edge(n, latest.root),),
                )
                follow = (n,)
            return Change(
                current,
                (RecordRef(self.book, "整章裁定", obj.writer, obj.revision),),
                successors=follow,
            )

        self.gateway.committer.apply(
            "candidate_review",
            req,
            guard=self.service.guard(self._claim(state.root), req),
            write=save,
        )

    def result(self):
        state = self.db.read(self._read)
        self._finish(state)
        return self.db.read(self._read).result()
