"""Selected V03 results share the dispatch transaction and its immutable output reference."""

import json
from dataclasses import asdict, dataclass, replace

from pydantic import TypeAdapter

from novel.core.material import Citation, RecordRef, Versions
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.memory.replay.projection import Party
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change, _snapshot
from novel.verify.extract import Located
from novel.verify.extract.protocol import ChangeItem
from novel.workflow import graph

from . import protocol
from .model import Effect

KEY = RoundKey("V03")
_QUOTES = TypeAdapter(tuple[Citation, ...])
_ITEM = TypeAdapter(ChangeItem)


@dataclass(frozen=True, repr=False)
class Result:
    receipt: str
    actual: Versions
    effect: Effect
    answer: protocol.Answer


def row(c, case):
    return c.execute(
        "SELECT * FROM memory_reviews WHERE book_id=? AND scope=?",
        (case.snapshot.book_id, case.key),
    ).fetchone()


def encode(effect):
    data = asdict(effect)
    if effect.change:
        data["change"]["item"] = effect.change.item.model_dump()
    return canonical(data)


def decode(raw):
    data = json.loads(raw)
    data["events"] = tuple(data["events"])
    data["viewers"] = tuple(data["viewers"])
    data["affects"] = tuple(data["affects"])
    data["parties"] = tuple(Party(**p) for p in data["parties"])
    data["proof"] = _QUOTES.validate_python(data["proof"])
    if change := data["change"]:
        data["change"] = Located(
            tuple(change["key"]),
            _ITEM.validate_python(change["item"]),
            *(
                _QUOTES.validate_python(change[k])
                for k in ("citations", "requirements", "mentions")
            ),
        )
    return Effect(**data)


def output(row, ref, raw, revision):
    seal = fingerprint(
        [row["scope"], row["query"], row["packet"], row["evidence"], ref, raw, revision]
    )
    return RecordRef(row["book_id"], "记忆裁定_" + seal, row["task_id"], revision or 0)


def publish(c, current, case, value, ref):
    r = row(c, case)
    check(r and r["effect"] is None and current == case.snapshot, "changed_memory_review")
    effect = protocol.validate(case, value)
    raw = encode(effect)
    revision = None
    if effect.kind not in ("原判断有据", "证据不足", "变化"):
        revision = current.memory + 1
        current = replace(current, snapshot_id=f"修订{revision}任务{r['task_id']}", memory=revision)
    c.execute(
        "UPDATE memory_reviews SET effect=?,revision=? WHERE book_id=? AND scope=?",
        (raw, revision, current.book_id, case.key),
    )
    follow = ()
    if revision:
        b = current.book_id
        task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        label, role = ("整书核验", "F05") if case.pages[-1].terminal else ("锁后影响分析", "impact")
        graph.add(
            c,
            b,
            "planning",
            (
                graph.Task(
                    task, "check", current.snapshot_id, label, role, chapter=current.last_chapter
                ),
            ),
        )
        follow = (task,)
    return Change(current, (output(r, ref, raw, revision),), successors=follow)


def _read(c, book, where, args):
    for r in c.execute(
        f"""SELECT m.*,t.result_ref,r.receipt_id,r.actual,r.expected,r.outputs
        FROM memory_reviews m JOIN tasks t USING(book_id,task_id)
        LEFT JOIN receipts r ON r.book_id=t.book_id AND r.task_id=t.task_id AND r.operation='dispatch'
        WHERE m.book_id=? AND m.effect IS NOT NULL AND {where} ORDER BY m.revision""",
        (book, *args),
    ):
        expected = output(r, r["result_ref"], r["effect"], r["revision"])
        check(
            r["receipt_id"] and json.loads(r["outputs"]) == [list(asdict(expected).values())],
            "changed_memory_review",
        )
        yield r


def result(c, case):
    b = case.snapshot.book_id
    r = next(_read(c, b, "m.scope=?", (case.key,)), None)
    if not r:
        return None
    raw = journal.selected(c, b, r["task_id"], r["result_ref"], KEY)
    value = protocol.Answer.model_validate_json(raw)
    expected = protocol.validate(case, value)
    actual = _snapshot(c, b, r["actual"])
    check(
        r["expected"] == case.snapshot.snapshot_id
        and encode(expected) == r["effect"]
        and (actual.memory == r["revision"] if r["revision"] else actual == case.snapshot),
        "changed_memory_review",
    )
    return Result(str(r["receipt_id"]), actual, expected, value)


def edits(c, snapshot):
    for r in _read(c, snapshot.book_id, "m.revision<=?", (snapshot.memory,)):
        yield r["revision"], json.loads(r["query"])["resolves"], decode(r["effect"])


def post_lock(c, snapshot):
    """Resolve the current post-lock basis. The original E09 receipt never changes."""
    b = snapshot.book_id
    row = c.execute(
        """SELECT l.successor,l.snapshot_id,l.permit,s.memory
        FROM chapter_locks l JOIN book_snapshots s USING(book_id,snapshot_id)
        WHERE l.book_id=? AND l.chapter=?""",
        (b, snapshot.last_chapter),
    ).fetchone()
    check(row and row["memory"] <= snapshot.memory, "wrong_history_revision")
    root, basis = row["successor"], row["snapshot_id"]
    if row["memory"] < snapshot.memory:
        pin = next(_read(c, b, "m.revision=?", (snapshot.memory,)), None)
        check(pin, "missing_revision_receipt")
        basis = pin["actual"]
        jobs = c.execute(
            "SELECT task_id FROM successors WHERE book_id=? AND receipt_id=?",
            (b, pin["receipt_id"]),
        ).fetchall()
        check(len(jobs) == 1, "missing_revision_successor")
        root = jobs[0][0]
    from novel.planning.switch.ledger import latest

    root, basis = latest(c, snapshot) or (root, basis)
    task = graph.current(c, b, root)
    check(
        task["snapshot_id"] == basis
        and task["chapter"] == snapshot.last_chapter
        and task["acceptance"] == ("F05" if row["permit"] else "impact"),
        "missing_successor",
    )
    return root, basis


def successor(c, snapshot, frame):
    check(
        frame.chapter == snapshot.last_chapter and frame.snapshot.book_id == snapshot.book_id,
        "wrong_last_chapter",
    )
    return post_lock(c, snapshot)[0]
