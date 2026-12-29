"""Small, source-bound D04 corrections. The existing verify step freezes the remainder."""

from collections import Counter

from novel.prompts.compile.model import canonical

from . import lengths

_EXTRACT_ITEMS = 2
_RESOLVE_ITEMS = 3


def _refs(item):
    return {(p.段号, p.原句) for p in item.段号与原句}


def comparison(state, scope):
    # Deferred work may follow comparisons covering entirely different paragraphs.
    return state.checks[scope.get("late", 0) - 1]


def defer(state, scope, report, data, plan=None):
    """Reopen only a new, bounded objection surfaced by the first correction."""

    ids = set(data["unresolved"])
    if (
        not ids
        or not data["paused"]
        or not scope["retry"]
        or not scope.get("explicit_only")
        or ("late" in scope and (not plan or plan.get("carry")))
        or ids & state.unresolved
        or any(v.判定 in {"冲突", "漏提"} for v in report.逐项核对)
    ):
        return
    original = {str(i) for i in ids}
    prior = [v for check in state.checks for v in check.逐项核对 if v.候选号或漏项 in original]
    # After a correction, the new claim can be supported but its referent still
    # unbound. Revisit only the link, without replacing the original words.
    link_only = (
        report.结论 == "可发布"
        and not report.待补原句
        and ids <= state.uncertain & state.rewritten
        and all(v.判定 == "原文支持" for v in report.逐项核对)
        and original <= {v.候选号或漏项 for v in report.逐项核对}
    )
    if (
        not plan
        and not link_only
        and (
            report.结论 != "需局部重提"
            or ids & state.rewritten
            or {v.候选号或漏项 for v in prior} != original
            or any(v.判定 not in {"原文支持", "指代未定"} for v in prior)
        )
    ):
        return
    timing = {
        rule.owner
        for rule in state.conditions
        if rule.pending
        and rule.relation == "先于"
        and rule.owner in ids
        and state.candidates[rule.owner].item.类别 in {"前史", "开场"}
    }
    fresh = {int(v.候选号或漏项) for v in report.逐项核对 if v.判定 == "解释过强"}
    extra = {}
    if plan:
        # One newly disputed, previously accepted fact may surface while
        # repairing another. Never re-extract a replacement or clear a prior
        # hold before the entire paragraph is read and accepted again.
        if (
            plan["mode"] != "I01"
            or report.结论 != "需局部重提"
            or not fresh
            or not fresh <= ids
            or fresh & state.rewritten
            or not fresh <= {int(v.候选号或漏项) for v in prior if v.判定 == "原文支持"}
            or any(v.判定 != "原文支持" for v in prior if int(v.候选号或漏项) in fresh)
            or not (ids - fresh) <= timing & state.rewritten
            or set(scope["paragraphs"]) != set(plan["review"])
            or not set(data["paused"]) <= set(plan["hold"])
        ):
            return
        extra = dict(carry=sorted(ids | set(plan["replace"])), expand_context=True)
    linked = state.linked(ids)
    positions = {p for i in ids for p, _ in _refs(state.candidates[i].item)}
    review = set(scope["paragraphs"]) | {
        p for i in linked for p, _ in _refs(state.candidates[i].item)
    }
    if (
        (not link_only and (not fresh or not ids <= fresh | timing))
        or not set(report.待补原句) <= positions
        or not set(data["paused"]) <= positions
        or (review & state.paused) - (set(plan["hold"]) if plan else set())
        or linked & state.unresolved
        or not linked <= set(scope["ids"])
    ):
        return
    index = len(state.checks) + 1
    state.deferred[index] = dict(
        mode="I02" if link_only else "I01",
        late=index,
        retry=True,
        ids=sorted(linked),
        replace=[] if link_only else sorted(fresh if plan else ids),
        **(extra or ({"expand_context": True} if link_only or report.待补原句 else {})),
        gaps=[],
        paragraphs=sorted(positions),
        review=sorted(review),
        context=scope.get("context", []),
        hold=plan["hold"] if plan else data["paused"],
    )


def _take(state, ids, limit):
    pending, picked = set(ids), set()
    while pending and len(picked) < limit:
        unit = state.linked({min(pending)}) & pending
        if picked and len(picked) + len(unit) > limit:
            break
        picked.update(unit)
        pending.difference_update(unit)
    return sorted(picked), sorted(pending)


def focus(state, scope):
    """Never partition a relation/identity component. Keep one final comparison."""
    if scope["mode"] == "I02":
        ids, later = _take(state, scope["ids"], _RESOLVE_ITEMS)
        positions = {p for i in ids for p, _ in _refs(state.candidates[i].item)}
        return dict(
            scope, ids=ids, later=later, paragraphs=sorted(positions), review=scope["paragraphs"]
        )

    targets, later = _take(state, scope["replace"], _EXTRACT_ITEMS)
    gaps = scope.get("gaps")
    if gaps is None:
        # Keep indices into the immutable comparison, not duplicate source text.
        gaps = [
            [v.来源段号, i]
            for i, v in enumerate(state.checks[-1].逐项核对, 1)
            if v.候选号或漏项 == "漏项"
        ]
        owned = {p for n in scope["replace"] for p, _ in _refs(state.candidates[n].item)}
        # A missed length preference can also be discovered by the program alone.
        owned.update(p for p, _ in gaps)
        gaps.extend([p, 0] for p in scope["paragraphs"] if p not in owned)
    count = max(0, _EXTRACT_ITEMS - len(targets))
    now = gaps[:count]
    positions = {p for n in targets for p, _ in _refs(state.candidates[n].item)}
    positions.update(p for p, _ in now)
    return dict(
        scope,
        replace=targets,
        gaps=now,
        later=later,
        later_gaps=gaps[count:],
        paragraphs=sorted(positions),
    )


def issues(state, scope):
    targets = {str(n) for n in scope["replace"]}
    return [
        row.model_dump()
        for i, row in enumerate(comparison(state, scope).逐项核对, 1)
        if row.候选号或漏项 in targets or [row.来源段号, i] in scope["gaps"]
    ]


def disputed(state, scope, value):
    """Only an explicitly reported omission can be referred back to the original reader."""
    if not scope.get("explicit_only"):
        return set()
    queries = {(q.段号, q.问题) for q in value.待回查 if q.缺项或并列读法 != "未说明"}
    return queries & {(p, state.checks[-1].逐项核对[i - 1].原句) for p, i in scope["gaps"] if i}


def _targets(state, scope, questions=()):
    for n in scope["replace"]:
        yield _refs(state.candidates[n].item)
    for pos, j in scope["gaps"]:
        if j and (ref := (pos, state.checks[-1].逐项核对[j - 1].原句)) not in questions:
            yield {ref}


def _retained(state, scope):
    assigned = {q for refs in _targets(state, scope) for q in refs}
    implicit = {p for p, index in scope["gaps"] if not index}
    for n, candidate in state.candidates.items():
        if n not in scope["replace"] and any(
            (p, q) in assigned or p in implicit for p, q in _refs(candidate.item)
        ):
            yield n, candidate.item


def reminder(state, scope):
    kept = [[n, item.类别, item.原称与内容.model_dump()] for n, item in _retained(state, scope)]
    implicit = [p for p, index in scope["gaps"] if not index]
    return (
        "本批只按列出的旧号和漏项逐一重提，逐项沿用其完整引句；同一句的不同事实分别给条目，不合并。"
        "同段其他事项不重列。已保留（编号、类别、内容）"
        + canonical(kept)
        + "。"
        + ("另按段号补回漏掉的整体篇幅偏好" + canonical(implicit) + "。" if implicit else "")
        + (
            "若单列的漏项仅因用户未指定细节而误报，不编条目。用待回查逐项提交，段号照录，"
            "问题逐字填该漏项的完整原句，缺项或并列读法说明原句规定了什么、何处仍有创作空间。"
            "段落覆盖仍列责任段，无条目时条目序号填空数组。此法不能撤掉要纠正的旧号或篇幅偏好。"
            if scope.get("explicit_only") and any(i for _, i in scope["gaps"])
            else ""
        )
    )


def accepts(state, scope, value):
    """Require every targeted occurrence, not just one arbitrary fact from the paragraph."""
    targets = list(_targets(state, scope, disputed(state, scope, value)))
    needed = Counter(q for refs in targets for q in refs)
    implicit = {pos for pos, index in scope["gaps"] if not index}
    if len(value.条目) < len(targets) + len(implicit):
        return False

    def facts(item):
        body = canonical(item.model_dump(exclude={"局部序号", "段号与原句"}))
        return {(q, body) for q in _refs(item)}

    seen = {f for _, item in _retained(state, scope) for f in facts(item)}
    for item in value.条目:
        refs = _refs(item)
        keys = facts(item)
        if seen & keys or not (
            any(refs <= group for group in targets)
            or all(p in implicit and lengths.claim(item, q) for p, q in refs)
        ):
            return False
        seen.update(keys)
        needed.subtract(refs)
    return all(n <= 0 for n in needed.values())
