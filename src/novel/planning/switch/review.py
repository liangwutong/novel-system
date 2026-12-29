"""N11. P02 reviews one complete revision. Only the proposed content is compared by C08."""

from collections import Counter
from typing import NamedTuple

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.planning.actions.protocol import Label
from novel.planning.book.protocol import Review, check_review
from novel.planning.comparison import Material, render_action
from novel.planning.replan import protocol
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


class _Requirement(NamedTuple):
    要求号: int
    原句: str
    行动: str


class _Check(NamedTuple):
    行动: Label


class _Plan(NamedTuple):
    要求落实表: tuple[_Requirement, ...]
    labels: tuple[Label, ...]
    未决项: tuple = ()

    def actions(self):
        return tuple(map(_Check, self.labels))


def _scope(case):
    return f"第{case.snapshot.last_chapter}章锁后局部替代"


def _changed(case, draft):
    check(not draft.pending and draft.changes, "unresolved_replan")
    check(
        protocol.validate(case, draft.answer, draft.extra) == draft.quotes,
        "changed_replan_evidence",
    )
    return tuple(
        (line, row.处置)
        for line, row in zip(case.lines, draft.answer.逐项核对, strict=True)
        if row.处置.类型 in ("替换", "撤销")
    )


def _label(line):
    return f"原版{line.version}第{line.number}项·{line.action.行动.简称}"


def _projection(case, changed):
    labels = []
    for line, op in changed:
        if isinstance(op, protocol.Cancel):
            labels.append(Label(简称="撤销" + _label(line), 描述=op.撤销理由))
        else:
            labels.append(Label(简称=_label(line), 描述=op.新行动.行动.描述))
    requirements = []
    for i, _, _, q in case.mandates:
        destinations = "、".join(
            label.简称
            for label, (line, _) in zip(labels, changed, strict=True)
            if i in line.requirements
        )
        requirements.append(_Requirement(i, q.quote, destinations or "无"))
    return _Plan(tuple(requirements), tuple(labels))


def _records(case):
    """Only refs in approved input can be requested. F01 cannot mint a reread right."""
    records = {i for i, *_ in case.mandates}
    for line in case.lines:
        a = line.action
        refs = (*a.依据, *(p.引用 for group in a.前提 for p in group))
        records.update(
            int(x[2:]) for x in refs if x.startswith(("记录", "要求")) and x[2:].isdigit()
        )
    return dict.fromkeys(sorted(records))


def blocks(case, draft, trial=None) -> tuple[Block, ...]:
    changed = _changed(case, draft)
    projected = _projection(case, changed)
    changes = draft.changes
    s = case.snapshot
    ref = RecordRef(s.book_id, "局部替代", draft.task, s.plan)

    def data(slot, payload):
        return Block(slot, canonical(payload), ref, "private")

    out = [
        data(
            "范围",
            dict(适用范围=_scope(case), 已锁至=s.last_chapter, 记忆修订=s.memory, 原案=s.plan),
        )
    ]
    for r, (_, a, z, q) in zip(projected.要求落实表, case.mandates, strict=True):
        out.extend(
            (
                data("委托", dict(要求号=r.要求号, 起章=a, 止章=z, 计划落点=r.行动)),
                Block("委托", q.quote, q, "private"),
            )
        )
    if not case.mandates:
        out.append(data("委托", []))
    out.append(
        data(
            "意图",
            dict(
                原问题=case.question,
                逐项目的=[op.目的 for _, op in changed],
                **({"叙事规模": case.scale} if case.scale else {}),
            ),
        )
    )
    for i, q in enumerate((*case.initial, *draft.extra), 1):
        chapter = q.source.local_id
        out.append(data("前态", dict(材料编号=f"M{i}", 章号=chapter, 段号=q.spans[0].paragraph)))
        out.append(Block("前态", q.quote, q, "private", cutoff=chapter))
    out.append(
        data(
            "候选",
            [
                dict(
                    行动编号=n,
                    原版=line.version,
                    原项=line.number,
                    计划落点=label.简称,
                    处置=op.model_dump(),
                )
                for n, (label, (line, op)) in enumerate(
                    zip(projected.labels, changed, strict=True), 1
                )
            ],
        )
    )
    out.append(
        data(
            "修改边界",
            dict(
                原案=[
                    dict(
                        原版=x.version,
                        原项=x.number,
                        原行动=x.action.model_dump(),
                        保留=x.key not in changes,
                    )
                    for x in case.lines
                ],
                可查记录号=list(_records(case)),
                核对="按范围照录适用范围。逐项核要求及本次行动，不得漏项。要求照录委托原句和落点，替换行动照录新描述，撤销行动照录撤销理由。落点照录含原版和原项的全称。未改部分仅作参照。查撤销的下游缺口，准备不算履行，待查只列所附可查记录号。",
            ),
        )
    )
    out.append(
        data(
            "依赖试算",
            dict(
                各项=[
                    dict(
                        原版=x.version,
                        原项=x.number,
                        原前提=x.reasons,
                        相邻依赖=x.neighbors,
                        核对章=x.deadline,
                    )
                    for x in case.lines
                ],
                联合试算=trial if trial is not None else "未提供，不据此认定可行",
            ),
        )
    )
    return tuple(out)


def validate(case, draft, answer: Review) -> bool:
    plan = _projection(case, _changed(case, draft))
    check(answer.处理范围.适用范围 == _scope(case), "wrong_review_scope")
    return check_review(plan, answer, _records(case)) == "comparison"


def material(case, draft) -> Material:
    changed = _changed(case, draft)
    actions = [(line, op.新行动) for line, op in changed if isinstance(op, protocol.Replace)]
    notes = [
        f"{_label(line)}。{op.目的}。{op.影响}"
        + (f"。撤销理由：{op.撤销理由}" if isinstance(op, protocol.Cancel) else "")
        for line, op in changed
    ]
    if not actions:
        # A cancellation creates no new event. Compare the surviving context, not the deleted action.
        actions = [(x, x.action) for x in case.lines if x.key not in draft.changes]
        check(actions, "missing_surviving_context")
        notes.insert(0, "纯撤销。以下存续行动只用于对照，不得改写。")
    # P02 knows (version, item). C08 binds one unique physical line per assessed action.
    labels = Counter(a.行动.简称 for _, a in actions)
    sequence = []
    for line, a in actions:
        if labels[a.行动.简称] > 1:
            a = a.model_copy(update={"行动": a.行动.model_copy(update={"简称": _label(line)})})
        sequence.append(a)
    content = [" ".join(s.splitlines()) for s in notes]
    content.extend(map(render_action, sequence))
    return Material(
        case.snapshot.book_id,
        case.snapshot,
        _scope(case),
        draft.task,
        fingerprint([case.key, draft.basis, draft.answer.model_dump()]),
        "\n".join(content),
        tuple(sequence),
        tuple(q.quote for _, _, _, q in case.mandates),
    )
