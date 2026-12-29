"""N10. Optional bounded lookup, then one private, provisional F01 decision."""

from dataclasses import dataclass, replace
from functools import reduce
from operator import or_

from pydantic import TypeAdapter

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import Return, decision_profile
from novel.prompts import RoundKey
from novel.storage.commit import Change
from novel.workflow import graph

from . import lookup, protocol
from .materials import prepare

__all__ = ["Replan", "Draft", "restore"]

_KEYS = {1: RoundKey("B03", "F01"), 2: RoundKey("F01")}


@dataclass(frozen=True, repr=False)
class Draft:
    task: int
    receipt: str
    basis: str
    answer: protocol.Answer
    quotes: tuple
    extra: tuple
    referrals: tuple

    @property
    def changes(self):
        return {
            (r.原版, r.待写项): getattr(r.处置, "新行动", None)
            for r in self.answer.逐项核对
            if r.处置.类型 in ("替换", "撤销")
        }

    @property
    def ready(self):
        """A favorable suggestion never waives the dispatcher's own prerequisite check."""
        return (
            self.answer.下一章能否依原案开始 == "是"
            and not self.changes
            and not self.pending
            and all(r.判定 == "仍可用" for r in self.answer.逐项核对)
        )

    @property
    def pending(self):
        return tuple(r for r in self.answer.逐项核对 if r.处置.类型 not in ("替换", "撤销", "保留"))


@dataclass
class _State:
    step: int
    basis: str
    extra: tuple = ()
    pending: object = None
    result: Draft | Return | None = None


def _stamp(packet, ref, value):
    return fingerprint([packet, ref, value.model_dump()])


def _verify(case, state, value):
    if state.step == 1:
        return lookup.resolve(case, value)
    return protocol.validate(case, value, state.extra)


def restore(c, case):
    """Only reopen previously selected replies. Never infer a dispatch from task state."""
    b = case.snapshot.book_id
    state = _State(1 if case.reserve else 2, case.key)
    for row in c.execute(
        """SELECT d.*,t.state,t.snapshot_id,t.acceptance,t.result_ref,r.receipt_id
        FROM replan_turns d JOIN tasks t USING(book_id,task_id)
        LEFT JOIN receipts r ON r.book_id=t.book_id AND r.task_id=t.task_id AND r.operation='dispatch'
        WHERE d.book_id=? AND d.scope=? ORDER BY step""",
        (b, case.key),
    ):
        key = _KEYS[state.step]
        check(
            not state.pending
            and not state.result
            and row["step"] == state.step
            and row["root"] == case.root
            and row["state"] != "stale"
            and row["snapshot_id"] == case.snapshot.snapshot_id
            and row["acceptance"] == key.card,
            "changed_replan_turn",
        )
        if row["state"] != "done":
            check(not row["selected"] and not row["receipt_id"], "changed_replan_turn")
            state.pending = row
            continue
        ref = row["result_ref"]
        raw = journal.selected(c, b, row["task_id"], ref, key)
        model = reduce(or_, lookup.build(case)[2]) if state.step == 1 else protocol.Answer
        value = TypeAdapter(model).validate_json(raw, strict=True)
        check(
            row["receipt_id"] and row["selected"] == _stamp(row["packet"], ref, value),
            "changed_replan_turn",
        )
        proof = _verify(case, state, value)
        state.basis = fingerprint([state.basis, row["selected"]])
        if isinstance(value, Return):
            state.result = value
        elif state.step == 1:
            state.extra = proof
            state.step = 2
        else:
            state.result = Draft(
                row["task_id"],
                str(row["receipt_id"]),
                state.basis,
                value,
                proof,
                state.extra,
                protocol.referrals(case, value, state.extra)
                if any(row.处置.类型 == "更正" for row in value.逐项核对)
                else (),
            )
    return state


class Replan:
    def __init__(self, gateway, store, receiver, case, *, profiles=None):
        self.gateway, self.store, self.receiver, self.case = gateway, store, receiver, case
        self.service = gateway.service
        self.db, self.book = self.service.db, self.service.book
        self.profiles = profiles or {}
        check(case.snapshot.book_id == self.book and receiver.role == "F01", "wrong_replan_scope")

    def _read(self, c):
        case = self.case
        check(graph.head(c, self.book) == case.snapshot, "stale_replan_case")
        root = graph.current(c, self.book, case.root)
        check(
            root["state"] in ("ready", "blocked")
            and root["acceptance"] == "impact"
            and graph.valid(c, root),
            "inactive_replan",
        )
        state = restore(c, case)
        # A registered input is already bound to the complete case digest. Reopen the
        # locked chain only on admission, not for every poll of that same receipt.
        if not state.pending and not state.result:
            check(prepare(c, self.store, case.snapshot, case.lock) == case, "changed_replan_case")
        return state

    def _job(self, state, task):
        case = self.case
        key = _KEYS[state.step]
        profile = self.profiles.get(key)
        if state.step == 1:
            blocks, tools, model = lookup.build(case)
            profile = decision_profile(profile, tools)
        else:
            blocks = protocol.blocks(case, state.extra)
            tools, model = (), protocol.Answer
        req = Request(
            self.book,
            "planning",
            task,
            f"换案{task}",
            case.snapshot,
            dict(root=case.root, basis=state.basis, step=state.step),
        )
        route = self.gateway.route_for(key, profile)
        return Job(
            req,
            ReplySchema(key, model, route=route),
            blocks,
            replace(self.receiver, role=key.card),
            "planning",
            "局部重规划",
            case.snapshot.last_chapter,
            case.moment,
            chapter=case.snapshot.last_chapter + 1,
            step=state.step,
            tools=tools,
            profile=profile,
        )

    def schedule(self):
        state = self.db.read(self._read)
        b = self.book
        if not state.pending and not state.result:
            n = self.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)
                ).fetchone()[0]
            )
            job = self._job(state, n)
            stamp = self.gateway.prepare(job).frozen.fingerprint
            case = self.case

            def save(c):
                current = self._read(c)
                if current.pending or current.result:
                    return
                check(current.basis == state.basis, "changed_replan_turn")
                graph.add(
                    c,
                    b,
                    "planning",
                    (
                        graph.Task(
                            n,
                            "plan",
                            case.snapshot.snapshot_id,
                            "局部重规划",
                            job.schema.key.card,
                            chapter=job.chapter,
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO replan_turns VALUES(?,?,?,?,?,?,NULL)",
                    (b, case.key, state.step, case.root, n, stamp),
                )

            self.db.write(save)
            state = self.db.read(self._read)
        if state.result:
            return "returned" if isinstance(state.result, Return) else "done"
        return _KEYS[state.step].card

    def job(self):
        state = self.db.read(self._read)
        check(state.pending, "no_replan_turn")
        return self._job(state, state.pending["task_id"])

    def execute(self):
        state = self.db.read(self._read)
        if state.result:
            return state.result
        check(state.pending, "no_replan_turn")
        n = state.pending["task_id"]
        job = self._job(state, n)

        def claim(task):
            return self.service.claim(
                task,
                "局部重规划",
                LogicalKey(
                    f"{self.book}.task", "planning", "root", job.schema.key.card, "main", task
                ),
            )

        def valid(value):
            try:
                _verify(self.case, state, value)
            except ValueError:
                return False
            return True

        def save(c, head, accepted, ref):
            live = self._read(c)
            check(
                live.basis == state.basis and live.pending and live.pending["task_id"] == n,
                "changed_replan_turn",
            )
            selected = _stamp(live.pending["packet"], ref, accepted.value)
            c.execute(
                "UPDATE replan_turns SET selected=? WHERE book_id=? AND task_id=?",
                (selected, self.book, n),
            )
            return Change(head, (RecordRef(self.book, "局部重规划", n, state.step),))

        submit(self.gateway, job, claim, expected=state.pending["packet"], check=valid, write=save)
        return self.db.read(self._read).result

    def result(self):
        result = self.db.read(self._read).result
        check(result, "pending_replan")
        return result
