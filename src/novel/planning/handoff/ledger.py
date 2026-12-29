"""Recover selected dispatches by source, including unchanged batches of a revised volume."""

import json
from dataclasses import dataclass
from functools import reduce
from operator import or_

from pydantic import TypeAdapter

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.gateway.tools.protocol import Return
from novel.planning.replan import lookup
from novel.prompts import RoundKey

from . import materials, protocol


@dataclass(frozen=True, repr=False)
class Turn:
    step: int
    unit: object
    scope: str
    task: int = 0
    packet: str = ""
    result: object = None
    selected: str = ""

    @property
    def key(self):
        return RoundKey("F02", self.unit.mode) if self.step else RoundKey("B03", "F02")

    def validate(self, value):
        if self.step:
            return protocol.validate(self.unit, value)
        extra = lookup.resolve(self.unit, value)
        return value if isinstance(value, Return) else extra

    def stamp(self, ref, value):
        return fingerprint([self.scope, self.packet, ref, value.model_dump()])


def recover(c, doc, step, unit, *, seals=()):
    scope = (
        fingerprint([doc.snapshot.book_id, step, [x.text for x in materials.blocks(unit)], seals])
        if step
        else unit.key
    )
    row = c.execute(
        """SELECT d.*,t.state,t.result_ref,r.receipt_id FROM handoff_turns d
        JOIN tasks t USING(book_id,task_id) LEFT JOIN receipts r
        ON r.book_id=d.book_id AND r.operation='dispatch' AND r.task_id=d.task_id
        WHERE d.book_id=? AND d.step=? AND (d.root=? OR (? AND d.scope=? AND d.selected IS NOT NULL))
        ORDER BY (d.root=?) DESC,d.root DESC LIMIT 1""",
        (
            doc.snapshot.book_id,
            step,
            doc.root,
            bool(step and unit.mode == "batch"),
            scope,
            doc.root,
        ),
    ).fetchone()
    if not row:
        return Turn(step, unit, scope)
    check(scope == row["scope"], "changed_handoff_group")
    turn = Turn(step, unit, scope, row["task_id"], row["packet"])
    if not row["selected"]:
        check(row["state"] not in ("done", "stale") and not row["receipt_id"], "unbound_handoff")
        return turn
    check(row["receipt_id"] and row["state"] in ("done", "stale"), "missing_group_receipt")
    raw = journal.selected(c, doc.snapshot.book_id, turn.task, row["result_ref"], turn.key)
    model = protocol.Answer if step else reduce(or_, lookup.build(unit)[2])
    value = TypeAdapter(model).validate_json(raw, strict=True)
    selected = turn.stamp(row["result_ref"], value)
    check(row["selected"] == selected, "changed_handoff_reply")
    return Turn(step, unit, scope, turn.task, turn.packet, turn.validate(value), selected)


@dataclass(frozen=True, repr=False)
class State:
    doc: materials.Document
    ends: tuple
    look: tuple
    turns: tuple = ()

    @property
    def pending(self):
        return tuple(t for t in self.turns if not t.selected)

    @property
    def final(self):
        if not self.turns or self.pending:
            return None
        return next(
            (t.result for t in self.turns if t.step and not t.result.ready), self.turns[-1].result
        )

    @property
    def basis(self):
        return self.doc.basis(self.ends, self.look)

    def turn(self, step):
        result = next((t for t in self.turns if t.step == step), None)
        check(result, "unknown_handoff_step")
        return result


def state(c, store, snapshot):
    doc = materials.read(c, store, snapshot)
    row = c.execute(
        "SELECT * FROM handoff_ranges WHERE book_id=? AND root=?", (snapshot.book_id, doc.root)
    ).fetchone()
    if not row:
        return State(doc, (), ())
    catalog = json.loads(row["ends"])
    ends, look = tuple(catalog["ends"]), tuple(catalog["look"])
    check(
        row["volume"] == doc.volume
        and ends
        and ends[-1] == doc.last
        and all(a < b for a, b in zip((doc.first - 1, *ends), ends, strict=False))
        and row["basis"] == doc.basis(ends, look),
        "changed_handoff_ranges",
    )
    turns = []
    first = doc.first
    for i, end in enumerate(ends, 1):
        unit = materials.part(doc, first, end)
        turns.append(recover(c, doc, i, unit))
        first = end + 1
    if len(ends) > 1 and all(t.selected and t.result.ready for t in turns):
        groups = tuple(t.result for t in turns)
        if look:
            turns.append(recover(c, doc, 0, materials.query(doc, look)))
            if not turns[-1].selected or isinstance(turns[-1].result, Return):
                return State(doc, ends, look, tuple(turns))
        unit = materials.part(doc, doc.first, doc.last, groups, turns[-1].result if look else ())
        turns.append(recover(c, doc, len(ends) + 1, unit, seals=[x.selected for x in turns]))
    return State(doc, ends, look, tuple(turns))


def ready(result):
    """A completed lookup can also return the question unresolved."""
    return isinstance(result, protocol.Checked) and result.ready


def request(state):
    check(
        ready(state.final) and all(not t.step or t.result.ready for t in state.turns),
        "unresolved_handoff",
    )
    b = state.doc.snapshot.book_id
    root = state.doc.root
    return Request(
        b,
        "planning",
        root,
        f"交接{root}",
        state.doc.snapshot,
        dict(basis=state.basis, selected=tuple(x.selected for x in state.turns)),
    )
