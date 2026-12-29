"""P07.main returns no question ID, branch, comparison, or mutable task metadata."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.memory.opening.model import UNKNOWN
from novel.planning import actions
from novel.planning.actions.evidence import same_result
from novel.planning.actions.protocol import Premise
from novel.planning.actions.routes import refines
from novel.planning.book.protocol import Note, check_review
from novel.planning.ending.protocol import duties as obligations
from novel.planning.volume.constraints import _honor, _sequence

from . import entrance


class Start(StrictModel):
    材料号: Text
    原句: Text


class Option(StrictModel):
    选择: Text
    适用条件: Text


class Later(StrictModel):
    待写项: Text
    失效前提: Text = Field(description="无失效填无。有失效或硬缺口必须上报。")
    影响: Text


class Message(StrictModel):
    来源: Text
    听者: list[Text]
    可说范围: Text = Field(
        description="消息依据是已准披露的材料原句，或本场行动向指定受众产生的某一项完整结果。"
    )


class Question(StrictModel):
    类别: Literal["写法选择", "前情疑点", "范围争议"]
    关联号: Text = Field(description="本场候选材料号中允许的行动、材料或要求别号。")
    问题: Text
    影响: Text


# A chapter may change time without a numbered story day. Keep this decision
# inside the signed stop, including for older plans without an explicit cut.
TIME_CUT = "另起时段，"


class Scene(StrictModel):
    视角: Text = Field(
        description="人物实体号须保留实体二字，如实体7，不能只写7。另可用已列拟议人物、全知或旁观。"
    )
    停点: Text = Field(
        description="简写本场结束时读者能看见的局面或未决选择。分清人物、物件所在与谁已知，不代写结尾句，不预告下一场。"
    )
    候选材料号: list[Text]
    新消息: list[Message]
    执笔待决项: list[Question]

    @property
    def time_cut(self):
        return self.停点.startswith(TIME_CUT)


class Link(Premise):
    引用: Text = Field(description="用本轮已核M号或结果:行动简称:结果项号，项号从1起。")


class ChapterAction(actions.Action):
    前提: list[list[Link]] = Field(
        description="组内全部成立，各组择一。没有前提填空列表。人物若付出重大代价或突然改主意，先看他当时知道什么，眼前省力的做法会损害什么。用可追溯的经历、牵挂、误判或本章先行结果支撑转变，别把预定结局当成动机。"
    )
    依据: list[Text] = Field(description="用本轮A、M、R号，不填上案内部编号。自拟处标拟议。")


class Proposal(StrictModel):
    起点原句: list[Start]
    当章作用: Text = Field(
        description="结合全书规模与已发生的事，说明这一章值得读者在场经历的变化、可跨过的重复及留给后续的空间。按需取舍。"
    )
    必要结果及依据: list[ChapterAction]
    可选行动: list[Option]
    后续保留事项: list[Later]
    场次与候选材料编号: list[Scene]

    def actions(self):
        return tuple(self.必要结果及依据)

    def reservations(self):
        return tuple(
            Note(内容=item.失效前提, 适用范围=f"后续保留事项{i}")
            for i, item in enumerate(self.后续保留事项, 1)
            if item.失效前提 != "无"
        )

    def questions(self):
        for i, scene in enumerate(self.场次与候选材料编号, 1):
            for j, q in enumerate(scene.执笔待决项, 1):
                yield i, j, q


def _resolve(a, inputs):
    refs = []
    for name in a.依据:
        if name in inputs.upstream:
            i = inputs.upstream[name]
            parent = inputs.position.volume.graph
            refs.extend(
                f"上案:{parent.version}:{i}:{j}"
                for j in range(1, len(parent.actions[i].预期结果) + 1)
            )
        elif name in inputs.records:
            n = inputs.records[name]
            refs.append(("要求" if name.startswith("R") else "记录") + str(n))
        else:
            check(name == "拟议", "wrong_alias")
            refs.append(name)
    check(len(refs) == len(set(refs)), "duplicate_reference")
    paths = []
    for group in a.前提:
        route = []
        for link in group:
            alias = link.引用
            if alias in inputs.records:
                n = inputs.records[alias]
                rec = inputs.archive.records[n]
                check(
                    rec.id in inputs.valid_facts or rec.id in inputs.entrance,
                    "unproved_premise",
                )
                route.append(link.model_copy(update={"引用": f"记录{n}"}))
            else:
                check(alias.startswith("结果:"), "unknown_premise")
                route.append(link)
        paths.append(route)
    return a.model_copy(update={"依据": refs, "前提": paths})


def _listener(plan, record, listeners):
    # Only a unique, evidenced name can identify an in-story recipient here.
    # P08 separately checks the actual occasion, wording and reader disclosure.
    names = {m.listener for m in plan.mentions if m.record_id == record}
    if len(names) != 1 or UNKNOWN in names:
        return
    name = names.pop()
    ids = {r.subject for r in plan.records if r.name == name and r.state != "已替代"}
    if len(ids) == 1 and None not in ids:
        check(set(listeners) - {"读者"} <= {f"实体{ids.pop()}"}, "wrong_listener")


def _scenes(inputs, p, g):
    position = {}
    records = {}
    available = inputs.records.keys() | inputs.upstream.keys()
    if inputs.cue:
        check(not inputs.final or len(p.场次与候选材料编号) == 1, "continuation_scope")
        scene = p.场次与候选材料编号[0]
        check(
            "Z1" in scene.候选材料号
            and (
                len(p.场次与候选材料编号) == 1
                or all(not part.执笔待决项 for part in p.场次与候选材料编号)
            )
            and all(q.关联号 != "Z1" for q in scene.执笔待决项)
            and all("Z1" not in part.候选材料号 for part in p.场次与候选材料编号[1:])
            and all(m.来源 != "Z1" for m in scene.新消息),
            "continuation_scope",
        )
        available.add("Z1")
    for i, scene in enumerate(p.场次与候选材料编号, 1):
        check(not scene.time_cut or bool(scene.停点[len(TIME_CUT) :].strip()), "missing_stop")
        visible = set(scene.候选材料号)
        check(
            visible and len(visible) == len(scene.候选材料号) and visible <= available,
            "unknown_material",
        )
        check(
            g.entities.get(scene.视角) == "人物" or scene.视角 in ("全知", "旁观"),
            "unknown_viewpoint",
        )
        records[i] = {inputs.records[k] for k in visible.intersection(inputs.records)}
        for alias in visible.intersection(inputs.upstream):
            check(alias not in position, "duplicate_execution")
            position[alias] = i
        for msg in scene.新消息:
            check(
                msg.来源 in visible
                and msg.听者
                and all(g.entities.get(t) in ("人物", "势力") or t == "读者" for t in msg.听者),
                "message_scope",
            )
            if msg.来源 in inputs.records:
                r = inputs.archive.records[inputs.records[msg.来源]]
                check(
                    r.id in inputs.valid_facts
                    and r.access == "限场"
                    and r.visible_at is not None
                    and r.visible_at <= inputs.position.chapter
                    and msg.可说范围 == inputs.aliases[msg.来源].quote,
                    "unreleased_message",
                )
                _listener(inputs.archive.plan, r.id, msg.听者)
            else:
                action = inputs.position.volume.graph.actions[inputs.upstream[msg.来源]]
                check(
                    any(
                        msg.可说范围 == r.完成标准 and set(msg.听者) - {"读者"} <= set(r.受众)
                        for r in action.预期结果
                    ),
                    "unproved_message",
                )
        for q in scene.执笔待决项:
            check(q.关联号 in visible, "question_scope")
            if q.类别 == "写法选择":
                check(q.关联号 in inputs.upstream, "missing_choice")
                action = g.actions[int(q.关联号[1:])]
                check(
                    action.可改范围.办法 and action.可改范围.可变处 not in ("无", "未说明"),
                    "fixed_action",
                )
            elif q.类别 == "前情疑点":
                check(
                    q.关联号 in inputs.records and inputs.records[q.关联号] in inputs.valid_facts,
                    "missing_anchor",
                )
    if text := inputs.archive.spec.get("viewpoint"):
        from novel.book.viewpoint import parse

        parse(text).check_chapter(
            tuple(scene.视角 for scene in p.场次与候选材料编号),
            inputs.archive.records.values(),
            previous=inputs.cue.viewpoint if inputs.cue else None,
        )
    check(position.keys() == inputs.upstream.keys(), "unplaced_action")
    steps = {i: (position[a], i) for i, a in enumerate(inputs.upstream, 1)}
    return steps, {i: records[scene] for i, (scene, _) in steps.items()}


def build(c, inputs, p, version):
    check(
        p.场次与候选材料编号 and tuple((s.材料号, s.原句) for s in p.起点原句) == inputs.start,
        "wrong_chapter_start",
    )
    upper = inputs.position.volume.graph
    check(len(p.actions()) == len(inputs.upstream), "missing_action")
    seq = tuple(_resolve(inputs.cue.remaining(a) if inputs.cue else a, inputs) for a in p.actions())
    g = actions.build(
        c, inputs.snapshot, version, seq, parents=(upper.version,), near=range(1, len(seq) + 1)
    )
    steps, scene_records = _scenes(inputs, p, g)
    if inputs.entrance:
        tuple(entrance.checks(inputs, p))
        for a, parent in zip(seq, inputs.position.actions, strict=True):
            allowed = {d.引用 for group in parent.前提 for d in group}
            check(
                all(
                    d.引用 in allowed
                    for group in a.前提
                    for d in group
                    if d.引用 in {f"记录{n}" for n in inputs.entrance}
                ),
                "unproved_premise",
            )
    local_index = {v: i for i, v in enumerate(inputs.upstream.values(), 1)}
    where = {i: (inputs.position.chapter, steps[i]) for i in g.actions}
    joint = _sequence(g, where, scene_records=scene_records)
    rows = tuple(x for x in inputs.rows if x.要求号 in inputs.position.requirements)
    for i, (alias, index) in enumerate(inputs.upstream.items(), 1):
        a = g.actions[i]
        check(
            [ref for ref in p.actions()[i - 1].依据 if ref in inputs.upstream] == [alias],
            "wrong_action_alias",
        )
        _honor(upper, index, a, rows, inputs.archive.records)
        approved = upper.actions[index]
        check(approved.行动.简称 == a.行动.简称, "lowered_result")
        required = {f"要求{n}" for n in inputs.position.requirements}
        check(
            required.intersection(approved.依据) == required.intersection(a.依据),
            "changed_assignment",
        )
        check(
            not any(f"要求{n}" in a.依据 for n in inputs.position.preparations), "prep_as_delivery"
        )
        if index in upper.deadlines:
            check(i in g.deadlines and g.deadlines[i] <= upper.deadlines[index], "relaxed_deadline")
        if index in upper.before and upper.before[index] in local_index:
            check(steps[i] < steps[local_index[upper.before[index]]], "reversed_action")
        # Normalize aliases first. The inherited disjunction may narrow, never widen.
        parent = inputs.cue.remaining(approved) if inputs.cue else approved
        inherited = [[(t.引用, t.条件) for t in group] for group in parent.前提]
        local = [[(t.引用, t.条件) for t in group] for group in a.前提]
        check(refines(inherited, local), "lost_precondition")
    check(not joint, "pending_joint")
    if inputs.final:
        check(obligations(seq) == inputs.closing.duties, "wrong_terminal_duty")
    return g


@dataclass(frozen=True)
class ReviewPlan:
    proposal: Proposal
    要求落实表: tuple
    未决项: tuple

    def actions(self):
        return self.proposal.actions()


def review_plan(inputs, p):
    return ReviewPlan(
        p,
        inputs.rows,
        tuple(Note(内容=q.问题, 适用范围=f"第{i}场") for i, _, q in p.questions())
        + tuple(note for _, _, _, note in entrance.checks(inputs, p))
        + p.reservations(),
    )


def _reservation_evidence(row, outcomes):
    # A cited earlier action cannot cancel a later result in this very chapter.
    if any(
        same_result(line.strip().rstrip("。"), row.原句.strip().rstrip("。"))
        for group in outcomes.values()
        for line in group
    ):
        return False
    return row.判定 == "已解决" and any(
        line in row.理由 and row.理由.replace(line, "").strip(" ，。：“”「」")
        for line in outcomes.get(row.依据或待写位置, ())
    )


def assess_review(inputs, p, review):
    plan = review_plan(inputs, p)
    check(review.处理范围.适用范围 == f"第{inputs.position.chapter}章", "wrong_review_scope")
    result = check_review(
        plan, review, {n: inputs.archive.records[n] for n in inputs.records.values()}
    )
    answers = {x.编号: x for x in review.核对项 if x.类别 == "待决项"}
    # Preserve the planner's warnings in the proposal. A future contingency
    # needs its own finding against the actual chapter brief, never a writer choice.
    warnings = p.reservations()
    if warnings:
        outcomes = {
            f"A{i}": tuple(r.完成标准 for r in a.预期结果) for i, a in enumerate(p.actions(), 1)
        }
        for index in range(len(plan.未决项) - len(warnings) + 1, len(plan.未决项) + 1):
            row = answers.pop(index)
            if result == "comparison":
                check(
                    _reservation_evidence(row, outcomes),
                    "unproved_reservation",
                )
    entrance.confirm(inputs, p, answers, result == "comparison")
    for alias, (i, _, _) in enumerate(p.questions(), 1):
        item = answers[alias]
        if item.判定 == "已解决":
            evidence = item.依据或待写位置
            check(
                evidence in p.场次与候选材料编号[i - 1].候选材料号
                and evidence in inputs.aliases
                and inputs.aliases[evidence].quote in item.理由,
                "missing_resolution",
            )
        elif item.判定 == "无效":
            check(item.理由 not in ("无", "未说明"), "missing_exclusion")
    return result, answers
