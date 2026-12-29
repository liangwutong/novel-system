"""V02 comparison agenda. Number checked facts separately from proposals and changes."""

from collections import defaultdict
from dataclasses import dataclass

from novel.core.material import Citation, Domain
from novel.core.material.model import check
from novel.memory.transfer import UNPROVED_PERMISSION
from novel.planning.actions.terms import bound_result
from novel.prompts.compile.model import canonical


@dataclass(frozen=True, slots=True)
class Issue:
    id: int
    kind: str
    text: str
    basis: tuple[int, ...]
    premises: tuple[int, ...]
    coverage: tuple[int, ...]
    changes: tuple[int, ...] = ()
    required: bool = True
    missing: bool = False
    locked: bool = False
    question: str | None = None
    target: str | None = None
    outcome: object | None = None
    boundary: str = ""


def risk(plan, records, view):
    """The first chapter has no earlier reader exposure. An opening permission proves none."""
    if plan.permit:
        return True
    for scene in plan.proposal.场次与候选材料编号:
        for notice in scene.新消息:
            n = plan.records.get(notice.来源)
            if n is not None and (records[n].visible_at != 0 or records[n].access != "限场"):
                return True
    for n in plan.position.requirements:
        r = records[n]
        if (
            (r.position != "未说明" and (r.chapter is None or r.chapter != plan.chapter))
            or r.activation not in ("无", "无条件", "未说明")
            or r.story not in ("未说明", "开篇前", "开篇")
            and r.day is None
            or n in view.obligations
            and view.balance(n) > 0
        ):
            return True
    return False


def _scenes(aggregate, proposal, groups, assignments, add):
    for g, instruction in zip(groups, assignments, strict=True):
        scope = tuple(
            i for i, s in enumerate(aggregate.coverage, 1) if g.first <= s.paragraph <= g.last
        )
        scenes = proposal.场次与候选材料编号[g.unit.first - 1 : g.unit.last]
        facts = [
            dict(类别=k, 内容=q.quote if isinstance(q, Citation) else q.text) for k, q in g.facts
        ]
        add(
            "边界",
            "逐场核实发任务、进入前态和停点。前场临时记录须回读对应原段。",
            dict(
                实发任务=instruction,
                实发前态=facts,
                作用=proposal.当章作用,
                停点=[s.停点 for s in scenes],
                可选=[x.model_dump() for x in proposal.可选行动],
            ),
            affected=scope,
        )
        add(
            "披露",
            "按当场视角核听者、传达和实际所知，读者所见不代替角色感知。",
            dict(
                视角=g.viewpoint,
                时点=g.moment or "未明",
                新消息=[x.model_dump() for s in scenes for x in s.新消息],
            ),
            affected=scope,
        )

    # Collect evidence by the spelling in the manuscript. Shared names are not merged identities.
    people = defaultdict(list)
    for i, row in enumerate(aggregate.changes, 1):
        e = row.item
        roles = defaultdict(list)
        roles[e.主体].append("主体")
        for x in e.感知者:
            roles[x.原称].append("感知者")
        for name in getattr(e.附项, "听者", ()):
            roles[name].append("听者")
        if e.种类 == "物件":
            roles[e.附项.交出方].append("交出方")
            roles[e.附项.接收方].append("接收方")
        for name, roles_for_event in roles.items():
            if name not in ("待证", "未说明"):
                people[name].append(
                    dict(变化=i, 段=row.source.spans[-1].paragraph, 角色=roles_for_event)
                )
    if not people:
        add("出入", "回读各场出入和听闻。", "未提取到明确参与者，核对是否漏提。")
    for name, entries in people.items():
        add(
            "出入",
            "按原文核同名所指、出入场和完成程度。听者不一定听全，接收方不一定已接收。",
            dict(原称=name, 线索=entries),
        )


def agenda(
    aggregate, plan, view, records, aliases, permit, questions, assignment, groups=(), *, selected
):
    coverage = tuple(range(1, len(aggregate.coverage) + 1))
    proposal = plan.proposal
    basis = {}
    premises = {}
    issues = []

    def add(
        kind,
        text,
        proof,
        *,
        changes=(),
        refs=(),
        missing=False,
        question=None,
        citations=(),
        target=None,
        outcome=None,
        boundary="",
        affected=coverage,
    ):
        if citations:
            affected = tuple(
                i
                for i, span in enumerate(aggregate.coverage, 1)
                if any(
                    p.paragraph == span.paragraph and span.start < p.end and p.start < span.end
                    for q in citations
                    for p in q.spans
                )
            )
            check(affected, "wrong_issue_coverage")
        n = len(basis) + 1
        basis[n] = proof if isinstance(proof, str) else canonical(proof)
        issues.append(
            Issue(
                len(issues) + 1,
                kind,
                text,
                (n,),
                refs,
                affected,
                changes,
                missing=missing,
                question=question,
                target=target,
                outcome=outcome,
                boundary=boundary,
            )
        )

    add(
        "提取",
        "逐段核正文与变化，含无变化区间、否定、转述、遗漏及误提。区分已知与待证，核对事件发生、记录和转述的先后，不把人物误认直接定为矛盾。",
        "核准对象为本稿，计划不证明发生。分清起意、尝试和结果，追到停点处的最后动作。"
        "若选择依赖某笔钱、物件或权利，按原段核谁有权处置、扣除后实得多少、还能不能照原打算办事。"
        "遇到弃利或改口，回查人物当时可知的诱因。多走一步断了退路，或对方只肯改一件事，各有什么根据？"
        "若只靠临时改规则或事后补说才成立，定位原段。允许误判、冲动和有依据的留白。",
    )
    if plan.chapter == 1:
        add("接续", "核开篇前态、时间、接缝和行动因果。", dict(起点=plan.start, 已锁至=0))
    else:
        add(
            "接续",
            "核前章最后可见状态是否延续，物件、位置有变化须能从动作或时间推知。分清亲见、转述和揣测，限知视角不可直接断言别人心事。核对本场停点是否真正抵达，开篇依据只证明当时状态。",
            dict(起点=plan.start, 已锁至=plan.chapter - 1),
        )
    if groups:
        _scenes(aggregate, proposal, groups, assignment, add)
    else:
        add(
            "出入",
            "按人查出入、所闻范围和离场后信息来源。",
            "依原段辨明在场、途径、旁观与叙述者判断。",
        )
        scenes = proposal.场次与候选材料编号
        add(
            "边界",
            "核实际推进与停点，未授权的新设定、能力和规则另报。",
            dict(
                实发任务=assignment,
                作用=proposal.当章作用,
                停点=[s.停点 for s in scenes],
                可选=[x.model_dump() for x in proposal.可选行动],
            ),
        )
        add(
            "披露",
            "区分角色知情、叙述可说与读者可推知。若首次重大披露，明确报告。",
            dict(
                视角=[s.视角 for s in scenes],
                新消息=[x.model_dump() for s in scenes for x in s.新消息],
            ),
        )
    add(
        "许可",
        "核有无越权收束，获准终章须逐项落实。",
        dict(已准终章=bool(permit), 义务=permit.duties if permit else ()),
    )

    position = plan.position
    limits = {x.要求号: x for x in position.volume.book.proposal.要求落实表}
    for n in dict.fromkeys((*position.requirements, *position.bans, *position.preparations)):
        r = records[n]
        x = limits[n]
        role = "禁令" if n in position.bans else "到期" if n in position.requirements else "准备"
        detail = dict(
            类别=role,
            委托=aliases[n],
            章位原话=r.position,
            故事时点=r.story,
            条件=r.activation,
            计划窗口=[x.起章, x.止章],
            当前章=plan.chapter,
            公开范围=x.公开范围,
        )
        if n in view.obligations:
            obligation = view.obligations[n]
            detail.update(
                应交=obligation.quantity,
                版别=obligation.edition,
                交方=obligation.giver,
                收方=obligation.recipient,
                尚欠=view.balance(n),
                见证=obligation.witnesses,
            )
            add(
                "交接",
                "查遍责任章，核期限、双方、同一物件及份数。承诺与交出均不代替接收。",
                detail,
                missing=view.balance(n) > 0,
                target=f"委托{n}",
            )
        else:
            add(
                "期限",
                "按用户原话、条件和最迟位置核责任。未自动分类不代表事实缺失。",
                detail,
                target=f"委托{n}",
            )

    for a, action in enumerate(proposal.必要结果及依据, 1):
        refs = []
        for j, group in enumerate(action.前提, 1):
            i = len(premises) + 1
            premises[i] = canonical(
                dict(
                    行动=action.行动.简称,
                    须同时成立=[x.model_dump() for x in group],
                    本场采用=selected.get(a) == j,
                )
            )
            refs.append(i)
        if refs:
            add(
                "前提",
                "核本场采用的整组前提在使用时是否都成立。只可用实发原据和先行结果的实证，"
                "不可拼接替代路线。前章已核项回查收据。区分当时不成立与事后失效。",
                action.行动.描述,
                refs=tuple(refs),
            )
        for j, result in enumerate(action.预期结果, 1):
            result = bound_result(action, result)
            add(
                "结果",
                "按原文核行动、对象、场合及实际后果。逐项核保留边界，特别是公开与私下、亲手与代办、亲眼见证与事后转告。引出现场人物的感知、反应或后果等实证，不能凭计划、地点名称或结果标签推定。缺少必要条件时补查或返修。行为及后果能证明的，勿要求正文复述标准。逐项区分原句中的实际执行者、所指对象、行为与状态。本人履行、他人代办和听闻不能互代。若要求本身是获知、承诺或表态，核相应层次。指出足以共同作证的各句和对应变化号。若提取的结果未准确表达已证实的原意，在变化项更正记录并保留逐字引证；有歧义补查，未落实则返修。不得把相反结果、转述或意向当作达成。",
                dict(
                    行动=action.行动.model_dump(),
                    执行者=action.执行者,
                    预期=result.model_dump(),
                    最迟=action.最迟核对处,
                    可改=action.可改范围.model_dump(),
                ),
                refs=tuple(refs),
                target=f"行动{a}结果{j}",
                outcome=result,
                boundary=action.可改范围.保留边界,
            )
    for x in proposal.后续保留事项:
        i = len(premises) + 1
        premises[i] = canonical(x.model_dump())
        instruction = "核后文依赖是否受本稿影响。"
        if x.失效前提 != "无":
            instruction += (
                "此处“失效前提”记录规划时的未来风险，不能据此推定已经发生。"
                "只按本轮实发的本稿原句核到章末。只有正文中的实际变化已使待写项的依赖失效，"
                "才逐字引证并把本项前提号列入失效前提。仅有可能性时留空，证据不清则补查。"
            )
        add("前提", instruction, x.待写项, refs=(i,))

    numbers = {}
    for i, row in enumerate(aggregate.changes, 1):
        numbers[row.key] = i
        add(
            "变化",
            "核所指、时序、行为程度及结果，误提只更正记录。",
            f"第{i}项{row.item.种类}变化与原段。",
            changes=(i,),
            citations=row.citations + row.requirements,
        )
    for point, reason in view.unresolved:
        if point[0] != plan.chapter:
            continue
        check(point[1:] in numbers, "unknown_event")
        n = numbers[point[1:]]
        row = aggregate.changes[n - 1]
        add(
            "争议",
            "核实证据缺口，不能从待证记录推定成功。",
            reason,
            missing=reason == UNPROVED_PERMISSION,
            changes=(n,),
            citations=row.citations + row.requirements,
        )
    for kind, items in (("待辨", aggregate.doubts), ("未完", aggregate.unfinished)):
        for row in items:
            add(kind, "核清所指、在场者及交接进度，未完成不能算已完成。", row.item.model_dump())

    seen = set()
    for q in questions:
        check(q.id not in seen and q.citations, "wrong_overlap")
        seen.add(q.id)
        ranges = []
        prior = []
        for citation in q.citations:
            if citation.source.domain is Domain.FINAL:
                prior.append(
                    dict(
                        章=citation.source.local_id,
                        段=citation.spans[0].paragraph,
                        原句=citation.quote,
                    )
                )
                continue
            aggregate.candidate.version.verify(citation)
            ranges.append([(s.paragraph, s.start, s.end) for s in citation.spans])
        check(ranges, "wrong_overlap")
        support = dict(疑点=q.reason, 本稿段起止=ranges)
        if prior:
            support["定稿原句"] = prior
        add(
            "重合",
            "复核叙述作用、重复区间、视角和新反应。",
            support,
            question=q.id,
            citations=q.citations,
        )
    return tuple(issues), basis, premises
