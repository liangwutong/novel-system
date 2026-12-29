"""F04. Facts are quoted from a candidate; a disposition never alters its permit."""

from typing import Literal, get_args

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.approval.document import Citation
from novel.gateway.schema import StrictModel, _parse


class Window(StrictModel):
    委托: list[Text]
    起章: Number
    止章: Number


class Evidence(Citation):
    章号: Number


class Action(StrictModel):
    责任号: Text
    执行者: list[Text]
    对象: Text
    接收者: list[Text]
    时点: Text
    动作: Text
    成立方式: Literal["本人实际完成", "实际完成", "他人代办", "尚未完成", "待证"]
    变化序号: list[Number]
    证句号: list[Number]


class Result(StrictModel):
    支撑章段与引句: list[Evidence]
    谁做了什么: list[Action]
    产生什么后果: Text
    仍缺哪一步: Text


class Finding(Result):
    要求号: Number
    指定结果及期限: Window


class Own(Result):
    责任号: Text


class Report(StrictModel):
    逐项: list[Finding]
    自拟结果: list[Own]
    可留疑问: list[Text]
    处置: Text


class Submit(Report):
    决定: Literal["可提交"]


class Lookup(Report):
    决定: Literal["补证"]
    待核范围: list[Number]


class Revision(Report):
    决定: Literal["定点修订"]
    最小范围: list[Number]
    通过条件: Text


class Replan(Report):
    决定: Literal["退回收束"]
    前置行动: Text
    后续责任: Text


class Breach(Report):
    决定: Literal["已锁要求无法兑现"]
    用户原话: Text
    锁定位置: Number
    违约证据: list[Evidence]


CASES = (Submit, Lookup, Revision, Replan, Breach)
_BY_LABEL = {get_args(case.model_fields["决定"].annotation)[0]: case for case in CASES}


def parse(raw):
    data = _parse(raw)
    label = data.get("决定")
    check(isinstance(label, str) and label in _BY_LABEL, "unknown_decision")
    return _BY_LABEL[label].model_validate(data)


def guide():
    return (
        "依目录顺序逐项作答。指定结果及期限填本要求全部委托别号、起章和止章。"
        "自拟结果只按许可中的自拟责任号逐一核实，不填用户要求号。两表各自无项填空列表。"
        "支撑章段与引句按本稿章号、材料别号本稿、原段号、逐字引句列出，覆盖实际结果，重复处扩至唯一。"
        "谁做了什么按责任号及各独立对象分行。无对象填无。执行者、对象和接收者用材料中的实体标识，接收者取对应受众。"
        "动作摘录实际结果的原词，时点与相关变化一致。变化序号指已核变化，证句号从本项引句列表的1起。"
        "交接须覆盖同一物件实际接收的变化和原句。代办、只表意向、交出未收不能报本人实际完成。"
        "纯禁令不虚构行动。无缺口时仍缺哪一步填无，未决项说明具体缺口。"
        "可提交的处置填无。补证的待核范围、定点修订的最小范围用本稿责任段号，返修引句必须落在连续改处。"
        "需先补前提时后续责任填受影响的责任号。"
    )
