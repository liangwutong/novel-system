"""E03. The first reading has no way to decide an issue or to change a record."""

from typing import Annotated, Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.gateway.approval.document import Citation
from novel.gateway.schema import StrictModel
from novel.verify.extract.protocol import ChangeItem, Quotes


class Concern(StrictModel):
    问题: Text
    引句: Quotes


class Reading(StrictModel):
    覆盖: list[Number]
    原句: Quotes
    疑点: list[Concern]


class Source(Citation):
    类型: Literal["引句"]


class Reference(StrictModel):
    类型: Literal["依据"]
    编号: Number


class Change(StrictModel):
    类型: Literal["变化"]
    编号: Number


class Introduction(StrictModel):
    类型: Literal["登场"]
    编号: Number
    首次变化号: Number
    原称: Text
    类别: Literal["人物", "势力", "物件", "地点"]
    角色: Literal[
        "主体",
        "对象",
        "知情者",
        "感知者",
        "听者",
        "交出方",
        "接收方",
        "地点",
        "保管处",
        "存放处",
        "器具",
        "组织",
        "授予方",
    ]


class Missing(StrictModel):
    对象: Text
    缺哪一步: Text


Evidence = Annotated[Reference | Change | Source | Introduction, Field(discriminator="类型")]


class Decision(StrictModel):
    项号: Number
    范围: list[Number]
    原句: list[Citation]
    依据: list[Evidence]
    理由: Text
    待查处: list[Missing]
    失效前提: list[Number]


class Pass(Decision):
    判定: Literal["通过"]
    阅读疑点: Literal["无", "指代", "重复", "语气"]


class Lookup(Decision):
    判定: Literal["补查证据"]


class Correction(Decision):
    判定: Literal["更正记录"]
    操作: Literal["撤销", "替换", "增补"]
    变化序号: int = Field(ge=0, lt=2**63)
    责任段: Number
    应改处: Text
    更正后: list[ChangeItem] = Field(max_length=1)


class Rewrite(Decision):
    判定: Literal["返修正文"]
    已查范围: list[Number]
    欠缺条件: Text
    最小范围: list[Number]
    通过条件: Text


class Locked(Decision):
    判定: Literal["已锁硬期限无法补救"]
    用户原话: Quotes
    锁定位置: Number
    查全范围: list[Number]


Verdict = Annotated[Pass | Lookup | Correction | Rewrite | Locked, Field(discriminator="判定")]


class Comparison(StrictModel):
    覆盖: list[Number]
    逐项裁定: list[Verdict]
    重大首次披露: bool


def introductions(verdict):
    """Additional role evidence in passed decisions. The publisher resolves identity."""
    rows = verdict.逐项裁定 if isinstance(verdict, Comparison) else (verdict,)
    for item in rows:
        if isinstance(item, Pass):
            yield from (x for x in item.依据 if isinstance(x, Introduction))


def guide(mode):
    start = (
        "按顺序把全部责任号填入覆盖。原句逐条给材料别号本稿、段号和逐字引句，重复处扩至可唯一定位。"
    )
    if mode == "independent":
        return (
            start
            + "通读人物作决定前后的经历，留意转变是否突兀、是否反复解释同一件事。疑点逐条交问题与引句数组，没有疑点交空数组。"
        )
    return start + (
        "对照实发接缝检查是否无意重抄上句，辨别有意呼应。对读者已能看出的结果，检查是否又复述停点。纯重复可报阅读疑点，不能凭个人快慢偏好判违约。"
        "逐项裁定按序答全，范围用对应责任号。新项接末号连续编号。"
        "依据按类型列全本项的依据编号和变化编号，可另附前态或委托的引句。涉及变化须引本稿结果。"
        "“依据”是数组，每个编号和每条引文各占一项，分支用“类型”字段选择，不要嵌套引句。"
        '例如不同来源可写成[{"类型":"依据","编号":2},{"类型":"变化","编号":3},'
        '{"类型":"引句","材料别号":"委托2","段号":4,"引句":"该段原文"}]。'
        "只使用本题实际存在的别号和编号。依据项和变化项只给类型与编号，引句项只给类型、材料别号、段号、引句。"
        "仅在“变化”项通过时，若本稿新增须在后文跟踪的人物、势力、物件或地点，可在原有依据项和变化项之外另列登场项。"
        '例如{"类型":"登场","编号":3,"首次变化号":3,"原称":"白石桥","类别":"地点","角色":"地点"}。'
        "编号填本项变化号。首次变化号填本章该身份第一次获准登场的变化号。首次登记填自身编号。"
        "后文有证据确认同一身份时，在对应变化项再次登记，原称和类别保持一致，直接引用首次变化号。"
        "同名不同人或物各填自己的首次变化号。不要仅凭同名认定同一身份。"
        "角色填该变化中的实际字段，知情主体填知情者。原称须在该变化引证里逐字唯一，原句覆盖全部引证和必要条件依据。"
        "已有身份、别名、代称、待辨或临时背景不报登场。不要推定缺失的角色。"
        "取得且已持有只认新制或无主单件物件由明确人物首次实际持有，逐项查原句、主体和实物。查验、意向或已有持有人转手均不算首次取得。误提更正，存疑补查。"
        "失效前提只列可调前提号。补查证据在待查处逐条写对象与缺哪一步，其余判定待查处留空。"
        "更正记录按变化序号撤销或替换，增补序号填0，责任段填结果所在责任号，更正后交一项完整V01变化，撤销交空数组。"
        "返修正文列已查范围、欠缺条件、连续最小责任号及通过条件。原句须在最小范围内。"
        "仅本项标有未核清、无关联变化且查遍后确系纯遗漏，才可不列原句。"
        "已锁超期须有用户原话、锁定章位与查全范围。通过交阅读疑点，分项报告。"
        "重大首次披露按本次对照实际发现填真假。"
    )
