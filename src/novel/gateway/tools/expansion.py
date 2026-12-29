"""B03 before an annotation. This decision can see addresses, never the original words."""

from typing import Literal

from pydantic import Field

from novel.core.material import RecordRef
from novel.core.rights import Window
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey
from novel.prompts.compile import Block

from .protocol import Proceed, Text, decision_profile, require


class Expand(StrictModel):
    决定: Literal["扩读原作"]
    候选号: int
    起段: int = Field(ge=1)
    止段: int = Field(ge=1)
    所缺: Text
    用途: Text


class Decline(StrictModel):
    决定: Literal["退回"]
    受影响的事: Text
    依据: Text


def _range(visible, bounds, lengths, round_no):
    require(
        1 <= round_no <= 3
        and bounds.covers(visible)
        and bounds.last <= len(lengths)
        and bounds.end <= lengths[bounds.last - 1]
        and visible.end <= lengths[visible.last - 1]
        and bounds.start < lengths[bounds.first - 1]
        and visible.start < lengths[visible.first - 1],
        "outside_permission",
    )
    return max(bounds.first, visible.first - 2), min(bounds.last, visible.last + 2)


def expand(decision, *, visible, bounds, lengths, round_no):
    lo, hi = _range(visible, bounds, lengths, round_no)
    if type(decision) is Proceed:
        return None
    if type(decision) is Decline:
        raise ValueError("returned")
    require(
        type(decision) is Expand and decision.候选号 == 1 and round_no < 3, "outside_permission"
    )
    a, b = decision.起段, decision.止段
    require(
        lo <= a <= b <= hi and a <= visible.last + 1 and b >= visible.first - 1,
        "outside_permission",
    )
    start = bounds.start if a == bounds.first else 0
    end = bounds.end if b == bounds.last else lengths[b - 1]
    require(start < lengths[a - 1] and end > 0, "outside_permission")
    result = Window(
        *min((a, start), (visible.first, visible.start)),
        *max((b, end), (visible.last, visible.end)),
    )
    require(result != visible and bounds.covers(result), "outside_permission")
    return result


def check(decision, *, visible, bounds, lengths, round_no):
    try:
        expand(decision, visible=visible, bounds=bounds, lengths=lengths, round_no=round_no)
        return True
    except ValueError as error:
        return str(error) == "returned"


def job(
    gateway,
    request,
    receiver,
    *,
    host="L03",
    visible,
    bounds,
    missing,
    lengths,
    round_no,
    profile=None,
):
    lo, hi = _range(visible, bounds, lengths, round_no)
    require(
        host in ("L02", "L03") and all(type(n) is int and n > 0 for n in missing), "invalid_scope"
    )

    def anonymous(slot, text):
        return Block(
            slot, text, RecordRef(request.book_id, "补读", request.task_id, round_no), "anonymous"
        )

    key = RoundKey("B03", host)
    enabled = round_no < 3 and visible != bounds
    tools = ("扩读原作",) if enabled else ()
    profile = decision_profile(profile, tools)
    models = (Proceed, Decline, Expand) if enabled else (Proceed, Decline)
    schema = ReplySchema(key, models, route=gateway.route_for(key, profile))
    blocks = (
        anonymous("任务", "核实同一版本的一项标注。只按编号选择相邻段补证，不猜人物、情节或原文。"),
        anonymous(
            "可见依据",
            f"候选号1。已读第{visible.first}至{visible.last}段，待查段号{list(missing)}。"
            f"本轮范围第{lo}至{hi}段。选取段须与已读部分相接或相交，且带来新材料。",
        ),
        anonymous(
            "回执和余额",
            f"前{round_no - 1}次扩读已计入已读范围。剩余{3 - round_no if enabled else 0}次。",
        ),
    )
    return Job(
        request,
        schema,
        blocks,
        receiver,
        "summary",
        "原作标注",
        visible.last,
        0,
        step=round_no,
        profile=profile,
        tools=tools,
    )
