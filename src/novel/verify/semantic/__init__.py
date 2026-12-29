"""N03. One consequential semantic question, one optional lookup and evidence-only handoff."""

from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import decision_profile
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger, lookup, protocol
from .evidence import prepare
from .ledger import Finding, pending
from .model import Case, Concern

__all__ = ["Case", "Concern", "Finding", "Investigation", "pending", "prepare"]


class Investigation:
    def __init__(self, gateway, store, receiver, case, *, profiles=None):
        self.gateway, self.store, self.case = gateway, store, case
        self.service = gateway.service
        self.db, self.book = self.service.db, self.service.book
        self.receiver, self.profiles = receiver, profiles or {}
        check(
            case.snapshot.book_id == self.book and receiver.role == "V06", "wrong_semantic_reader"
        )

    def _read(self, c):
        case = self.case
        check(
            graph.head(c, self.book) == case.snapshot
            and ledger.restore(c, self.store, case.snapshot, canonical(ledger.params(case)))
            == case,
            "stale_semantic_case",
        )
        return ledger.History(c, case)

    def _job(self, state, n):
        case = self.case
        key = ledger.turn_key(state.step)
        profile = self.profiles.get(key)
        if state.step == 2:
            blocks, tools, schema = lookup.build(case, state.first)
            profile = decision_profile(profile, tools)
        else:
            blocks = protocol.blocks(case, first=state.first, extra=state.extra)
            tools, schema = (), protocol.Answer
        req = Request(
            self.book,
            "planning",
            n,
            f"语义{n}",
            case.snapshot,
            dict(basis=state.basis, step=state.step),
            branch=case.branch,
        )
        route = self.gateway.route_for(key, profile)
        return Job(
            req,
            ReplySchema(key, schema, route=route),
            blocks,
            replace(self.receiver, role=key.card),
            "review",
            case.viewpoint,
            case.snapshot.last_chapter,
            case.moment,
            chapter=case.cutoff[0],
            step=state.step,
            tools=tools,
            profile=profile,
        )

    def schedule(self):
        state = self.db.read(self._read)
        if state.result:
            return state.target
        if not state.pending:
            case = self.case
            task = self.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
                ).fetchone()[0]
            )
            job = self._job(state, task)
            stamp = self.gateway.prepare(job).frozen.fingerprint

            def save(c):
                live = self._read(c)
                if live.pending or live.result:
                    return
                check(live.basis == state.basis, "changed_semantic_step")
                if case.writer:
                    row = c.execute(
                        "SELECT status FROM candidate_reviews WHERE book_id=? AND writer=?",
                        (self.book, case.writer),
                    ).fetchone()
                    if case.concern.cause == "补查":
                        check(
                            row
                            and row[0] == "evidence"
                            and not c.execute(
                                "SELECT 1 FROM semantic_rechecks WHERE book_id=? AND writer=?",
                                (self.book, case.writer),
                            ).fetchone(),
                            "no_review_gap",
                        )
                    else:
                        check(not row, "semantic_review_frozen")
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            task,
                            "check",
                            case.snapshot.snapshot_id,
                            "单题核查",
                            job.schema.key.card,
                            chapter=case.cutoff[0],
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO semantic_turns VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                    (
                        self.book,
                        case.key,
                        state.step,
                        task,
                        case.writer or None,
                        canonical(ledger.params(case)),
                        stamp,
                    ),
                )

            self.db.write(save)
            state = self.db.read(self._read)
        if state.result:
            return state.target
        return ("V06", "B03", "review")[state.step - 1]

    def job(self):
        state = self.db.read(self._read)
        check(state.pending, "no_semantic_turn")
        return self._job(state, state.pending["task_id"])

    def execute(self):
        state = self.db.read(self._read)
        if state.result:
            return state.result
        check(state.pending, "no_semantic_turn")
        task = state.pending["task_id"]
        job = self._job(state, task)

        def claim(n):
            return self.service.claim(
                n,
                "单题核查",
                LogicalKey(f"{self.book}.task", "planning", "root", job.schema.key.card, "main", n),
            )

        def valid(value):
            try:
                ledger.advance(self.case, state.step, state.first, state.extra, value)
            except ValueError:
                return False
            return True

        def save(c, current, accepted, ref):
            live = self._read(c)
            check(
                live.basis == state.basis and live.pending and live.pending["task_id"] == task,
                "changed_semantic_step",
            )
            _, _, done = ledger.advance(
                self.case, state.step, state.first, state.extra, accepted.value
            )
            digest = ledger.digest(live.pending["packet"], ref, accepted.value)
            c.execute(
                "UPDATE semantic_turns SET selected=?,destination=? WHERE book_id=? AND task_id=?",
                (digest, state.target if done else None, self.book, task),
            )
            return Change(current, (RecordRef(self.book, "单题复核", task, 1),))

        submit(self.gateway, job, claim, expected=state.pending["packet"], check=valid, write=save)
        return self.db.read(self._read).result

    def result(self):
        result = self.db.read(self._read).result
        check(result, "pending_semantic_review")
        return result
