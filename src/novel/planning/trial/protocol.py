"""J06. Only named trial variants and branch-local aliases cross P02's boundary."""

from dataclasses import replace
from typing import Literal

from pydantic import Field

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema, StrictModel
from novel.planning import chapter, expand
from novel.planning.book.ledger import summary
from novel.planning.chapter.protocol import assess_review
from novel.planning.expand.verify import stop_scene
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.prompts.routes import independent

KEY = RoundKey("P02", "pair", 2)


class Review(StrictModel):
    分支别号: Literal["甲", "乙"]
    核验结果: chapter.Review


class Pair(StrictModel):
    条目: list[Review] = Field(min_length=2, max_length=2)


def expand_job(flow, vote, task, *, stop=None):
    p, i, base = flow.plan, flow.inputs, flow.original
    scenes = base.场次与候选材料编号
    view = scenes[0].视角
    if stop is None:
        stop = vote.stop if flow.pair else scenes[-1].停点
    last = stop_scene(scenes, stop)
    prefix = last < len(scenes)
    aliases = {k for s in scenes for k in s.候选材料号}
    aliases.update(k for k, _ in i.start)
    aliases.update(k for a in base.actions() for k in a.依据)
    aliases.update(x.引用 for a in base.actions() for terms in a.前提 for x in terms)
    check(all(s.视角 == view for s in scenes[:last]), "trial_viewpoint")
    check(not flow.pair or (vote.stop == stop and view == flow.pair.original.视角), "trial_stop")
    names = {k: v.quote for k, v in i.aliases.items() if k in aliases}
    if i.cue:
        names["Z1"] = i.cue.pin.quote
    focus = flow.common.focus if flow.pair else None
    actors = {who for a in base.actions() for who in a.执行者}
    editable = []
    for n, a in enumerate(base.actions(), 1):
        change = a.可改范围
        if (focus is None or focus in a.依据) and (change.执行者 or change.办法 or change.对象):
            editable.append(f"A{n}")
    editable.extend(f"S{n}" for n, s in enumerate(scenes, 1) if not focus or focus in s.候选材料号)
    editable.extend(f"O{n}" for n in range(1, len(base.可选行动) + 1))
    editable.extend(("+场次", "+可选行动"))
    request = Request(
        flow.b,
        "planning",
        task,
        f"试写展开{task}",
        i.snapshot,
        dict(basis=flow.basis, prefix=stop) if prefix else dict(basis=flow.basis),
        parent=i.parent,
    )
    sections = list(chapter.blocks(i, dict(mode="trial"), (), task))
    if prefix:
        sections.append(
            Block(
                "修改范围",
                f"只试写从本章起点至「{stop}」的部分。两案仍须保留完整章计划，停点后的各场保留原停点、视角和责任，必要结果不可跨过共同停点移位。",
                flow.ref,
                "private",
            )
        )
    if flow.pair:
        left, right = flow.pair.original, flow.pair.alternative
        actors.update(who for step in right.行动序列 for who in step.执行者)
        directions = {
            k: d.model_dump(exclude={"后续影响", "不确定事项"})
            for k, d in (("甲", left), ("乙", right))
        }
        source = RecordRef(flow.b, "双案任务", task, 1)
        sections.append(
            Block(
                "修改范围",
                canonical(
                    dict(
                        同题两支=directions,
                        保留=vote.keep,
                        限制="两支共用本书依据。禁止单边补读、加料或引用另一支。",
                    )
                ),
                source,
                "private",
            )
        )
    common = expand.Common(
        request,
        i.position.chapter,
        1,
        ("甲", "乙"),
        i.start,
        stop,
        view,
        tuple(names.items()),
        tuple(sorted(actors)),
        tuple(editable),
        base,
    )
    return expand.TrialRun(
        p.gateway,
        common,
        p.receivers["P07"],
        sections,
        profile=p.profiles.get(("P07", "trial"), p.profiles.get("P07")),
    )


def review_job(flow, task, drafts):
    p, i = flow.plan, flow.inputs
    check(
        independent(KEY, p.receivers["P07"].provider, p.receivers["P02"].provider),
        "dependent_review",
    )
    req = Request(
        flow.b,
        "planning",
        task,
        f"分案核验{task}",
        i.snapshot,
        dict(basis=flow.basis, pair=[x.digest for x in drafts]),
        parent=i.parent,
    )
    sections = []
    for d in drafts:
        source = RecordRef(flow.b, "试写分支", task, d.graph.version)
        turn = chapter.ledger.Turn(
            {}, d.proposal, dict(trial=summary(d.trial)), d.digest, d.graph.version
        )
        scope = dict(
            mode="chapter",
            source=1,
            chapter_index=bool(d.inputs.entrance or d.proposal.reservations()),
        )
        items = chapter.blocks(d.inputs, scope, (turn,), task)
        for b in items:
            if b.slot in ("候选", "待决项核验别号", "修改边界", "依赖试算"):
                heading = f"分支别号 {d.alias}"
                if b.slot == "修改边界":
                    heading += (
                        f"\n分卷结果与本支落点（A行动序号:结果项号）{canonical(d.responsibility)}"
                    )
                sections.append(replace(b, text=f"{heading}\n{b.text}", source=source))
            elif d is drafts[0]:
                sections.append(b)
    sections.append(
        Block(
            "范围",
            "各支只用本支场次、行动和核验别号。依据或待写位置填本支材料号、记录号、行动号或第N场、章。不要交内部编号。",
            flow.ref,
            "private",
        )
    )
    profile = p.profiles.get(("P02", "pair"), p.profiles.get("P02"))
    return Job(
        req,
        ReplySchema(KEY, Pair, route=p.gateway.route_for(KEY, profile)),
        tuple(sections),
        p.receivers["P02"],
        "planning",
        "双案核验",
        i.snapshot.last_chapter,
        0,
        profile=profile,
        chapter=i.position.chapter,
        budget=p.budget,
        optional=True,
    )


def assess(drafts, value):
    replies = {item.分支别号: item.核验结果 for item in value.条目}
    check(replies.keys() == {x.alias for x in drafts}, "wrong_branches")
    answers = {}
    for d in drafts:
        review = replies[d.alias]
        outcome, items = assess_review(d.inputs, d.proposal, review)
        valid = {"第" + str(d.inputs.position.chapter) + "章"}
        valid.update(f"第{j}场" for j in range(1, len(d.proposal.场次与候选材料编号) + 1))
        valid.update(d.origins)
        valid.update(f"记录{n}" for k, n in d.inputs.records.items() if k in d.origins)
        check(all(r.依据或待写位置 in valid for r in review.核对项), "wrong_branch_evidence")
        answers[d.alias] = (outcome, review, items)
    return answers
