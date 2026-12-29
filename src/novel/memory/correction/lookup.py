"""Allow a single B03.V03 read between two independently receipted V03 scopes."""

from dataclasses import replace

from novel.core.material import Domain, RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import decision_profile
from novel.prompts import RoundKey
from novel.storage.commit import Change
from novel.verify.semantic import Case as Reading
from novel.verify.semantic import Concern
from novel.verify.semantic import ledger as decisions
from novel.verify.semantic import lookup as tools
from novel.workflow import graph

from . import evidence, ledger
from .protocol import Missing

_KEY = RoundKey("B03", "V03")


def _reading(c, store, case, reserve):
    snap, d = case.snapshot, case.doubt
    book = snap.book_id
    check(evidence.prepare(c, store, snap, d) == case, "stale_correction_case")
    first = ledger.result(c, case)
    check(first and isinstance(first.answer.结论, Missing), "missing_correction_gap")
    if (
        not reserve
        or c.execute(
            "SELECT 1 FROM memory_lookups WHERE book_id=? AND expanded=?", (book, case.key)
        ).fetchone()
    ):
        return None

    # Commission documents have their own coordinates. B03 may only expand the locked book.
    check(all(ch > 0 for ch, _, _ in reserve), "wrong_lookup_source")
    initial = tuple(q for q in case.quotes if q.source.domain == Domain.FINAL)
    people = {
        (p.name, p.entity)
        for e in case.events
        for p in e.parties
        if p.entity
        and p.name in d.question
        and p.role in ("感知者", "知情者", "交出方", "接收方", "听者", "主体")
    }
    if len(people) != 1:
        return None
    person, entity = people.pop()
    e = next(
        ev for ev in case.events if any(p.name == person and p.entity == entity for p in ev.parties)
    )
    anchor = next((q for q in e.row.citations if person in q.quote), None)
    if not anchor:
        return None
    allowed = evidence.prepare(c, store, snap, replace(d, ranges=(*d.ranges, *reserve)))
    extra = tuple(q for q in allowed.quotes if q not in case.quotes)
    if not extra:
        return None
    stop = max(
        (q.source.local_id, q.spans[0].paragraph, q.spans[0].end) for q in (*initial, *extra)
    )
    concern = Concern(d.reason, d.question, person, "行动", "补查", e.event)
    reading = Reading(
        snap, concern, person, e.moment or 0, stop, anchor, initial, extra, "待证", digest=case.key
    )
    return reading, first.answer.结论, allowed.quotes


def _turn(gateway, store, receiver, case, reserve, profile, *, run):
    service = gateway.service
    db, book = service.db, service.book
    snap = case.snapshot
    check(book == snap.book_id and receiver.role == "V03", "wrong_lookup_receiver")
    ctx = db.read(lambda c: _reading(c, store, case, reserve))
    if not ctx:
        return None
    reading, missing, authorized = ctx
    basis = reading.key

    def extend(c, value):
        extra = tools.resolve(reading, missing, value)
        if not extra:
            return None
        added = tuple(
            (q.source.local_id, q.spans[0].paragraph, q.spans[0].paragraph) for q in extra
        )
        doubt = replace(case.doubt, ranges=(*case.doubt.ranges, *added))
        # All added spans were verified by prepare before dispatch. The next V03 will
        # independently reopen them. Do not replay the book inside the write transaction.
        included = set(case.quotes).union(extra)
        quotes = tuple(q for q in authorized if q in included)
        return replace(
            case,
            doubt=doubt,
            quotes=quotes,
            new_materials=evidence.new_materials(c, book, doubt, quotes),
        )

    def current(c):
        check(
            graph.head(c, book) == snap
            and not c.execute("SELECT 1 FROM delivery_freezes WHERE book_id=?", (book,)).fetchone(),
            "stale_correction_case",
        )
        row = c.execute(
            """SELECT l.*, t.state,t.snapshot_id,t.acceptance,t.result_ref
          FROM memory_lookups l JOIN tasks t USING(book_id,task_id)
          WHERE l.book_id=? AND l.scope=?""",
            (book, case.key),
        ).fetchone()
        if row:
            check(
                row["snapshot_id"] == snap.snapshot_id
                and row["acceptance"] == "B03"
                and row["state"] != "stale"
                and row["reserve"] == basis
                and (row["state"] == "done") == bool(row["selected"]),
                "changed_lookup",
            )
        return row

    def restore(c):
        row = current(c)
        check(row and row["selected"], "missing_lookup")
        ref = row["result_ref"]
        text = journal.selected(c, book, row["task_id"], ref, _KEY)
        value = decisions.decode(reading, 2, missing, text)
        check(
            decisions.digest(row["packet"], ref, value) == row["selected"], "changed_lookup_reply"
        )
        larger = extend(c, value)
        check((larger.key if larger else None) == row["expanded"], "changed_lookup_result")
        return larger

    row = db.read(current)
    if row and row["selected"]:
        return db.read(restore) if run else None
    n = (
        row["task_id"]
        if row
        else db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)
            ).fetchone()[0]
        )
    )
    blocks, allowed, models = tools.build(reading, missing)
    profile = decision_profile(profile, allowed)
    req = Request(book, "planning", n, f"复核补查{n}", snap, dict(scope=case.key, basis=basis))
    request = Job(
        req,
        ReplySchema(_KEY, models, route=gateway.route_for(_KEY, profile)),
        blocks,
        replace(receiver, role="B03"),
        "review",
        reading.viewpoint,
        snap.last_chapter,
        reading.moment,
        chapter=reading.cutoff[0],
        tools=allowed,
        profile=profile,
    )
    packet = gateway.prepare(request).frozen.fingerprint
    if row:
        check(row["packet"] == packet, "changed_lookup_packet")
    else:

        def register(c):
            check(not current(c), "duplicate_lookup")
            task = graph.Task(
                n, "check", snap.snapshot_id, "更正补查", "B03", chapter=reading.cutoff[0]
            )
            graph.add(c, book, "planning", (task,))
            c.execute(
                "INSERT INTO memory_lookups VALUES(?,?,?,?,?,NULL,NULL)",
                (book, case.key, n, basis, packet),
            )

        db.write(register)
    if not run:
        return request

    def valid(value):
        try:
            tools.resolve(reading, missing, value)
        except ValueError:
            return False
        return True

    def claim(task):
        return service.claim(
            task, "更正补查", LogicalKey(f"{book}.task", "planning", "root", "B03", "main", task)
        )

    def save(c, head, accepted, ref):
        pending = current(c)
        check(
            pending
            and pending["task_id"] == n
            and pending["packet"] == packet
            and not pending["selected"],
            "changed_lookup",
        )
        larger = extend(c, accepted.value)
        c.execute(
            "UPDATE memory_lookups SET selected=?,expanded=? WHERE book_id=? AND task_id=?",
            (
                decisions.digest(packet, ref, accepted.value),
                larger.key if larger else None,
                book,
                n,
            ),
        )
        return Change(head, (RecordRef(book, "更正补查", n, 1),))

    submit(gateway, request, claim, expected=packet, check=valid, write=save)
    return db.read(restore)


def job(gateway, store, receiver, case, reserve, *, profile=None):
    return _turn(gateway, store, receiver, case, reserve, profile, run=False)


def expand(gateway, store, receiver, case, reserve, *, profile=None):
    return _turn(gateway, store, receiver, case, reserve, profile, run=True)
