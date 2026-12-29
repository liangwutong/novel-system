"""L02 replies use local list positions, never invented permanent process or member IDs."""

from dataclasses import dataclass, field
from typing import Literal

from novel.core.rights.policy import positive
from novel.gateway.schema import StrictModel
from novel.library.evidence import Record
from novel.library.scenes import Group
from novel.library.scenes.protocol import Mark, Number, Ref, Text
from novel.library.verify import Audit


class Step(StrictModel):
    场号: Number
    事件号: Ref
    原段: list[Mark]
    时点: str
    结果: str


class Connection(StrictModel):
    从: Number
    至: Number
    性质: Literal["先后", "因果", "呼应", "回应", "解释"]
    说明: Text
    依据: list[Mark]


class Learned(StrictModel):
    成员: Number
    称号: Number
    命题: Text
    来源: Text
    层次: Ref
    时点: Text
    态度: Text
    引证: Mark


class Reading(StrictModel):
    成员: Number
    说法: Text
    范围: Text
    前号: Ref
    引证: Mark


class Sequence(StrictModel):
    问题: Text
    状态: Literal["已有结果", "阶段中止", "开放"]
    成员: list[Step]
    联系: list[Connection]
    获知: list[Learned]
    披露: list[Reading]
    缺口: list[Text]
    待补段: list[Number]
    未决: list[Text]


class Summary(StrictModel):
    概览: Text
    题材候选: list[Text]
    声音特征: Text
    阶段依据: list[Mark]
    例外: list[Mark]
    待补段: list[Number]


@dataclass(frozen=True, slots=True)
class Path:
    question: str = field(repr=False)
    status: str
    last: int
    members: tuple[Record, ...]
    links: tuple[Record, ...]
    awareness: tuple[Record, ...]
    disclosures: tuple[Record, ...]
    missing: tuple[str, ...] = field(repr=False)
    open: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Result:
    version: str
    stamp: str
    groups: tuple[Group, ...]
    paths: tuple[Path, ...]
    descriptions: tuple[Record, ...]
    pending: tuple[str, ...] = field(repr=False)
    identity: Audit = field(repr=False)

    def from_event(self, number):
        positive(number)
        return tuple(p for p in self.paths if any(m.data.event == number for m in p.members))
