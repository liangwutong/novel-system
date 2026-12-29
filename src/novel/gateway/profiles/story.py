"""T10. Closed synthetic checks for the physical modes used in a D01 book."""

import re
from typing import Literal

from novel.core.material import RecordRef
from novel.core.rights.policy import G16_WORKBOOKS
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.prompts.routes import archived, primary

from .probes import ChapterProbe


class ReuseProbe(StrictModel):
    决定: Literal["复用"]
    理由: Literal["已查明"]
    成果号: Literal["R1"]


class WriteProbe(StrictModel):
    决定: Literal["可以执笔"]


class FinishProbe(StrictModel):
    决定: Literal["结束取材"]


class ContinueProbe(StrictModel):
    决定: Literal["继续"]


_PLAN = "只做字段提取。仅交章号和行动。章号填整数1，行动逐字填“沈禾亲手将原账册交给许川。”。"
_ACTION = "沈禾亲手将原账册交给许川。"
_READ = (
    ("任务", "确认是否需要补读。全部必要信息已知。"),
    ("可见依据", "沈禾已交账册，许川已收讫。没有待查事项。"),
    ("回执和余额", "本次无须操作。仅交决定“继续”，不加其他字段。"),
)
# The exact actions and tool descriptions go through T02 as normal. The correct
# decision in this fixed example spends no reads and requests no other material.
CASES = {
    (RoundKey("P01"), ()): (
        (
            ("范围", "自拟第一章。"),
            ("委托", _ACTION),
            ("意图", "交账即止。"),
            ("开场", "沈禾在渡口。"),
            ("条件", "两人已经见面。"),
            ("责任清单", _PLAN),
        ),
        ChapterProbe,
    ),
    (RoundKey("P02", "book"), ()): (
        (
            ("范围", "全书只有第一章。"),
            ("委托", _ACTION),
            ("意图", "交账。"),
            ("前态", "许川在等。"),
            ("候选", _ACTION),
            ("修改边界", "不修改。"),
            ("依赖试算", _PLAN),
        ),
        ChapterProbe,
    ),
    (RoundKey("P03"), ()): (
        (
            ("范围", _PLAN),
            ("全书计划", _ACTION),
            ("开篇或交接", "第一章在渡口交账。"),
            ("关系与所知", "双方相识。"),
            ("期限", "当天。"),
            ("篇幅", "一章。"),
            ("保留项", _ACTION),
        ),
        ChapterProbe,
    ),
    (RoundKey("P04"), ()): (
        (
            ("父问题", "交账是否完成？"),
            ("依据", "已查明。"),
            ("设计", "已有成果 R1。"),
            ("专项目录", "R1 交账完毕。"),
            ("余量", "只交决定“复用”、理由“已查明”、成果号“R1”。"),
        ),
        ReuseProbe,
    ),
    (RoundKey("W03"), ()): (
        (
            ("公开任务", "当面交账。"),
            ("视角", "沈禾。"),
            ("接缝", "许川在等。"),
            ("问题别号与动作", "无需查证。"),
            ("原句", _ACTION),
            ("回执", "无。"),
            ("余额", "无需操作。"),
            ("全局决定", "仅交决定“可以执笔”。"),
        ),
        WriteProbe,
    ),
    (RoundKey("V05", "chapter"), ()): (
        (
            ("题名范围", "第一章。"),
            ("委托", "指定题名为春雨。"),
            ("可见时点", "清晨。"),
            ("称谓与意象", "春雨。"),
            ("目录", "只交春雨二字。"),
        ),
        None,
    ),
    (RoundKey("B03", "I03"), ("回读原段",)): (_READ, ContinueProbe),
    (RoundKey("B03", "V03"), ("查本书",)): (_READ, ContinueProbe),
    (RoundKey("B03", "V03"), ("查本书", "回读原段")): (_READ, ContinueProbe),
}


# The same short fact exercises each distinct native mode. Only the closed
# synthetic blocks may enter this path. Mode proof does not grant a business role.
GOOGLE_CASES = {
    (RoundKey("I01"), ()): (
        (("委托版", "自拟第一章。"), ("责任段", _ACTION), ("邻段", _PLAN)),
        ChapterProbe,
    ),
    (RoundKey("I03", "independent"), ()): (
        (("范围", _PLAN), ("委托原段", "第一章。" + _ACTION)),
        ChapterProbe,
    ),
    (RoundKey("I04"), ()): (
        (("委托", _ACTION), ("核准条目", "自拟第一章。"), ("未定项", "无。"), ("公开范围", _PLAN)),
        ChapterProbe,
    ),
    (RoundKey("W06"), ()): (
        (("委托", "第一章在渡口交账。"), ("邻段", _ACTION), ("疑点", _PLAN)),
        ChapterProbe,
    ),
    (RoundKey("V01"), ()): (
        (
            ("任务", "核对第一章的交账动作。"),
            ("前态", "账册在沈禾手上。"),
            ("未完", "无。"),
            ("候选原段", _ACTION),
            ("责任区间", "本句。"),
            ("字段表", _PLAN),
        ),
        ChapterProbe,
    ),
    (RoundKey("F05"), ()): (
        (
            ("要求原话", _ACTION),
            ("候选清单", "只有交账。"),
            ("章序", "第一章。"),
            ("题名", "交账"),
            ("定稿", _ACTION),
            ("公开与覆盖", _PLAN),
        ),
        ChapterProbe,
    ),
}


ACTIVE_CASES = {
    **GOOGLE_CASES,
    (EXTENDED_EXTRACT, ()): GOOGLE_CASES[RoundKey("I01"), ()],
    **{
        (RoundKey("L05", "gather"), tools): (
            (
                ("匿名问题", "自拟短场景。回合是否已结束？"),
                ("候选与目录", "无。"),
                ("排除范围", "无。"),
                ("缺口", "无。"),
                ("余量", "不再查找或扩读。只交决定“结束取材”。"),
            ),
            FinishProbe,
        )
        for tools in ((), ("查范例",), ("扩读原作",), ("查范例", "扩读原作"))
    },
    **{
        (RoundKey("B03", host), tools): (_READ, ContinueProbe)
        for host in ("L02", "L03")
        for tools in ((), ("扩读原作",))
    },
    (RoundKey("P08"), ()): (
        (
            ("起点", "渡口。"),
            ("声音", "沈禾。"),
            ("称谓", "许川。"),
            ("视角", "沈禾。"),
            ("必要行动", _ACTION),
            ("新消息与来源", "无。"),
            ("可变处", "无。"),
            ("篇幅", "一章。"),
            ("停点", _PLAN),
        ),
        ChapterProbe,
    ),
    (RoundKey("V02", "independent"), ()): (
        (
            ("模式", "逐项核对。"),
            ("责任目录", "第一章。"),
            ("原文", _ACTION),
            ("视角", "沈禾。"),
            ("前态", _PLAN),
        ),
        ChapterProbe,
    ),
    (RoundKey("B03", "I03"), ()): (_READ, ContinueProbe),
    (RoundKey("B03", "I04"), ("回读原段",)): (_READ, ContinueProbe),
}


def _case(key, tools):
    if not archived() and (key, tools) in ACTIVE_CASES:
        return ACTIVE_CASES[key, tools]
    return CASES.get((key, tools))


def _book(key, book):
    if not archived() and re.fullmatch("learning_[0-9a-f]{32}", book):
        return key in (RoundKey("L05", "gather"), RoundKey("P08"), RoundKey("F05"))
    if key.card == "L05":
        return False
    if key == RoundKey("P04") and book in G16_WORKBOOKS:
        return True
    if not archived() and re.fullmatch("annotation_[0-9a-f]{32}", book):
        return key in (
            RoundKey("I01"),
            RoundKey("F05"),
            RoundKey("B03", "L02"),
            RoundKey("B03", "L03"),
            RoundKey("B03", "I03"),
            RoundKey("P04"),
        )
    return bool(re.fullmatch("b[0-9a-f]{32}", book))


def probe_scope(key):
    host = key.mode if key.card == "B03" else key.card
    return "anonymous" if host in {"L02", "L03", "L05"} else "visible"


def matches(job):
    key, req, profile = job.schema.key, job.request, job.profile
    case = _case(key, job.tools)
    if not case or not profile:
        return False
    values, model = case
    return (
        _book(key, req.book_id)
        and bool(re.fullmatch("T10_[0-9a-f]{64}", req.run_id))
        and req.run_id == req.request_id
        and req.payload == {"mode": profile.mode}
        and req.parent is None
        and req.branch is None
        and req.book_id == profile.book_id
        and job.receiver == profile.receiver
        and job.receiver.role == key.card
        and profile.key == key
        and job.purpose == profile.purpose == "probe"
        and profile.route == job.schema.route == primary(key)
        and job.tools == profile.tools
        and not job.stream
        and not profile.stream
        and job.attempt == job.step == 1
        and job.repair_of is None
        and job.viewpoint == "当场"
        and job.cutoff == job.moment == 0
        and not job.review_items
        and not job.reviewer
        and not job.focus
        and not job.addons
        and not job.chapter
        and not job.scene
        and job.external is None
        and job.blocks
        == tuple(
            Block(
                k,
                v,
                RecordRef(req.book_id, "自拟", n, 1),
                probe_scope(key),
            )
            for n, (k, v) in enumerate(values, 1)
        )
        and job.schema.output_format == ReplySchema(key, model, route=profile.route).output_format
    )


def answer(key, text, book):
    if not _book(key, book):
        return False
    for probe, tools in (*CASES, *ACTIVE_CASES):
        if key == probe and (case := _case(key, tools)):
            _, model = case
            if model is None:
                return text == "春雨"
            try:
                value = model.model_validate_json(text)
            except ValueError:
                return False
            return model is not ChapterProbe or (value.章号 == 1 and value.行动 == _ACTION)
    return False
