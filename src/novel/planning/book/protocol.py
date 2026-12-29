"""Typed P01 and P02 contracts and independent, deterministic admission checks."""

from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.dispatch.outline import anchors, transferred
from novel.gateway.schema import StrictModel
from novel.planning import bounds
from novel.planning.actions import Action
from novel.planning.joint import bridge


class Volume(StrictModel):
    首章: Number
    末章: Number
    篇幅: Number = Field(description="拟议正文字数，不自动升级为硬约束。")
    起点: Text
    经历: Text
    交接: Text
    关键行动: list[Action]


class Landing(StrictModel):
    要求号: Number
    原句: Text = Field(description="本要求所附委托原句之一，逐字抄回。")
    行动: Text = Field(description="落实此要求的行动简称。禁令填无。")
    结果项: int = Field(ge=0, description="该行动中实际完成要求的结果序号，从1起。禁令填0。")
    起章: Number
    止章: Number
    准备章位: list[Number] = Field(description="后卷的责任须在前卷注明准备位置。")
    公开范围: Text = Field(description="逐字沿用记录的 disclosure，未说明不自行开放。")


class Note(StrictModel):
    适用范围: Text
    内容: Text


class Proposal(StrictModel):
    全书方向: Text
    分卷草案: list[Volume]
    要求落实表: list[Landing]
    私有安排: list[Note]
    未决项: list[Note]

    def actions(self):
        return tuple(a for v in self.分卷草案 for a in v.关键行动)


class Item(StrictModel):
    类别: Literal["要求", "行动", "待决项"]
    编号: Number
    原句: Text = Field(description="要求用委托原句，行动用行动描述，待决项用未决内容。")
    计划落点: Text = Field(description="要求和行动用行动简称，禁令用无，待决项用适用范围。")
    必要前提: list[Text]
    依据或待写位置: Text
    受影响范围: Text
    判定: Literal["成立", "缺口", "待查", "互斥", "可选", "已解决", "无效", "硬缺口"]
    理由: Text


class Scope(StrictModel):
    适用范围: Text
    受影响行动: list[Number]
    受影响要求: list[Number]
    断处: Text
    最小改处: Text
    待查事项: list[Number] = Field(description="现有开书记忆记录号。")
    互斥原话: list[Text]


class Review(StrictModel):
    核对项: list[Item]
    结论: Literal["可采用", "定点改计划", "待补证", "硬要求相互冲突"]
    处理范围: Scope


def _anchors(plan):
    return anchors(
        ((x.要求号, x.原句, x.行动) for x in plan.要求落实表),
        ((a.行动.描述, a.行动.简称) for a in plan.actions()),
        ((x.内容, x.适用范围) for x in plan.未决项),
    )


def expand_review(value, scope, turns):
    if "review_parent" not in scope:
        return value
    table = _anchors(turns[scope["source"] - 1].value)
    rows = []
    for row in value.核对项:
        key = (row.类别, row.编号)
        if key in table and row.原句 == f"引证{row.类别}{row.编号}":
            row = row.model_copy(update={"原句": table[key][0]})
        rows.append(row)
    return value.model_copy(update={"核对项": rows})


def check_review(plan, review, records):
    expected = _anchors(plan)
    received = {(x.类别, x.编号): (x.原句, x.计划落点) for x in review.核对项}
    check(len(received) == len(review.核对项) and received == expected, "incomplete_review")
    scope = review.处理范围
    check(set(scope.待查事项) <= records.keys(), "invalid_reread")
    actions = set(scope.受影响行动)
    requirements = set(scope.受影响要求)
    check(
        all(("行动", n) in expected for n in actions)
        and all(("要求", n) in expected for n in requirements),
        "unknown_affected",
    )
    defects = set()
    for x in review.核对项:
        issue = x.类别 == "待决项"
        check(issue == (x.判定 in ("可选", "已解决", "无效", "硬缺口")), "wrong_judgment")
        if x.判定 in ("硬缺口", "缺口", "互斥", "待查"):
            defects.add(x.判定)
            if x.类别 == "行动":
                check(x.编号 in actions, "unreported_action")
            if x.类别 == "要求":
                check(x.编号 in requirements, "unreported_requirement")
    if review.结论 == "可采用":
        check(
            not (defects or scope.待查事项 or scope.互斥原话 or actions or requirements),
            "incomplete_review",
        )
        return "comparison"
    if review.结论 == "待补证":
        check(scope.待查事项 and "待查" in defects, "missing_reread_anchor")
        return "read"
    if review.结论 == "硬要求相互冲突":
        lines = set(scope.互斥原话)
        check(
            len(lines) >= 2
            and "互斥" in defects
            and lines <= {expected["要求", n][0] for n in requirements},
            "missing_conflict",
        )
        return "conflict"
    check(
        defects
        and defects <= {"缺口", "硬缺口"}
        and (actions or requirements)
        and scope.最小改处 != "无",
        "unbounded_revision",
    )
    return "replan"


def _repartition(old, new, affected):
    """Trim unchanged edges. Only one block of wholly reviewed volumes may be repartitioned."""

    def same(a, b):
        if (a.首章, a.末章, len(a.关键行动)) != (b.首章, b.末章, len(b.关键行动)):
            return False
        check(a.model_copy(update={"关键行动": b.关键行动}) == b, "revision_scope")
        return True

    start = first = 0
    while start < min(len(old), len(new)) and same(old[start], new[start]):
        first += len(old[start].关键行动)
        start += 1
    left, right = len(old), len(new)
    while min(left, right) > start and same(old[left - 1], new[right - 1]):
        left -= 1
        right -= 1
    if start == left == right:
        return
    before, after = old[start:left], new[start:right]
    check(before and after and all(v.关键行动 for v in before + after), "revision_scope")
    count = sum(len(v.关键行动) for v in before)
    check(all(n in affected for n in range(first + 1, first + count + 1)), "revision_scope")


def revision(previous, review, replacement, *, future=False):
    """The model returns a whole object. Validate scope before graph and layout checks."""
    allowed = set(review.处理范围.受影响要求)
    affected = set(review.处理范围.受影响行动)
    check(
        review.结论 == "定点改计划"
        and previous != replacement
        and previous.全书方向 == replacement.全书方向
        and previous.私有安排 == replacement.私有安排
        and previous.未决项 == replacement.未决项
        and len(previous.要求落实表) == len(replacement.要求落实表),
        "revision_scope",
    )
    # Only an exact, whole-proposal relocation can cross a review boundary. Each edge
    # remains in place. No independent fact, narrative edit or altered target qualifies.
    relocated = (
        future
        and affected
        and all(
            item.编号 in affected or item.判定 == "成立"
            for item in review.核对项
            if item.类别 == "行动"
        )
        and transferred(previous.model_dump()) == replacement.model_dump()
    )
    names = set()
    for a, b in zip(previous.要求落实表, replacement.要求落实表, strict=True):
        if a.要求号 in allowed:
            check(
                (a.要求号, a.原句, a.公开范围) == (b.要求号, b.原句, b.公开范围), "revision_scope"
            )
            if a.行动 != "无":
                names.add(a.行动)
        else:
            check(a == b, "revision_scope")

    old, new = previous.actions(), replacement.actions()
    check(len(old) == len(new), "revision_scope")
    for n, (a, b) in enumerate(zip(old, new, strict=True), 1):
        check(a.行动.简称 == b.行动.简称, "revision_scope")
        check(a == b or n in affected or a.行动.简称 in names or relocated, "revision_scope")
    _repartition(previous.分卷草案, replacement.分卷草案, affected)


def coverage(plan, required, records, proof):
    rows = {x.要求号: x for x in plan.要求落实表}
    check(len(rows) == len(plan.要求落实表) and set(rows) == set(required), "incomplete_plan")
    for n, x in rows.items():
        r = records[n]
        check(
            x.原句 in {c.quote for c in proof[n]} and x.公开范围 == r.disclosure, "wrong_quotation"
        )
        check(x.起章 <= x.止章 and all(t < x.起章 for t in x.准备章位), "invalid_landing")
        if r.kind == "禁令":
            check(x.行动 == "无" and x.结果项 == 0, "ban_as_action")
        else:
            check(x.结果项 > 0 and x.行动 != "无", "missing_result")
    return rows


def _require(r, x, a):
    check(f"要求{r.id}" in a.依据 and x.结果项 <= len(a.预期结果), "wrong_assignment")
    outcome = a.预期结果[x.结果项 - 1]
    if r.action != "未说明":
        check(outcome.动作 == r.action, "wrong_operation")
    if r.subject:
        check(f"实体{r.subject}" in a.执行者 and not a.可改范围.执行者, "wrong_executor")
    elif r.name != "未说明":
        check(any(p.endswith(":" + r.name) for p in a.执行者), "unknown_executor")
    if r.target:
        check(
            f"实体{r.target}" in a.对象
            and f"实体{r.target}" in outcome.对象
            and not a.可改范围.对象,
            "wrong_object",
        )
    if r.content != "未说明" and r.content in x.原句:
        check(r.content in a.行动.描述 and r.content in outcome.完成标准, "unbound_object")
    for word in ("亲手", "亲自", "本人"):
        if word in x.原句:
            check(
                len(a.执行者) == 1 and word in a.行动.描述 and word in a.可改范围.保留边界,
                "lost_qualifier",
            )


def trial(plan, g, inputs, *, prepare=False):
    coverage(plan, (*g.requirements, *g.bans), inputs.records, inputs.proof)
    return project(plan, g, inputs.spec, prepare=prepare)


def project(plan, g, spec, *, prepare, **inputs):
    """Admission and recovery derive the same layout and placements from the approved graph."""
    records = {r.id: r for r in g.memory.records}
    volumes = plan.分卷草案
    check(volumes and plan.actions(), "empty_plan")
    end = volumes[-1].末章
    check(spec["chapters"] in (None, end) and end <= 100000, "book_extent")
    spans = []
    placements = []
    by_name = {}
    start = 1
    for v in volumes:
        check(v.首章 == start and start <= v.末章, "volume_gap")
        start = v.末章 + 1
        for a in v.关键行动:
            i = len(by_name) + 1
            by_name[a.行动.简称] = (i, v)
            spans.append(bounds.Span(i, 0, v.首章, v.末章, "卷界"))
    for x in plan.要求落实表:
        n = x.要求号
        r = records[n]
        check(x.止章 <= end, "outside_book")
        if r.kind == "禁令":
            # With no narrower date, the prohibition applies throughout.
            if r.position == "未说明":
                check((x.起章, x.止章) == (1, end), "short_ban")
            continue
        check(x.行动 in by_name, "missing_action")
        i, v = by_name[x.行动]
        check(v.首章 <= x.起章 <= x.止章 <= v.末章, "outside_volume")
        if v.首章 > 1:
            check(any(p < v.首章 for p in x.准备章位), "no_preparation")
        _require(r, x, g.actions[i])
        placements.append((n, i))
        spans.append(bounds.Span(i, 0, x.起章, x.止章, "要求落实", n))
    layout = bounds.Layout(
        tuple(v.末章 for v in volumes),
        (bounds.Interval(),) * end,
        tuple(bounds.Interval(v.篇幅, v.篇幅) for v in volumes),
        target=spec["target_chars"] or sum(v.篇幅 for v in volumes),
    )
    compute = bounds.prepare if prepare else bridge.solve
    return compute(g, layout, placements=placements, spans=spans, **inputs)
