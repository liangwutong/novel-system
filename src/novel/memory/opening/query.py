"""Planning reads the private book. Scene readers receive only currently visible wording."""

from dataclasses import astuple

from novel.book import intent
from novel.book.resolve import Condition
from novel.core.material import Domain, Source
from novel.core.material.model import check
from novel.storage.sqlite.sources import load
from novel.workflow import graph

from .model import UNKNOWN, Entity, Grant, Knowledge, Line, Mention, Plan, Record


def _scope(c, snapshot):
    b = snapshot.book_id
    row = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (b, snapshot.snapshot_id)
    ).fetchone()
    check(row and tuple(row) == astuple(snapshot), "invalid_memory_snapshot")
    pin = c.execute(
        """SELECT p.revision,r.receipt_id FROM memory_publications p
           JOIN receipts r USING(book_id,operation,request_id)
           WHERE p.book_id=? AND p.revision<=? AND p.commission=? AND p.snapshot_id=r.actual
           ORDER BY p.revision DESC LIMIT 1""",
        (b, snapshot.memory, snapshot.commission),
    ).fetchone()
    check(pin, "unpublished_memory")
    return (b, pin[0]), str(pin[1])


def _rows(c, key, table, order):
    return c.execute(
        "SELECT * FROM " + table + " WHERE book_id=? AND revision=? ORDER BY " + order, key
    )


def _records(c, key):
    return tuple(Record(*tuple(r)[2:-1]) for r in _rows(c, key, "memory_records", "id"))


def _knowledge(c, key):
    return tuple(
        Knowledge(*tuple(r)[2:]) for r in _rows(c, key, "memory_knowledge", "record_id,observer")
    )


def planning(c, snapshot):
    key, receipt = _scope(c, snapshot)
    uses = {}
    for _, _, grant, event in _rows(c, key, "memory_exercise", "grant_id,event_id"):
        uses.setdefault(grant, []).append(event)
    return Plan(
        receipt,
        _records(c, key),
        tuple(Entity(*tuple(r)[2:]) for r in _rows(c, key, "memory_entities", "id")),
        tuple(Mention(*tuple(r)[2:]) for r in _rows(c, key, "memory_mentions", "id,record_id")),
        tuple(tuple(r)[2:] for r in _rows(c, key, "memory_choices", "record_id,possible")),
        _knowledge(c, key),
        tuple(
            Grant(i, n, a, tuple(uses.get(i, ())))
            for _, _, i, n, a in _rows(c, key, "memory_grants", "record_id")
        ),
        tuple(
            Condition(*tuple(r)[2:]) for r in _rows(c, key, "memory_conditions", "owner,position")
        ),
        intent.results(c, snapshot.book_id),
    )


def evidence(c, store, snapshot, record_id, *, versions=None):
    """Reuse only verified sources read in this same snapshot and transaction."""
    key, _ = _scope(c, snapshot)
    result = []
    versions = {} if versions is None else versions
    for row in c.execute(
        """SELECT * FROM memory_evidence WHERE book_id=? AND revision=? AND record_id=?
           ORDER BY ordinal""",
        (*key, record_id),
    ):
        source = Source(Domain.COMMISSION, key[0], row["material"], row["commission"])
        if source not in versions:
            versions[source] = load(c, store, source)
        p = row["paragraph"]
        citation = versions[source].excerpt(p, row["start_cp"], p, row["end_cp"])
        check(citation.sha256 == row["sha256"] and citation.quote == row["quote"], "changed_origin")
        result.append(citation)
    check(result, "unknown_record")
    return tuple(result)


def _before(record, day, cutoff):
    if record.position != UNKNOWN and (record.chapter is None or record.chapter > cutoff):
        return False
    if record.day is not None:
        return day is not None and record.day <= day
    return record.story == "开篇前" or (record.story == UNKNOWN and day is None)


def happened(c, snapshot, *, day=None):
    key, _ = _scope(c, snapshot)
    return tuple(
        r
        for r in _records(c, key)
        if r.kind in ("事件", "事实", "关系", "行使")
        and r.state == "已核"
        and _before(r, day, snapshot.last_chapter)
    )


def known(c, snapshot, person, *, day=None):
    key, _ = _scope(c, snapshot)
    check(type(person) is int and person > 0, "invalid_observer")
    records = {r.id: r for r in _records(c, key)}
    return tuple(
        k
        for k in _knowledge(c, key)
        if k.person == person and k.available(records[k.record_id], snapshot.last_chapter, day)
    )


def disclosable(c, snapshot):
    """A release date is not evidence that the reader has seen the information."""
    key, _ = _scope(c, snapshot)
    return tuple(
        r
        for r in _records(c, key)
        if r.access == "限场"
        and r.visible_at <= snapshot.last_chapter
        and (r.chapter is None or r.chapter <= snapshot.last_chapter)
    )


def writer(c, snapshot, scene):
    return _lines(c, snapshot, scene, first=False)


def notice(c, snapshot, scene):
    """One prospective line at the next chapter. This never changes historical disclosure."""
    return _lines(c, snapshot, scene, first=True)


def readable(task):
    """Rebuild the same P08 inputs while restoring a receipt, backoff or format correction."""
    if task["state"] in ("ready", "running"):
        return True
    return (
        task["kind"] == "prepare"
        and task["parent"] is not None
        and (
            (task["state"] == "review" and bool(task["result_ref"]))
            or (task["state"] == "blocked" and task["resume_when"] == "repair")
            or (task["state"] == "waiting" and task["retry_utc"] is not None)
        )
    )


def _lines(c, snapshot, scene, *, first):
    task = c.execute(
        "SELECT * FROM tasks WHERE book_id=? AND task_id=?", (snapshot.book_id, scene.task_id)
    ).fetchone()
    if not task or not readable(task):
        return ()
    return _visible_lines(c, snapshot, scene, task, first=first)


def _visible_lines(c, snapshot, scene, task, *, first):
    """Filter one already authorized task. D13 can reconstruct it from its handoff receipt."""
    if first and (
        len(scene.records) != 1
        or type(scene.records[0]) is not int
        or type(scene.listener) is not str
        or scene.listener.strip() in ("", UNKNOWN)
        or scene.cutoff not in (None, snapshot.last_chapter)
        or (scene.day is not None and (type(scene.day) is not int or scene.day < 0))
    ):
        return ()
    key, _ = _scope(c, snapshot)
    cutoff = snapshot.last_chapter if scene.cutoff is None else scene.cutoff
    if (
        task["book_id"] != snapshot.book_id
        or task["task_id"] != scene.task_id
        or task["snapshot_id"] != snapshot.snapshot_id
        or task["acceptance"] != "P08"
        or task["kind"] not in ("write", "prepare")
        or not graph.valid(c, task)
        or type(cutoff) is not int
        or not 0 <= cutoff <= snapshot.last_chapter
        or task["chapter"] != snapshot.last_chapter + 1
    ):
        return ()
    selected = set(scene.records)
    records = {
        r.id: r
        for r in _records(c, key)
        if r.id in selected
        and r.access == "限场"
        and (r.visible_at == task["chapter"] if first else r.visible_at <= cutoff)
        and _before(r, scene.day, task["chapter"] if first else cutoff)
    }
    allowed = set()
    for m in _rows(c, key, "memory_mentions", "id,record_id"):
        r = records.get(m["record_id"])
        if not r:
            continue
        pairs = (
            (r.speaker_name, scene.speaker),
            (m["listener"], scene.listener),
            (m["occasion"], scene.occasion),
            (m["term"], scene.term),
        )
        if all(expected == UNKNOWN or expected == actual for expected, actual in pairs):
            allowed.add(r.id)
    proofs = list(_rows(c, key, "memory_evidence", "record_id,ordinal"))
    output = []
    for p in proofs:
        if p["record_id"] not in allowed:
            continue
        # No fragment of a private clause may be exposed through a shared sentence.
        if any(
            q["record_id"] not in allowed
            and q["material"] == p["material"]
            and q["paragraph"] == p["paragraph"]
            and q["start_cp"] < p["end_cp"]
            and p["start_cp"] < q["end_cp"]
            for q in proofs
        ):
            continue
        record = records[p["record_id"]]
        quote = p["quote"]
        name = record.name
        if quote.count(name) == 1:
            output.append(Line(name, record.action if record.action in quote else UNKNOWN, quote))
    return tuple(dict.fromkeys(output))
