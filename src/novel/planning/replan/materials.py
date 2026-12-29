"""N10. Project only the losing pending actions and their immediate context for F01."""

from novel.core.material.model import check
from novel.memory import continuity, opening
from novel.memory.correction.ledger import post_lock
from novel.planning import impact, scale, volume

from .model import Case, Line

_STATUS = {"满足": "仍可用", "等待": "未到期", "待证": "待证", "失效": "前提失效"}


def _neighbors(report, key):
    """Keep the direct result links and the preceding/following unexecuted P03 steps."""
    v, i = key
    refs = set(report.index.adjacent(key))
    refs.update(k for k in ((v, i - 1), (v, i + 1)) if k in report.actions)
    return tuple(sorted(refs))


def _obligations(plan, g, i, due, n):
    """The volume preparation carries the parent's promise, never its fulfilment."""
    name = g.actions[i].行动.简称
    refs = {k for k, actions in g.by_record.items() if i in actions}
    refs.update(dep.source for group in g.routes[i] for dep in group)
    if plan.graph.version == g.version:
        chapter = next(ch for ch in plan.proposal.近期行动 if g.actions[i] in ch.有序行动)
        duties = {d.id: d for d in plan.duties}
        for link in chapter.承接:
            if link.行动 == name:
                refs.update(duties[link.责任号].requirements)
        low = high = chapter.章号
    else:
        low, high = n + 1, due or plan.book.layout.ends[-1]
    return tuple(
        x.要求号
        for x in plan.book.proposal.要求落实表
        if x.要求号 in refs
        or g.version == plan.book.graph.version
        and x.行动 == name
        or x.行动 == "无"
        and x.起章 <= high
        and x.止章 >= low
    )


def _cancel(plan, report, key, action):
    # No inference from the absence of a hard requirement. A free method is not an optional goal.
    if key[0] != plan.graph.version or action.可改范围.可变处 != "可撤销":
        return False
    ch = next(ch for ch in plan.proposal.近期行动 if action in ch.有序行动)
    name = action.行动.简称
    if any(d.行动 == name for d in ch.承接):
        return False
    idx = report.index
    if (
        any(
            (v, n) in report.actions
            and dep.source in plan.graph.outcomes
            and dep.source.action == key[1]
            for (v, n, _, _), dep in idx.dependencies.items()
        )
        or key in idx.before
    ):
        return False
    return any(
        a in ch.有序行动 and (key[0], i) not in report.failed for i, a in plan.graph.actions.items()
    )


def _line(plan, report, key, events, chain, original):
    v, i = key
    g = report.index.graphs[v]
    a = g.actions[i]
    status = _STATUS[report.actions[key].status]
    due = report.index.due.get(key)
    needed = _obligations(plan, g, i, due, report.snapshot.last_chapter)
    reasons, proof, searched = [], {}, []
    for j, group in enumerate(a.前提, 1):
        for k, term in enumerate(group, 1):
            point = (*key, j, k)
            verdict = report.terms[point]
            ref = report.index.dependencies[point].source
            why = [f"第{j}组第{k}项 {term.引用}（条件 {term.条件}）"]
            if isinstance(ref, int):
                why.extend(q.quote for q in original(ref))
            else:
                why.append(report.index.graphs[ref.version].outcomes[ref].完成标准)
            why.extend((verdict.status, *verdict.reasons))
            if verdict.remaining:
                why.append("尚缺" + verdict.remaining)
            reasons.append("，".join(why))
            gap = report.gaps.get(ref)
            if gap:
                searched.extend((b.chapter, b.first, b.last) for b in gap.batches)
            for event in verdict.evidence:
                e = events[event]
                version = chain.frames[e.chapter - 1].version
                identity = event if hasattr(e.row.item, "种类") else 0
                for q in e.row.citations:
                    for s in q.spans:
                        if s.end > s.start:
                            pin = version.cite((s,))
                            if proof.setdefault(pin, identity) != identity:
                                proof[pin] = 0
    scope = a.可改范围
    failed = status == "前提失效"
    check(not failed or proof, "missing_failure_proof")
    check(not failed or due is None or due > report.snapshot.last_chapter, "expired_replan_item")
    cancel = failed and not needed and _cancel(plan, report, key, a)
    return Line(
        v,
        i,
        a,
        due,
        tuple(reasons or ["无额外前提"]),
        status,
        tuple(proof),
        needed,
        _neighbors(report, key),
        editable=failed and (scope.办法 or scope.对象 or scope.执行者 or cancel),
        cancelled_allowed=cancel,
        searched=tuple(dict.fromkeys(searched)),
        event_ids=tuple(proof.values()),
    )


def _passages(chain, lines):
    # B03 may recover adjacent prose or a passage with an identified participant.
    # A spelling match alone is not a person's history.
    primary = {(q.source.local_id, q.spans[0].paragraph) for line in lines for q in line.proof}
    reserve = {(ch, p + d) for ch, p in primary for d in (-2, -1, 1, 2)}
    # Retain actor preference order. Resolve proposed keys only at this lock's cut.
    parties = tuple(chain.entity(key) for key in lines[0].action.执行者)
    names = {}
    for e in chain.projection.events:
        for p in e.parties:
            if p.entity and p.entity in parties and p.role != "提及":
                names[p.entity] = p.name
                reserve.update((e.chapter, s.paragraph) for s in e.row.source.spans)

    def quotes(points):
        for ch, p in sorted(points):
            v = chain.frames[ch - 1].version
            if 1 <= p <= len(v.paragraphs):
                row = v.paragraphs[p - 1]
                if row.end > row.start:
                    q = v.excerpt(p, 0, p, row.end - row.start)
                    if q.quote.strip():
                        yield q

    subject = next((names[n] for n in parties if n in names), "")
    return tuple(quotes(primary)), tuple(quotes(reserve - primary)) if subject else (), subject


def prepare(c, store, snapshot, receipt) -> Case | None:
    chain = continuity.read(c, store, snapshot, receipt=receipt)
    root, basis = post_lock(c, snapshot)
    check(basis == snapshot.snapshot_id, "stale_impact")
    report = impact.read(c, store, snapshot, receipt, chain=chain)
    if not report.failed:
        return None
    check(not report.stopped, "locked_deadline_missed")
    check(not report.overdue, "missed_deadline")
    check(not report.referrals, "correct_memory_first")
    check(not chain.projection.disputes, "disputed_prerequisite")
    plan = volume.results(c, snapshot)
    versions = {}

    def original(i):
        return opening.evidence(c, store, snapshot, i, versions=versions)

    adjacent = {k for target in report.failed for k in _neighbors(report, target)}
    keys = (*report.failed, *sorted((adjacent & report.actions.keys()) - set(report.failed)))
    events = {e.event: e for e in chain.projection.events}
    lines = tuple(_line(plan, report, k, events, chain, original) for k in keys)
    required = {i for line in lines for i in line.requirements}
    mandates = []
    for x in plan.book.proposal.要求落实表:
        if x.要求号 in required:
            q = next((q for q in original(x.要求号) if q.quote == x.原句), None)
            check(q, "missing_replan_mandate")
            mandates.append((x.要求号, x.起章, x.止章, q))
    initial, reserve, subject = _passages(chain, lines)
    name = lines[0].action.行动.简称
    from novel.planning.chapter.history import pressure
    from novel.prompts.compile.model import canonical

    source = scale.read_spec(c, snapshot.book_id)
    proof = chain.last.request.payload["proof"]
    pace = pressure(
        plan,
        proof["words"][: snapshot.last_chapter],
        actual=proof["actual"],
        fixed=source.get("chapters") is not None,
    )
    guide = scale.guidance(source, stage="重规划", layout=plan.book.layout)
    if pace:
        guide += canonical(pace)
    return Case(
        snapshot,
        receipt,
        root,
        lines,
        tuple(mandates),
        initial,
        reserve,
        subject,
        f"哪些已发生的选择影响{subject}按原办法完成{name}？",
        chain.last.day_at(chain.cutoff[1]) or 0,
        guide,
    )
