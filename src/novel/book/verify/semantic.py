"""Whole-commission reading, then source-bound checks of the actual opening projection."""

from dataclasses import replace
from typing import Literal

from novel.book.extract.protocol import Number, Text
from novel.core.material import RecordRef
from novel.gateway.schema import StrictModel
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .protocol import Independent, misplaced


# Each row cites its immutable candidate (including every quoted occurrence).
# A new public grant or a change to numeric/identity relations needs its own review.
class Judgment(StrictModel):
    候选号: Number
    来源段号: Number
    类别: Literal["设定", "前史", "开场", "未来硬要求", "禁令", "偏好", "可选办法", "明确留白"]
    主体: Text
    动作: Text
    内容: Text
    否定: Literal["是", "否", "未说明"]
    说者: Text
    性质: Literal["叙述", "人物说法", "假想", "例子", "要求", "未说明"]
    条件: Text
    故事时间: Text
    知情者: Text
    理由: Text


class Projection(StrictModel):
    逐项核对: list[Judgment]
    结论: Literal["可发布", "材料不足", "委托相互冲突"]
    范围: list[Number]
    待补原句: list[Number]


def schema(scope):
    return Independent if scope["mode"] == "independent" else Projection


_CONTEXT = (
    "通读完整原委托，以指定开篇的那一刻为基准。先辨真实世界、经历层次和重复经历的轮次，再判断谁做了什么。"
    "按世界内实际发生、叙述次序、何人何时相信或获知、读者何时才知道分别理解。过往真相可在以后才揭示，"
    "主角最初以为的情况不能直接当成客观设定。分辨转述者、收信人、消息中的当事人及其立场。"
    "叙述使用过去式、预先给出结局都不能证明开篇已发生。时间不明保留原话，不假定临近的修饰语指向谁。"
)
_CHECK = (
    "本轮是正式登记前的字段对照，按本轮结构交付。逐项核对只按指定候选号，每号一行，来源段号填所列原段，"
    "原句由程序从该号已有证据绑定，无需抄写。范围列本批责任段号。正确字段照留，错误字段直接交核正后的值，理由简短。"
    "把字段连读为‘主体在故事时间做了动作，涉及内容’。程序会按主体登记行动人，不能笼统填参与者。"
    "主语省略按全篇辨识。仅共同做同一动作才合列，受事、子女、被告知人勿并入动作者。说者是谁说，主体是谁做。"
    "转述事件可写成某人讲述、内容保留完整消息；被讲到的人没有因此讲述。知情者只列届时有证据知道的人，不推定相信。"
    "否定只修饰本行动，发现、听说某个否定命题时将否定留在内容。不能把被迫或双重否定写成行动未发生。"
    "同一句有多个行为而本项不能安全拆成一个动作时，以关键动作为主，其余因果和各自动受方用连续自然语言保存在内容里。"
    "前史会直接登记为开篇前已发生，设定、开场会成为已核事实。只在该时线已成立才如此填。"
    "从指定起笔点之后要写的事、届时才发生的透露、发现与转折，归未来硬要求、性质要求，即便大纲未用命令语气。"
    "这只代表将来必须写到，不代表现在已经做过。过去已存在的隐情与今后揭露动作分清。人物说法不能当作客观真相。"
    "标题、写法和结构要求不可虚构为世界内历史。保留全部原条件、否定范围与创作留白，禁止增加约束、猜测未给出的精确时间、"
    "偷换身份或填入后文才确定的所指。没有信息填未说明。未来项的知情者填未说明，人物何时得知写入内容。"
    "所有问题均可按原文校正才报可发布。确有影响剧情且无法解开的矛盾或缺失才退回。"
)


def materials(book, scope, state, inputs):
    ref = RecordRef(book, "委托", 1, 1)
    for p in scope["full"]:
        row = inputs.rows[p]
        yield Block("委托原段", f"段号{p} 材料{row.file}", ref)
        yield Block("委托原段", row.citation.quote, row.citation)
    if scope["mode"] == "independent":
        yield Block(
            "范围",
            _CONTEXT
            + "独读，不看候选。每个非空原段各交一条必要含义，写清这段相对开篇的先后、角色和留白。范围"
            + canonical(scope["full"]),
            ref,
        )
        return
    if scope.get("blind"):
        anchors = []
        for n in scope["ids"]:
            item = state.candidates[n].item
            quotes = item.段号与原句
            act = item.原称与内容.动作
            anchors.append(
                dict(
                    候选号=n,
                    原证=[(p.段号, p.原句) for p in quotes],
                    定位词=act if any(act in p.原句 for p in quotes) else "原句中心事件",
                )
            )
        yield Block("候选与归并", canonical(anchors), ref)
        yield Block("独读记录", "独立重提时遮蔽既有解读，只按完整原委托与原证重建。", ref)
        yield Block("待核项", canonical(scope["ids"]), ref)
        yield Block(
            "范围",
            _CONTEXT
            + "独立重建这些原句所指的事实，没有旧答案。每个候选号一行，来源段号取所列原证，范围只列下列责任段。"
            "先检查后文是否明确否定早先的世界解释；此时原称是认知者，动作填采信，内容填早先相信的命题，性质叙述。"
            "每条只表达证据支持的最小事实。并列只保留并列，严禁补因果。时点只写这句原话中的时间词，"
            "没有时间词填未说明，不加人物姓名，不补后文相对时间。时间状语未指明修饰对象就原样保留，不作归属推断。"
            "前史只包括开场前已完成的事实。持续到后续的状态只登记当时已经成立的部分和范围，不提前结算时长。"
            "开篇后大纲指定的进展属于未来硬要求，知情者填未说明。未说明的说者、条件也填未说明。"
            "区分表面关系和真实动机。所有叙述字段包括内容都不能推测、补因果或增加约束。"
            "理由写原段依据，能独立重建则结论可发布，否则指出缺失。责任段号"
            + canonical(scope["paragraphs"]),
            ref,
        )
        return
    data = []
    for n in scope["ids"]:
        item = state.candidates[n].item
        data.append(dict(候选号=n, **item.model_dump(exclude={"局部序号"})))
    yield Block("候选与归并", canonical(data), ref)
    yield Block("独读记录", canonical([state.readings[p].model_dump() for p in scope["full"]]), ref)
    yield Block("待核项", canonical(scope["ids"]), ref)
    instruction = _CONTEXT + _CHECK
    if scope.get("challenge"):
        instruction += (
            "这是跨段冲突复查。先从结尾往前读，逐项找出会推翻或限制前文表面意思的后文证据，再决定是否改动。"
            "角色原以为的经历若已被推翻，按当时的认知登记，主体写认知者，动作写采信，性质为叙述，内容保留当时相信的命题，"
            "不把命题当成事实，也不把后来才获知的解释交给当时的人。把消息实际传达与消息中的说法分开。"
            "对省略主语的时间状语，若原文无法排除其他合理读法，保留原词并标注所指未定，不替作者补足。"
            "区分一起出现、先后发生、明确因果。原文只给相邻画面时不得自行补出因果，不因时长相同认定是同段时间，"
            "不要把需要经历的时间全部算作已经度过。核对提示、转述是否在开篇时已经传达。"
            "逐项用原段号和简短证据解释，保留有依据的原判。"
        )
    yield Block("范围", instruction + "责任段号" + canonical(scope["paragraphs"]), ref)


def _projection(item, row):
    """A passage with several predicates cannot authorize a synthetic joint actor."""
    if row.类别 == "未来硬要求":
        return row.model_copy(update={"知情者": "未说明"})
    if (
        row.类别 in ("前史", "开场", "设定")
        and any(mark in row.动作 for mark in ("，", "；", "、"))
        and not any(row.主体 in p.原句 for p in item.段号与原句)
    ):
        # Retain the source as a whole for the planner, without minting an
        # event, identity, clock or knowledge edge from an ambiguous list.
        return row.model_copy(
            update=dict(
                主体="未说明",
                动作="未说明",
                性质="未说明",
                说者="未说明",
                知情者="未说明",
                故事时间="未说明",
                条件="未说明",
                否定="未说明",
                内容="\n".join(p.原句 for p in item.段号与原句),
            )
        )
    return row


def updated(item, row):
    row = _projection(item, row)
    before = item.原称与内容
    body = before.model_copy(
        update=dict(
            原称=row.主体,
            动作=row.动作,
            内容=row.内容,
            否定=row.否定,
            说者=row.说者,
            条件=row.条件,
            性质=row.性质,
        )
    )
    changed = (
        body != before
        or item.类别 != row.类别
        or row.故事时间 != item.适用时点或章位.故事时间
        or row.知情者 != item.谁知情与何时能公开.知情者
    )
    if not changed:
        return item
    # The check can narrow disclosure, never authorise it.
    visibility = item.谁知情与何时能公开.model_copy(
        update=dict(知情者=row.知情者, 公开时点="未说明")
    )
    clock = item.适用时点或章位.model_copy(update=dict(故事时间=row.故事时间))
    return item.model_copy(
        update=dict(
            类别=row.类别, 原称与内容=body, 适用时点或章位=clock, 谁知情与何时能公开=visibility
        )
    )


def assess(scope, state, value):
    if scope["mode"] == "independent":
        return {} if sorted(v.段号 for v in value.独读) == scope["full"] else None
    if (
        sorted(value.范围) != scope["paragraphs"]
        or sorted(v.候选号 for v in value.逐项核对) != scope["ids"]
    ):
        return None
    if value.结论 != "可发布" or value.待补原句:
        return dict(paused=scope["paragraphs"])
    changed = []
    for row in value.逐项核对:
        n = row.候选号
        src = state.candidates[n].item
        new = updated(src, row)
        if row.来源段号 not in {p.段号 for p in src.段号与原句}:
            return None
        if new == src:
            continue
        if src.类别 in {"禁令", "未来硬要求"} and new.类别 != src.类别:
            return None
        if any(misplaced(new, p.原句) for p in src.段号与原句):
            return None
        if src.关联事项 and (row.主体, row.动作) != (src.原称与内容.原称, src.原称与内容.动作):
            return None
        changed.append(n)
    return dict(changed=changed)


def apply(state, scope, value, data):
    if scope["mode"] == "independent":
        state.readings.update((r.段号, r) for r in value.独读)
    elif data.get("paused"):
        state.paused.update(data["paused"])
        return
    else:
        state.reviewed.update(scope["ids"])
        state.review_parent = scope["parent"]
        if scope.get("blind"):
            state.from_source = scope["ids"]
        elif scope.get("challenge"):
            state.challenge = scope["ids"]
        for row in value.逐项核对:
            n = row.候选号
            prior = state.candidates[n]
            current = updated(prior.item, row)
            state.candidates[n] = replace(prior, item=current)
    todo = scope["remaining"]
    if not todo:
        state.semantic_done = True
        return
    ids = todo[:10]
    positions = sorted({p.段号 for n in ids for p in state.candidates[n].item.段号与原句})
    state.follow = dict(
        scope, mode="compare", ids=ids, remaining=todo[len(ids) :], paragraphs=positions
    )
