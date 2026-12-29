"""Keep private interpretations separate from the small, recipient-specific sentence table."""

import json
from dataclasses import dataclass

from novel.book import verify
from novel.book.extract.protocol import Evidence
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change

from .protocol import MODELS, Note, digest, permissions


@dataclass(frozen=True)
class Turn:
    scope: dict
    value: object
    decision: dict
    receipt: str


@dataclass(frozen=True)
class Interpretation:
    category: str
    note: Note
    evidence: tuple[Evidence, ...]
    revision: int = 1
    recipient: str = "P01"


@dataclass(frozen=True)
class Plan:
    items: tuple[Interpretation, ...]
    receipts: tuple[str, ...]


@dataclass(frozen=True)
class Public:
    paragraph: int
    text: str
    strength: str
    revision: int = 1
    recipient: str = "P08"
    until: str = "原段修订或公开许可撤销"


def history(c, book):
    records = []
    for row in c.execute(
        """SELECT s.step,s.scope,s.mode,o.response,o.decision,o.result_ref,
            t.state,t.result_ref AS selected,r.status FROM intent_steps s
            JOIN intent_outputs o USING(book_id,step,task_id)
            JOIN tasks t USING(book_id,task_id)
            LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
            WHERE s.book_id=? ORDER BY s.step""",
        (book,),
    ):
        check(
            row["step"] == len(records) + 1
            and row["state"] == "done"
            and row["selected"] == row["result_ref"]
            and row["status"] == "accepted",
            "incomplete_intent",
        )
        records.append(
            Turn(
                json.loads(row["scope"]),
                MODELS[row["mode"]].model_validate_json(row["response"]),
                json.loads(row["decision"]),
                row["result_ref"],
            )
        )
    return records


def _final(c, book):
    # The public reader never deserializes a private I04 response or its free-form metadata.
    row = c.execute(
        """SELECT s.step, json_extract(o.decision,'$.action'), json_extract(s.scope,'$.basis')
                   FROM intent_steps s LEFT JOIN intent_outputs o USING(book_id,step,task_id)
                   JOIN tasks t USING(book_id,task_id)
                   LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
                   WHERE s.book_id=? AND t.state='done' AND t.result_ref=o.result_ref AND r.status='accepted'
                   AND s.step=(SELECT max(step) FROM intent_steps WHERE book_id=?)""",
        (book, book),
    ).fetchone()
    check(row and row[1] == "final", "incomplete_intent")
    verified = verify.results(c, book)
    check(verified.publishable and row[2] == digest(verified.receipts), "intent_basis_changed")
    return row[0], verified


def dependencies(note):
    return sorted(set(note.查过段号) | {p.段号 for p in note.依据})


def results(c, book, *, changed=()):
    step, verified = _final(c, book)
    changed = set(changed)
    turns = history(c, book)
    conclusion = turns[step - 1].decision
    source = turns[conclusion["source"] - 1]
    items = []
    for section, n in source.value.entries():
        original = {p.段号 for i in n.对应候选 for p in verified.approved[i].item.段号与原句}
        if n.编号 in conclusion["dismissed"] or changed.intersection(
            original | set(dependencies(n))
        ):
            continue
        evidence = tuple(Evidence(**e) for e in source.decision["evidence"][str(n.编号)])
        items.append(Interpretation(section, n, evidence))
    return Plan(tuple(items), tuple(t.receipt for t in turns))


def public(c, book, *, allow=None, recipient="P08", changed=()):
    if recipient != "P08":
        return ()
    step, verified = _final(c, book)
    approved = permissions(book, verified, allow)
    visible = []
    changed = set(changed)
    for raw, pin in c.execute(
        """SELECT sentence,scope_hash FROM intent_short
              WHERE book_id=? AND step=? AND recipient=? ORDER BY ordinal""",
        (book, step, recipient),
    ):
        row = json.loads(raw)
        key = row["owner"], row["paragraph"], row["text"], row["strength"]
        if (
            key in approved
            and approved[key] == pin
            and not changed.intersection(row["dependencies"])
        ):
            visible.append(Public(*key[1:]))
    return tuple(visible)


def save(c, current, request, step, ref, value, data, inputs, turns):
    book = request.book_id
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies
          WHERE book_id=? AND task_id=? AND result_ref=? AND status='accepted'""",
        (book, request.task_id, ref),
    ).fetchone()[0]
    c.execute(
        """INSERT INTO intent_outputs
          (book_id,step,task_id,attempt,request_id,result_ref,response,decision)
          VALUES(?,?,?,?,?,?,?,?)""",
        (
            book,
            step,
            request.task_id,
            attempt,
            request.request_id,
            ref,
            canonical(value.model_dump()),
            canonical(data),
        ),
    )
    if data["action"] == "final":
        source = value if data["source"] == step else turns[data["source"] - 1].value
        notes = {n.编号: n for _, n in source.entries()}
        for i, row in enumerate(source.可见短版, 1):
            if row.条目编号 in data["dismissed"]:
                continue
            key = row.候选号, row.段号, row.短句, row.强度
            if key not in inputs.permitted:
                continue
            payload = dict(
                owner=row.候选号,
                paragraph=row.段号,
                text=row.短句,
                strength=row.强度,
                dependencies=dependencies(notes[row.条目编号]),
            )
            c.execute(
                "INSERT INTO intent_short VALUES(?,?,?,?,?,?)",
                (book, step, i, "P08", canonical(payload), inputs.permitted[key]),
            )
    return Change(current, (RecordRef(book, "委托意图", step, 1),))
