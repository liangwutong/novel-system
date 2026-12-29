"""Read the selected T12 reply once. Reuse the chapter's own D14/H16 handoff."""

import json

from novel.core.material import Domain, Kind, Source
from novel.core.material.model import check
from novel.gateway.dispatch import journal
from novel.planning import chapter
from novel.prompts import RoundKey
from novel.verify import coverage, extract, review
from novel.workflow import graph
from novel.writing.draft import handoff
from novel.writing.release import Release
from novel.writing.scenes import Scenes, ledger

from . import evidence


def _open(c, r):
    b = r.book
    plan = chapter.results(c, r.snapshot)
    parent = plan.position.task
    selected = c.execute(
        "SELECT manifest FROM trial_selections WHERE book_id=? AND parent=?", (b, parent)
    ).fetchone()
    check(selected and selected[0], "trial_not_selected")
    m = dict(json.loads(selected[0]), plan=plan.receipt)
    check(not plan.pending and plan.trial_end == m["last_scene"], "unresolved_assignment")
    evidence.restore(c, r, m)
    root = graph.current(c, b, plan.task)
    if root["state"] == "blocked":
        check(root["reason"] == "trial_handoff", "trial_root_blocked")
        graph.resume(c, b, plan.task, "selected_receipt_verified")
    return plan, m


def _accept(r, plan, m, unit):
    snapshot, b, store = r.snapshot, r.book, r.store
    parent = unit.parent if unit else plan.task
    if unit:
        check(m["last_scene"] == unit.last and unit.first == 1, "wrong_trial_range")
        m = dict(m, chain=unit.chain)
    req = handoff._request(snapshot, parent, m)
    operation = "scene_handoff" if unit else "candidate_handoff"
    if not r.gateway.committer.lookup(operation, req):
        writer = m["writer"]
        text = r.db.read(
            lambda c: journal.selected(
                c, b, writer, m["calls"][0]["result_ref"], RoundKey("W04", "trial")
            )
        )
        src = Source(Domain.CANDIDATE, b, writer, m["revision"], m["branch"])
        data = text.encode()
        raw = store.put(src, Kind.ORIGINAL, data)
        reading = store.put(src, Kind.TEXT, data)
        active = r.service.guard(r._claim(parent), req)

        def guard(c):
            if not active(c):
                return False
            evidence.restore(c, r, m)
            handoff._selected(c, b, m, text)
            return True

        def commit(c, now):
            if unit:
                return ledger.save(c, store, now, unit, req, m, raw, reading)
            return handoff.register(c, store, now, parent, req, m, raw, reading, plan=plan)

        r.gateway.committer.apply(operation, req, guard=guard, write=commit)
    load = ledger.load if unit else handoff.load
    item = r.db.read(lambda c: load(c, store, snapshot, parent))
    check(item.manifest == m, "changed_selection")
    return item


def receive(work, snapshot, *, audit=False):
    gateway = work.gateway
    store = work.flow.plan.store
    r = Release(
        gateway,
        store,
        work.receivers,
        snapshot,
        moment=work.moment,
        history=work.history,
        profiles=work.profiles,
        **work.context,
    )
    plan, m = r.db.write(lambda c: _open(c, r))
    n = len(plan.proposal.场次与候选材料编号)
    grouped = plan.trial_end < n
    if grouped:
        scenes = Scenes(
            gateway,
            store,
            work.receivers,
            snapshot,
            profiles=work.profiles,
            moments=(work.moment,) * n,
            history=work.history,
            contexts={i: work.context for i in range(1, n + 1)},
        )
        parts, _ = r.db.read(scenes._scan)
        first = parts[0].candidate if parts else _accept(r, plan, m, scenes.schedule())
    else:
        first = _accept(r, plan, m, None)
    if not audit:
        return first
    if grouped:
        scenes.run()
    reader = coverage.Merge if grouped else extract.Extraction
    extraction = reader(
        gateway, store, work.receivers["V01"], snapshot, plan.task, profile=work.profiles.get("V01")
    )
    while steps := extraction.schedule():
        extraction.execute(steps[0])
    verification = review.Audit(
        gateway, store, work.receivers["V02"], snapshot, plan.task, profiles=work.profiles
    )
    while steps := verification.schedule():
        verification.execute(steps[0])
    return verification.result()
