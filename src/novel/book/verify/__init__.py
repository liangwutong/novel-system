"""D04. Freeze each bounded turn separately under the existing intake parent."""

import json
from dataclasses import asdict

from novel.book import extract, resolve
from novel.book.resolve.materials import read
from novel.core.material import RecordRef, Request
from novel.core.material.model import check, digest
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.outline import commission_index
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools import Inquiry, Passage
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget
from novel.prompts.compile.model import canonical
from novel.prompts.registry import OPENING_REVIEW
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from . import repair, semantic
from .ledger import MODELS, Verified, results, save, state
from .materials import blocks, opening, select
from .protocol import Comparison, Independent, assess, conflicting, mismatch

__all__ = [
    "Verification",
    "Independent",
    "Comparison",
    "results",
    "Verified",
    "conflicting",
    "mismatch",
]


def _check(scope, s, rows, value):
    if scope.get("semantic"):
        return semantic.assess(scope, s, value)
    mode = scope["mode"]
    paragraphs = scope["paragraphs"]
    if mode == "independent":
        return {} if sorted(p.段号 for p in value.独读) == paragraphs else None
    if mode == "compare":
        return assess(value, scope, s, rows)
    if mode == "I01":
        evidence = extract.verify(value, rows, paragraphs)
        if evidence is None:
            return None
        disputed = repair.disputed(s, scope, value)
        if any(
            not row.条目序号 and row.段号 not in {p for p, _ in disputed} for row in value.段落覆盖
        ):
            return None
        if "gaps" in scope and not repair.accepts(s, scope, value):
            return None
        return {str(i): [asdict(e) for e in records] for i, records in evidence.items()}
    links = resolve.verify(value, {i: s.candidates[i] for i in scope["ids"]})
    return [asdict(v) for v in links] if links is not None else None


class Verification:
    def __init__(
        self, gateway, store, receivers, *, budget=None, profiles=None, broker=None, worker="I03"
    ):
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.store = store
        self.receivers = receivers
        self.profiles = profiles or {}
        self.worker = worker
        self.budget = budget or Budget()
        self.broker = broker

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", "intake", "root", "I03", "main", task)
        return self.service.claim(task, self.worker, key)

    def _job(self, head, s, inputs, scope, task):
        mode = scope["mode"]
        key = RoundKey(mode) if mode in ("I01", "I02") else RoundKey("I03", mode)
        projection = scope.get("semantic")
        if projection and mode == "compare":
            key = OPENING_REVIEW
        profile = self.profiles.get((key.card, key.mode), self.profiles.get(key.card))
        schema = ReplySchema(
            key,
            semantic.schema(scope) if projection else MODELS[mode],
            route=self.gateway.route_for(key, profile),
        )
        req = Request(
            self.book,
            "intake",
            task,
            f"verify_{task}",
            head,
            {
                "step": s.step + 1,
                "mode": mode,
                **({"semantic": True} if projection else {}),
                "sources": [] if mode == "independent" else s.sources,
                **({"trigger": scope["trigger"]} if "trigger" in scope else {}),
                **({"evidence_index": True} if scope.get("evidence_index") else {}),
            },
            parent=scope.get("parent", 1),
        )
        job = Job(
            req,
            schema,
            tuple(semantic.materials(self.book, scope, s, inputs))
            if projection
            else blocks(self.book, scope, s, inputs),
            self.receivers[key.card],
            "summary",
            "委托",
            0,
            0,
            step=s.step + 1,
            profile=profile,
            budget=self.budget,
        )

        return commission_index(job, job) if scope.get("evidence_index") else job

    def _inquire(self, head, rows, scope, step):
        check(self.broker is not None, "commission_reader_required")
        request_id = f"verify_read_{step}"
        task = self._next_task()
        req = Request(
            self.book, "intake", task, request_id, head, {"paragraphs": scope["read"]}, parent=1
        )
        materials = [Passage(rows[p].citation, rows[p].read_window()) for p in scope["read"]]
        goal = Block(
            "任务",
            "只核对委托原话中的指代、限定和例外。如需上下文，申请回读。",
            RecordRef(self.book, "委托", 1, 1),
        )
        q = Inquiry(
            req,
            "I03",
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
        lease, quotes = self.broker.gather(
            q, self.gateway, self._claim, profile=self.profiles.get("B03")
        )
        found = {
            (quote.source.local_id, span.paragraph) for quote in quotes for span in quote.spans
        }
        scope["context"] = [i for i, v in rows.items() if (v.file, v.unit.number) in found]
        return lease

    def _next_task(self):
        return self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )

    def pending(self):
        return self.db.read(
            lambda c: tuple(
                r[0]
                for r in c.execute(
                    """
            SELECT step FROM verify_steps LEFT JOIN verify_outputs USING(book_id,step)
            WHERE book_id=? AND result_ref IS NULL ORDER BY step""",
                    (self.book,),
                )
            )
        )

    def _read(self):
        return self.db.read(lambda c: (state(c, self.book), read(c, self.book, self.store)))

    def semantic_review(self, *, parent=1):
        """Reread original narrative once, then check only publication-bearing fields."""
        while True:
            state, inputs = self._read()
            pending = self.pending()
            if pending:
                (step,) = pending
                scope = json.loads(self._lookup(step)["scope"])
                check(scope.get("semantic") and scope["parent"] == parent, "wrong_recovery")
            else:
                if state.semantic_done:
                    return
                check(
                    not state.paused and len(state.done) == state.paragraphs, "verification_paused"
                )
                head = self.gateway.committer.current()
                check(not head.memory, "outside_opening")
                scope = state.follow
                if not scope:
                    full = [
                        n for n, v in inputs.rows.items() if v.citation and v.citation.quote.strip()
                    ]
                    old = {g.新旧编号[1] for g in state.groups if g.决定 == "明确修订"}
                    ids = sorted(
                        n
                        for n in state.approved - old
                        if state.candidates[n].item.类别 in {"前史", "开场", "设定", "未来硬要求"}
                    )
                    scope = dict(
                        semantic=True,
                        parent=parent,
                        mode="independent",
                        full=full,
                        paragraphs=full,
                        remaining=ids,
                    )
                check(scope.get("semantic") and scope["parent"] == parent, "wrong_recovery")
                (step,) = self._enroll(head, state, inputs, scope)
            self.execute(step)

    def reconcile(self, ids, *, parent=1, from_source=False):
        """One bounded cross-passage dispute after the whole-outline check; no suggested answers."""
        state, inputs = self._read()
        target = sorted(set(ids))
        head = self.gateway.committer.current()
        check(
            not head.memory and state.semantic_done and not state.follow and not state.paused,
            "incomplete_verification",
        )
        check(
            0 < len(target) <= 10
            and set(target) <= state.reviewed
            and state.review_parent == parent,
            "wrong_recovery",
        )
        if from_source:
            check(set(target) <= set(state.challenge), "wrong_recovery")
        prior = state.from_source if from_source else state.challenge
        if prior:
            check(target == prior, "wrong_recovery")
            return
        full = [p for p, row in inputs.rows.items() if row.citation and row.citation.quote.strip()]
        scope = dict(
            semantic=True,
            challenge=True,
            **({"blind": True} if from_source else {}),
            parent=parent,
            mode="compare",
            full=full,
            ids=target,
            remaining=[],
            paragraphs=sorted(
                {p.段号 for i in target for p in state.candidates[i].item.段号与原句}
            ),
        )
        pending = self.pending()
        if pending:
            (step,) = pending
            check(json.loads(self._lookup(step)["scope"]) == scope, "wrong_recovery")
        else:
            (step,) = self._enroll(head, state, inputs, scope)
        self.execute(step)

    def schedule(self):
        waiting = self.pending()
        if waiting:
            return waiting
        head = self.gateway.committer.current()
        s, inputs = self._read()
        scope = select(s, inputs)
        if not scope:
            return ()
        return self._enroll(head, s, inputs, scope)

    def reopen(self, paragraphs: tuple[int, ...], reason: str):
        """An intent claim triggers rereading. The I04 conclusion never enters the initial prompt."""
        digest(reason)
        check(paragraphs and all(type(p) is int and p > 0 for p in paragraphs), "reopen_scope")
        target = sorted(set(paragraphs))
        seen = self.db.read(
            lambda c: c.execute(
                """SELECT scope FROM verify_steps WHERE book_id=? AND json_extract(scope,'$.trigger')=?""",
                (self.book, reason),
            ).fetchone()
        )
        if seen:
            check(json.loads(seen[0])["paragraphs"] == target, "reopen_scope")
            return self.schedule()
        head = self.gateway.committer.current()
        s, inputs = self._read()
        check(
            head.memory == 0
            and not self.pending()
            and not s.follow
            and set(target) <= s.done
            and len(s.done) == s.paragraphs,
            "reopen_scope",
        )
        scope = dict(
            mode="independent", paragraphs=target, review=target, retry=False, trigger=reason
        )
        return self._enroll(head, s, inputs, scope)

    def _enroll(self, head, s, inputs, scope):
        step = s.step + 1
        if scope.get("semantic"):
            return self._register(head, s, inputs, scope, step, None)
        if scope["mode"] in ("I01", "I02") and not archived():
            scope = repair.focus(s, scope)
        if scope["mode"] == "I02":
            scope["revision"] = 1 if archived() else resolve.LAYOUT
            if not archived():
                scope["event_labels"] = True
        if scope["mode"] == "compare" and not archived():
            scope["evidence_index"] = True
            if s.corrections:
                scope["recheck"] = True
        if scope["mode"] in ("independent", "compare", "I01") and not archived():
            scope["opening"] = opening(inputs.rows)
            scope["explicit_only"] = True
            # Freeze the D02 reading choice for this new turn only. Pending turns
            # always rebuild from their saved scope, even on a larger service window.
            if self.db.read(
                lambda c: c.execute(
                    "SELECT min(json_extract(manifest, '$.reading') IS 'outline') "
                    "FROM extract_batches WHERE book_id=?",
                    (self.book,),
                ).fetchone()[0]
            ):
                scope["whole"] = True
        if scope.get("expand_context"):
            # Reopen bounded, cited text from the same file. It cannot extend
            # the set of claims or paragraphs on which a decision is required.
            scope = dict(
                scope,
                context=sorted(
                    set(scope.get("context", ()))
                    | {
                        q
                        for p in scope["paragraphs"]
                        for q in range(p - 3, p + 4)
                        if q in inputs.rows
                        and q not in scope["paragraphs"]
                        and inputs.rows[q].file == inputs.rows[p].file
                        and inputs.rows[q].citation
                        and len(inputs.rows[q].citation.quote) <= 1200
                    }
                ),
            )
        lease = self._inquire(head, inputs.rows, scope, step) if scope.get("read") else None
        if scope.get("whole"):
            from novel.prompts.compile import CompileError

            try:
                return self._register(head, s, inputs, scope, step, lease)
            except CompileError as error:
                # I03 adds candidates and verdicts to the I01 reading. Keep the
                # original local context when that full packet cannot be frozen.
                if str(error) != "split_required":
                    raise
                del scope["whole"]
        return self._register(head, s, inputs, scope, step, lease)

    def _register(self, head, s, inputs, scope, step, lease):
        parent = scope.get("parent", 1)
        task = self._next_task()
        job = self._job(head, s, inputs, scope, task)
        packet = self.gateway.prepare(job).frozen.fingerprint
        mode = scope["mode"]

        def enroll(c, current):
            graph.add(
                c,
                self.book,
                "intake",
                (
                    graph.Task(
                        task,
                        "verify",
                        current.snapshot_id,
                        f"委托核验{step}",
                        mode,
                        parent=parent,
                        depends=("commission", "instruction"),
                    ),
                ),
            )
            c.execute(
                "INSERT INTO verify_steps VALUES (?,?,?,?,?,?)",
                (self.book, step, task, mode, canonical(scope), packet),
            )
            return Change(current, (RecordRef(self.book, "核验轮", step, 1),), successors=(task,))

        req = Request(self.book, "intake", parent, f"核验分派{step}", head, {"packet": packet})
        self.gateway.committer.apply(
            "verify_schedule",
            req,
            guard=self.service.guard(lease or self._claim(parent), req),
            write=enroll,
        )
        return (step,)

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_verification")
        record = self.db.read(
            lambda c: c.execute(
                """SELECT s.task_id,s.scope,s.packet,o.result_ref
            FROM verify_steps s LEFT JOIN verify_outputs o USING(book_id,step,task_id)
            WHERE s.book_id=? AND s.step=?""",
                (self.book, step),
            ).fetchone()
        )
        check(record is not None, "unknown_verification")
        return record

    def job(self, step):
        record = self._lookup(step)
        check(not record["result_ref"], "verification_finished")
        s, inputs = self._read()
        return self._job(
            self.gateway.committer.current(),
            s,
            inputs,
            json.loads(record["scope"]),
            record["task_id"],
        )

    def execute(self, step, *, expired=None):
        record = self._lookup(step)
        if record["result_ref"]:
            return record["result_ref"]
        s, inputs = self._read()
        scope = json.loads(record["scope"])
        job = self._job(self.gateway.committer.current(), s, inputs, scope, record["task_id"])

        def decision(value):
            return _check(scope, s, inputs.rows, value)

        def write(c, current, accepted, ref):
            return save(
                c, current, job.request, step, ref, accepted.value, decision(accepted.value)
            )

        if expired is not None:
            check(scope["mode"] == "compare" and self.pending() == (step,), "recovery_scope")
            with self.service.heartbeat(self._claim(job.request.task_id)) as lease:
                self.gateway.reread(
                    job,
                    lease,
                    expected=record["packet"],
                    expired=expired,
                    check=lambda v: decision(v) is not None,
                    write=write,
                )
        elif scope["mode"] == "I02":
            # Corrected IDs and mentions belong to this verification step, not a D03 batch.
            first = self.service.attempt(record["task_id"], 1)
            saved = (
                journal.load(self.db, first)
                if first and first.state in ("fragment", "complete")
                else None
            )
            resolve.submit_resolution(
                self.gateway,
                job,
                self._claim,
                {n: s.candidates[n] for n in scope["ids"]},
                expected=record["packet"],
                write=write,
                reread_resolution=bool(saved and saved.status == "schema_error"),
                reread_length=bool(saved and saved.status == "truncated"),
            )
        else:
            submit(
                self.gateway,
                job,
                self._claim,
                expected=record["packet"],
                check=lambda v: decision(v) is not None,
                write=write,
            )
        return self._lookup(step)["result_ref"]
