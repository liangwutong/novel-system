"""Limit ambiguous opening chronology to a cited, individually reviewed scene."""

from novel.core.material.model import check
from novel.memory.opening.model import UNKNOWN
from novel.planning.book.protocol import Note


def candidates(archive, position):
    """Never turn an evidence locator into a date or a release by itself."""
    start = set(position.volume.proposal.真实起点.依据记录)
    cited = {d.引用 for a in position.actions for group in a.前提 for d in group if d.条件 == "无"}
    possible = set()
    for n, r in archive.records.items():
        if not (
            (n in start or f"记录{n}" in cited)
            and r.state == "已核"
            and r.kind in ("事实", "事件")
            and r.nature == "叙述"
            and r.negative == "否"
            and r.speaker is None
            and r.speaker_name in (UNKNOWN, "叙述者")
            and r.subject
            and r.access == "规划"
            and r.position in (UNKNOWN, "开篇前", "第1章")
            and r.day in (None, 0)
            and (
                r.category in ("开场", "前史")
                or (
                    r.category == "设定"
                    and r.story in (UNKNOWN, "开篇前")
                    and r.activation == UNKNOWN
                )
            )
            and len(archive.proof[n]) == 1
        ):
            continue
        q = archive.proof[n][0]
        locator = f"材料{q.source.local_id}第{q.spans[0].paragraph}段"
        names = [m for m in archive.plan.mentions if m.record_id == n]
        if (
            r.disclosure not in (UNKNOWN, locator)
            or len(names) != 1
            or names[0].listener != UNKNOWN
            or names[0].term != UNKNOWN
            or q.quote.count(r.name) != 1
        ):
            continue
        possible.add(n)
    # A co-cited fact may have a later reveal. Require every overlapping record
    # to be independently reviewed for the very same scene, or exclude the quote.
    return {
        n: frozenset(others) for n in possible if (others := overlapping(archive, n)) <= possible
    }


def overlapping(archive, n):
    q = archive.proof[n][0]
    span = q.spans[0]
    return {
        k
        for k, items in archive.proof.items()
        if k != n
        for other in items
        if other.source == q.source
        for s in other.spans
        if s.paragraph == span.paragraph and s.start < span.end and s.end > span.start
    }


def question(key):
    return f"{key}的原句是否在本场已成立且可随本场叙述？"


def checks(inputs, proposal):
    if not inputs.entrance:
        return
    offset = sum(1 for _ in proposal.questions())
    for i, scene in enumerate(proposal.场次与候选材料编号, 1):
        present = set(scene.候选材料号)
        scoped = {k: n for k, n in inputs.records.items() if n in inputs.entrance and k in present}
        required = {k for k, _ in inputs.start} if i == 1 else set()
        for j, action in enumerate(proposal.actions(), 1):
            if f"A{j}" not in present:
                continue
            # A disjunction needs one whole branch, not the union of its
            # private statements. D13 and E08 check actual visibility and use.
            paths = [{d.引用 for d in route if d.引用 in inputs.records} for route in action.前提]
            if any(inputs.records[k] in inputs.entrance for path in paths for k in path):
                usable = [path for path in paths if path <= present]
                check(usable, "missing_scene_proof")
                required.update(*usable)
        necessary = {
            inputs.records[k] for k in required if inputs.records.get(k) in inputs.entrance
        }
        check(necessary <= set(scoped.values()), "missing_scene_proof")
        # A shared sentence must be reviewed together. It cannot be used as an
        # excuse for moving a future scene's premise into the current scene.
        permitted = set(necessary)
        while added := {m for n in permitted for m in inputs.entrance[n]} - permitted:
            check(added <= inputs.entrance.keys(), "private_overlap")
            permitted.update(added)
        check(set(scoped.values()) <= permitted, "wrong_scene_proof")
        for key, n in scoped.items():
            check(inputs.entrance[n] <= set(scoped.values()), "private_overlap")
            offset += 1
            yield offset, i, key, Note(内容=question(key), 适用范围=f"第{i}场")


def confirm(inputs, proposal, answers, adopting):
    """These are check items on the review, never author choices or history."""
    for index, _, key, _ in checks(inputs, proposal):
        verdict = answers.pop(index)
        if adopting:
            check(
                verdict.判定 == "已解决"
                and verdict.依据或待写位置 == key
                and inputs.aliases[key].quote in verdict.理由,
                "unproved_scene_fact",
            )


def approved_records(plan, first, last):
    if plan.chapter != 1 or not plan.entrance:
        return set()
    # chapter.results checked the exact proposal and P02 review against C08.
    return {
        plan.records[key]
        for row in plan.review.核对项
        if row.类别 == "待决项"
        and row.编号 > len(plan.questions)
        and row.判定 == "已解决"
        and (key := row.依据或待写位置) in plan.records
        and plan.records[key] in plan.entrance
        and row.原句 == question(key)
        for i in range(first, last + 1)
        if row.计划落点 == f"第{i}场"
    }
