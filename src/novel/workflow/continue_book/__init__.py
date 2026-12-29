"""Advance one lock through D07, before authorizing either a gap fill or a P07."""

from dataclasses import asdict

from novel.core.material import RecordRef, Request
from novel.core.material.model import MaterialError, check
from novel.core.runtime import LogicalKey
from novel.memory import continuity
from novel.planning import impact, volume
from novel.planning.book.materials import specification
from novel.planning.book.protocol import project
from novel.planning.volume.protocol import Start
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .review import ReviewWindow

__all__ = ["advance", "ReviewWindow"]


def _evidence(report):
    check(not report.stopped, "locked_deadline_missed")
    check(not report.overdue, "missed_deadline")
    check(not report.warnings, "recheck_reviewed_premise")


def prerequisites(chain, slide, report):
    """Only explicit support can make a former plan an executable next action."""
    _evidence(report)
    old = slide.previous
    n = slide.snapshot.last_chapter
    check(
        1 <= old.index <= len(old.book.layout.ends)
        and chain.last.volume == old.index
        and n in old.window,
        "volume_boundary",
    )
    check(slide.keep and slide.keep[0].章号 == n + 1, "missing_next_action")
    completed = {(d.chapter, d.requirement, d.status) for d in chain.duties}
    for row in old.book.proposal.要求落实表:
        k = row.要求号
        if row.行动 == "无":
            check(
                row.起章 > n or row.止章 < n or (n, k, "ban_checked") in completed, "unchecked_ban"
            )
            continue
        for t in row.准备章位:
            check(t > n or (t, k, "preparation") in completed, "missed_preparation")
    proof = chain.last.request.payload["proof"]
    check(
        proof["counter"] == "正文1" and proof["plan"] == old.book.graph.version,
        "history_needs_recheck",
    )
    achieved = dict(proof["actual"])
    for d in old.duties:
        if d.id not in slide.required and d.kind == "承接":
            check(d.action in achieved, "missing_parent_result")
    g = old.graph
    records = {r.id: r for r in g.memory.records}
    index = {a.行动.简称: i for i, a in g.actions.items()}
    for a in slide.keep[0].有序行动:
        i = index[a.行动.简称]
        check(a.可改范围.类别 == "普通" and g.deadlines.get(i, n + 1) > n, "replan_required")
        route = report.require(g, i)
        branches = g.routes[i]
        options = {d.source for group in branches for d in group}
        chosen = {d.source for d in branches[route - 1]} if route else set()
        for k, targets in g.by_record.items():
            if not isinstance(k, int) or i not in targets:
                continue
            # A planning citation shared with an unused route is not an extra
            # mandatory condition. Standalone sources remain independently binding.
            if k in options and k not in chosen:
                continue
            r = records[k]
            if r.kind in ("要求", "禁令", "承诺"):
                continue
            check(r.state == "已核" and not r.replaced_by, "unverified_record")
            if r.action in ("持有", "所有"):
                check(
                    r.target
                    and r.subject
                    and chain.holding(r.target, r.subject, right=r.action) == r,
                    "changed_holder",
                )


def _boundary(c, s):
    plan = volume.results(c, s)
    ends = plan.book.layout.ends
    if plan.index < len(ends) and s.last_chapter == ends[plan.index - 1]:
        return plan


def _decide(c, store, s, receipt, *, boundary):
    chain = continuity.read(c, store, s, receipt=receipt)
    check(not chain.last.terminal, "wrong_lock")
    if chain.last.memory < s.memory:
        check(not chain.projection.disputes, "disputed_prerequisite")
        check(
            not c.execute(
                "SELECT 1 FROM chapter_impacts WHERE book_id=? AND chapter=?",
                (s.book_id, s.last_chapter + 1),
            ).fetchone(),
            "recheck_revised_dependencies",
        )
    if boundary and (plan := _boundary(c, s)):
        check(chain.last.volume == plan.index and s.last_chapter in plan.window, "stale_volume")
        report = impact.read(c, store, s, receipt, chain=chain, plan=plan)
        _evidence(report)
        check(not report.referrals, "evidence_review_required")
        check(not report.failed, "replan_required")
        return plan.graph.version, "F02", plan.index
    slide = volume.roll(c, s, receipt)
    from novel.planning.chapter import continuation

    end = slide.previous.book.layout.ends[slide.previous.index - 1]
    check(s.last_chapter + 1 < end or boundary and s.last_chapter + 1 == end, "volume_boundary")
    check(slide.keep, "missing_next_action")
    cue = continuation.read(c, store, s, receipt, actions=slide.keep[0].有序行动, chain=chain)
    report = impact.read(c, store, s, receipt, chain=chain, cue=cue)
    prerequisites(chain, slide, report)
    upper = slide.previous.book
    spec = specification(
        c.execute(
            "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (s.book_id,)
        ).fetchone()
    )
    proof = chain.last.request.payload["proof"]
    locked = proof["words"][: s.last_chapter]
    base = project(
        upper.proposal,
        upper.graph,
        spec,
        prepare=False,
        snapshot=s,
        locked=locked,
        actual=proof["actual"],
        absent=tuple(i for i in upper.graph.actions if i not in dict(proof["actual"])),
        last_receipt=receipt,
    )
    check(base.status == "可行", "global_replan_required")
    from novel.planning.chapter.history import pressure

    pace = pressure(
        slide.previous,
        locked,
        actual=proof["actual"],
        fixed=spec["chapters"] is not None,
    )
    origin = Start(
        来源="末场", 收据=receipt, 依据记录=[s.last_chapter], 依据原句=[chain.tail[-1].quote]
    )
    info = dict(
        origin=origin.model_dump(),
        length=asdict(base.lengths.chapters[s.last_chapter]),
        locked=locked,
        actual=proof["actual"],
        trial=base.problem.fingerprint,
    )
    if slide.missing and chain.identities:
        # Cache only effective roles from the last lock. A plan key or a bare
        # appearance in the text is not evidence for the next rolling window.
        keys = {n: key for key, n in chain.identities.items()}
        roles = [
            dict(
                沿用键=keys[p.entity],
                身份=f"实体{p.entity}",
                角色=p.role,
                章=e.chapter,
                事件=e.event,
            )
            for e in chain.projection.events
            if e.chapter == s.last_chapter
            for p in e.parties
            if p.entity in keys and p.role != "提及"
        ]
        if roles:
            info["appeared"] = roles
    if pace:
        info["pace"] = pace
    role = "F03" if slide.previous.index == len(upper.layout.ends) else "P07"
    return slide.previous.graph.version, "P03.rolling" if slide.missing else role, info


def advance(gateway, store, receipt, *, boundary=False):
    svc = gateway.service
    b = svc.book
    commit = gateway.committer
    s = commit.current()
    check(s and s.last_chapter, "no_locked_chapter")
    row = svc.db.read(
        lambda c: c.execute(
            """SELECT l.successor,l.snapshot_id,ch.receipt_id
        FROM chapters ch JOIN chapter_locks l ON l.book_id=ch.book_id AND l.chapter=ch.chapter_no
        WHERE ch.book_id=? AND ch.chapter_no=? AND l.permit IS NULL""",
            (b, s.last_chapter),
        ).fetchone()
    )
    check(row and str(row["receipt_id"]) == receipt, "wrong_lock")
    from novel.memory.correction.ledger import post_lock

    root, basis_id = svc.db.read(lambda c: post_lock(c, s))
    basis = commit.snapshot(basis_id)
    suffix = "" if root == row["successor"] else f"修订{basis.memory}"
    if root != row["successor"] and basis.plan > commit.snapshot(row["snapshot_id"]).plan:
        suffix += f"根{root}"
    req = Request(b, "planning", root, f"锁后{receipt}{suffix}", basis, dict(lock=receipt))
    old = commit.lookup("impact", req)
    if old:
        return old
    check(s == basis, "stale_impact")
    reason = None
    try:
        version, role, info = svc.db.read(
            lambda c: _decide(c, store, s, receipt, boundary=boundary)
        )
    except MaterialError as exc:
        reason = str(exc)
    lease = svc.claim(
        root, "impact", LogicalKey(f"{b}.task", "planning", "root", "impact", "main", root)
    )

    def save(c, current):
        check(graph.current(c, b, root)["acceptance"] == "impact", "wrong_successor")
        n = current.last_chapter + 1
        if reason:
            graph.block(c, b, root, reason, "recheck_dependencies")
            return Change(current, (RecordRef(b, "待复核", n, root),))
        graph.report(c, b, root, req.fingerprint)
        graph.approve(c, b, root)
        graph.seal(c, b, (root,))
        task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        if role == "F02":
            n = current.last_chapter
        graph.add(
            c,
            b,
            "planning",
            (
                graph.Task(
                    task,
                    "plan",
                    current.snapshot_id,
                    f"第{info}卷末交接" if role == "F02" else f"第{n}章",
                    role,
                    chapter=n,
                ),
            ),
        )
        if role == "F02":
            return Change(current, (RecordRef(b, "卷末交接", info, version),), successors=(task,))
        c.execute(
            """INSERT INTO chapter_impacts(book_id,chapter,version,start,role,root,request_id)
                 VALUES(?,?,?,?,?,?,?)""",
            (b, n, version, canonical(info), role, task, req.request_id),
        )
        return Change(current, (RecordRef(b, "续章", n, version),), successors=(task,))

    return commit.apply("impact", req, guard=svc.guard(lease, req), write=save)
