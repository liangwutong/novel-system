"""Read selected gateway replies, re-open their precise evidence and route a single question."""

import json
from dataclasses import asdict, dataclass

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch.journal import selected
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from . import lookup, protocol
from .model import Concern


@dataclass(frozen=True, repr=False)
class Finding:
    key: str
    task: int
    destination: str
    answer: protocol.Answer
    quotes: tuple
    basis: str
    concern: Concern


def params(case):
    return dict(
        concern=asdict(case.concern),
        parent=case.parent,
        cutoff=case.cutoff,
        moment=case.moment,
        viewpoint=case.viewpoint,
    )


def restore(c, store, snapshot, query):
    from .evidence import prepare

    data = json.loads(query)
    data["concern"] = Concern(**data["concern"])
    data["cutoff"] = tuple(data["cutoff"])
    result = prepare(c, store, snapshot, **data)
    check(result and canonical(params(result)) == query, "changed_semantic_source")
    return result


def digest(packet, ref, value):
    return fingerprint([packet, ref, value.model_dump()])


def advance(case, step, first, extra, value):
    if step == 2:
        more = lookup.resolve(case, first, value)
        return first, more, not more
    protocol.validate(case, value, extra=extra)
    done = step == 3 or not (case.reserve and value.建议 == "待查")
    return value, extra, done


def turn_key(step):
    return (RoundKey("V06"), RoundKey("B03", "V06"), RoundKey("V06", "review"))[step - 1]


class History:
    def __init__(self, c, case):
        self.first = None
        self.extra = ()
        self.step = 1
        self.pending = None
        self.result = None
        self.basis = case.key
        self.target = "V02" if case.writer else "V03"
        query = canonical(params(case))
        rows = c.execute(
            """SELECT r.*,t.state,t.snapshot_id,t.acceptance,t.result_ref
             FROM semantic_turns r JOIN tasks t USING(book_id,task_id)
             WHERE r.book_id=? AND r.scope=? ORDER BY step""",
            (case.snapshot.book_id, case.key),
        )
        for row in rows:
            check(
                not self.pending
                and not self.result
                and row["step"] == self.step
                and row["query"] == query
                and (row["writer"] or 0) == case.writer
                and row["snapshot_id"] == case.snapshot.snapshot_id
                and row["state"] != "stale"
                and row["acceptance"] == ("B03" if self.step == 2 else "V06"),
                "wrong_semantic_turn",
            )
            if row["state"] != "done":
                check(not row["selected"] and not row["destination"], "unselected_semantic_reply")
                self.pending = row
                continue
            check(row["selected"], "missing_semantic_reply")
            key = turn_key(self.step)
            raw = selected(c, case.snapshot.book_id, row["task_id"], row["result_ref"], key)
            value = decode(case, self.step, self.first, raw)
            check(
                digest(row["packet"], row["result_ref"], value) == row["selected"],
                "changed_semantic_reply",
            )
            self.first, self.extra, done = advance(case, self.step, self.first, self.extra, value)
            self.basis = fingerprint([self.basis, row["selected"]])
            check(
                row["destination"] == (self.target if done else None), "wrong_semantic_destination"
            )
            if done:
                self.result = Finding(
                    case.key,
                    row["task_id"],
                    self.target,
                    self.first,
                    protocol.validate(case, self.first, extra=self.extra),
                    self.basis,
                    case.concern,
                )
            self.step += 1


def decode(case, step, first, text):
    if step != 2:
        return protocol.Answer.model_validate_json(text)
    from pydantic import TypeAdapter

    models = lookup.build(case, first)[2]
    schema = models[0]
    for model in models[1:]:
        schema = schema | model
    return TypeAdapter(schema).validate_json(text, strict=True)


def results(c, store, snapshot, *, writer=None, supplement=False):
    rows = c.execute(
        """SELECT r.scope, r.query FROM semantic_turns r JOIN tasks t USING(book_id,task_id)
         WHERE r.book_id=? AND r.writer IS ? AND step=1 AND t.snapshot_id=? ORDER BY task_id""",
        (snapshot.book_id, writer, snapshot.snapshot_id),
    )
    found = []
    for key, query in rows:
        if (json.loads(query)["concern"]["cause"] == "补查") != supplement:
            continue
        case = restore(c, store, snapshot, query)
        check(case.key == key and (case.writer or None) == writer, "wrong_semantic_source")
        result = History(c, case).result
        if writer:
            check(result, "pending_semantic_review")
        if result:
            found.append(result)
    return tuple(found)


def pending(c, store, snapshot):
    """Only decisions on the current locked revision may enter V03."""
    check(graph.head(c, snapshot.book_id) == snapshot, "stale_semantic_case")
    return results(c, store, snapshot)
