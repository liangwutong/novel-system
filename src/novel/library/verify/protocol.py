"""L03 sees independent observations first and a single candidate on a separate request."""

from dataclasses import dataclass, field
from typing import Literal

from novel.core.rights import Window
from novel.gateway.schema import StrictModel
from novel.library.scenes.protocol import Mark, Number, Text


class Observation(StrictModel):
    原称: Text
    在场者: list[Text]
    听者: list[Text]
    当时可知: Literal["现场", "转述", "推测", "不明"]
    性质: Literal["原称", "明确指认", "连续行动", "当场听见", "因果", "另解", "转述", "不明"]
    所指: str
    行动: Text
    依据: Mark


class Initial(StrictModel):
    观察: list[Observation]
    缺段: list[Number]


class Decision(StrictModel):
    候选号: Number
    结论: Literal["可采用", "修改后再核", "依据不足"]
    身份: Literal["同人", "异人", "待辨", "非身份"]
    依据: list[Mark]
    牵连项: list[Number]
    修订: list[Mark]
    仍缺: str


type Key = tuple[str, int]


@dataclass(frozen=True, slots=True)
class Item:
    version: str
    kind: str
    left: Key
    right: Key
    visible: Window
    bounds: Window
    missing: tuple[int, ...] = ()
    claim: str = field(default="", repr=False)
    samples: tuple[Window, ...] = ()


@dataclass(frozen=True, slots=True)
class Finding:
    item: Item
    window: Window
    reason: str
    initial: Initial | None = field(default=None, repr=False)
    verdict: Decision | None = field(default=None, repr=False)
    correction: Decision | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Audit:
    people: dict[int, int]
    approved: tuple[Finding, ...]
    pending: tuple[Finding, ...]
    affected: tuple[Key, ...]
