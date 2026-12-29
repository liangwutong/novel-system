"""D05. Immutable readings of a verified commission. No promotion or publication here."""

import json
from dataclasses import replace

from novel.book import verify
from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools import Inquiry, Passage
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget, CompileError
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from .ledger import Plan, Public, history, public, results, save
from .materials import blocks, changed_paragraphs, next_scope, read
from .protocol import MODELS, Direction, Permit, automatic, digest, evaluate, expand, restore_quotes

__all__ = [
    "changed_paragraphs",
    "Intention",
    "Permit",
    "Direction",
    "Plan",
    "Public",
    "results",
    "public",
    "automatic",
]


class Intention:
    def __init__(
        self,
        gateway,
        store,
        receivers,
        *,
        allow=None,
        example_paragraphs=(),
        broker=None,
        profiles=None,
        budget=None,
        worker="I04",
    ):
        self.gateway = gateway
        self.store = store
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.receivers = receivers
        self.allow = tuple(allow) if allow is not None else None
        self.examples = set(example_paragraphs)
        self.broker = broker
        self.profiles = profiles or {}
        self.budget = budget or Budget()
        self.worker = worker

    def _claim(self, task):
        return self.service.claim(
            task,
            self.worker,
            LogicalKey(f"{self.book}.task", "intake", "root", "I04", "main", task),
        )

    def _task(self):
        return self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )

    def _inputs(self):
        inputs = self.db.read(lambda c: read(c, self.book, self.store, self.allow))
        check(self.examples <= inputs.rows.keys(), "wrong_example")
        return inputs

    def _job(self, task, head, scope, inputs, turns):
        mode = scope["mode"]
        host = "I03" if mode in ("independent", "compare") else "I04"
        key = RoundKey(host, mode)
        profile = self.profiles.get((host, mode), self.profiles.get(host))
        schema = ReplySchema(key, MODELS[mode], route=self.gateway.route_for(key, profile))
        req = Request(
            self.book,
            "intake",
            task,
            f"intent_{task}",
            head,
            {
                "mode": mode,
                **({"prior_packet": scope["prior_packet"]} if scope.get("compact") else {}),
                **({"indexed": True} if scope.get("indexed") else {}),
                "basis": inputs.basis,
                "grants": digest(list(inputs.permitted.values())),
                "previous": turns[-1].receipt if turns and mode != "independent" else None,
            },
            parent=scope.get("review_parent", 1),
        )
        return Job(
            req,
            schema,
            tuple(blocks(self.book, scope, inputs, turns, self.examples)),
            self.receivers[host],
            "summary",
            "委托",
            0,
            0,
            step=len(turns) + 1,
            profile=profile,
            budget=self.budget,
        )

    def _recheck(self, last):
        # The new assertion cannot become an approved claim through an I04 interpretation.
        roles = dict(self.receivers, B03=replace(self.receivers["I03"], role="B03"))
        profiles = dict(self.profiles)
        profiles["B03"] = self.profiles.get(("B03", "I03"))
        verifier = verify.Verification(
            self.gateway,
            self.store,
            roles,
            broker=self.broker,
            profiles=profiles,
            budget=self.budget,
        )
        pending = verifier.reopen(tuple(last.decision["paragraphs"]), last.receipt)
        while pending:
            for step in pending:
                verifier.execute(step)
            pending = verifier.schedule()

    def _gather(self, head, scope, inputs, last):
        check(self.broker is not None, "commission_reader_required")
        focus = last.decision["paragraphs"]
        req = Request(
            self.book,
            "intake",
            self._task(),
            "intent_read_" + last.receipt[:24],
            head,
            {"source": last.receipt, "paragraphs": focus},
            parent=1,
        )
        materials = [Passage(inputs.rows[p].citation, inputs.rows[p].read_window()) for p in focus]
        goal = Block(
            "任务",
            "核清现有语句的语境。只在确有缺口时申请关联段。",
            RecordRef(self.book, "委托", 1, 1),
        )
        q = Inquiry(
            req,
            "I04",
            self.receivers["B03"],
            "summary",
            "委托",
            0,
            0,
            goal,
            tuple(materials),
            ("回读原段",),
            True,
        )
        lease, citations = self.broker.gather(
            q, self.gateway, self._claim, profile=self.profiles.get("B03")
        )
        found = {(v.source.local_id, p.paragraph) for v in citations for p in v.spans}
        extra = [p for p, r in inputs.rows.items() if (r.file, r.unit.number) in found]
        scope["paragraphs"] = sorted(set(scope["paragraphs"] + extra))
        return lease

    def prepare_recovery(self):
        from .recovery import prepare

        return prepare(self)

    def recover_main(self):
        from .recovery import recover

        return recover(self)

    def pending(self):
        return self.db.read(
            lambda c: tuple(
                r[0]
                for r in c.execute(
                    """SELECT step FROM intent_steps LEFT JOIN intent_outputs USING(book_id,step)
             WHERE book_id=? AND result_ref IS NULL ORDER BY step""",
                    (self.book,),
                )
            )
        )

    def schedule(self):
        waiting = self.pending()
        if waiting:
            return waiting
        turns = self.db.read(lambda c: history(c, self.book))
        if turns and turns[-1].scope.get("review_parent"):
            from novel.book.reindex import collect

            collect(self, turns[-1])
        if turns and turns[-1].decision["action"] == "reopen":
            self._recheck(turns[-1])
        head = self.gateway.committer.current()
        inputs = self._inputs()
        if turns and turns[-1].decision["action"] != "reopen":
            check(turns[-1].scope["basis"] == inputs.basis, "intent_basis_changed")
        scope = next_scope(inputs, turns)
        if not scope:
            return ()
        # Persist the instruction choice with the step so old packets rebuild unchanged.
        if scope["mode"] in ("main", "batch", "merge") and not archived():
            scope["brief"] = True
        lease = None
        if turns and turns[-1].decision["action"] == "read":
            lease = self._gather(head, scope, inputs, turns[-1])
        task = self._task()
        step = len(turns) + 1
        try:
            packet = self.gateway.prepare(
                self._job(task, head, scope, inputs, turns)
            ).frozen.fingerprint
        except CompileError as e:
            if turns or str(e) != "split_required":
                raise
            scope = dict(scope, mode="batch", paragraphs=list(inputs.ranges[0]))
            packet = self.gateway.prepare(
                self._job(task, head, scope, inputs, turns)
            ).frozen.fingerprint
        scope["basis"] = inputs.basis

        def enroll(c, current):
            graph.add(
                c,
                self.book,
                "intake",
                (
                    graph.Task(
                        task,
                        "intent",
                        current.snapshot_id,
                        f"意图核验{step}",
                        scope["mode"],
                        parent=1,
                        depends=("commission", "instruction"),
                    ),
                ),
            )
            c.execute(
                "INSERT INTO intent_steps VALUES(?,?,?,?,?,?)",
                (self.book, step, task, scope["mode"], canonical(scope), packet),
            )
            return Change(current, (RecordRef(self.book, "意图轮", step, 1),), successors=(task,))

        req = Request(self.book, "intake", 1, f"意图分派{step}", head, {"packet": packet})
        self.gateway.committer.apply(
            "intent_schedule",
            req,
            guard=self.service.guard(lease or self._claim(1), req),
            write=enroll,
        )
        return (step,)

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_intent")
        record = self.db.read(
            lambda c: c.execute(
                """SELECT s.task_id,s.scope,s.packet,o.result_ref
             FROM intent_steps s LEFT JOIN intent_outputs o USING(book_id,step,task_id)
             WHERE s.book_id=? AND s.step=?""",
                (self.book, step),
            ).fetchone()
        )
        check(record is not None, "unknown_intent")
        return record

    def _prepare(self, record):
        scope = json.loads(record["scope"])
        inputs = self._inputs()
        check(inputs.basis == scope["basis"], "intent_basis_changed")
        turns = self.db.read(lambda c: history(c, self.book))
        job = self._job(record["task_id"], self.gateway.committer.current(), scope, inputs, turns)
        return job, scope, inputs, turns

    def job(self, step):
        record = self._lookup(step)
        check(not record["result_ref"], "intent_finished")
        return self._prepare(record)[0]

    def execute(self, step):
        record = self._lookup(step)
        if record["result_ref"]:
            return record["result_ref"]
        job, scope, inputs, turns = self._prepare(record)

        if scope["mode"] == "compare" and not scope.get("indexed"):
            last = self.service.latest(job.request.task_id)
            if (
                last
                and last.attempt == 2
                and last.state == "complete"
                and journal.load(self.db, last).status == "schema_error"
            ):
                from novel.book.reindex import reindex

                reindex(self, step, job, record["packet"], scope, inputs, turns)
                return self.execute(step)

        def projection(value):
            if scope.get("compact"):
                return restore_quotes(value, inputs)
            if scope.get("indexed"):
                return expand(value, scope, turns[scope["source"] - 1].value)
            # A short-form-only retry may omit all three private arrays. The previous
            # accepted reading remains authoritative and is revalidated in full.
            if scope.get("rewrite") and isinstance(value, Direction) and not any(value.entries()):
                return turns[-1].value.model_copy(update={"可见短版": value.可见短版})
            return value

        def decision(value):
            return evaluate(projection(value), scope, inputs, turns)

        def write(c, current, accepted, ref):
            return save(
                c,
                current,
                job.request,
                step,
                ref,
                projection(accepted.value),
                decision(accepted.value),
                inputs,
                turns,
            )

        # Explicitly resuming a stopped main reading may use the existing, metered
        # length recovery. The gateway verifies the original packet before spending.
        first = (
            self.service.attempt(job.request.task_id, 1)
            if job.schema.key == RoundKey("I04")
            else None
        )
        saved = (
            journal.load(self.db, first)
            if first and first.state in ("fragment", "complete")
            else None
        )
        submit(
            self.gateway,
            job,
            self._claim,
            expected=record["packet"],
            reread_length=bool(saved and saved.status == "truncated"),
            check=lambda v: decision(v) is not None,
            write=write,
        )
        return self._lookup(step)["result_ref"]
