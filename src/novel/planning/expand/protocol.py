"""P07.trial revision 2. All structural annotations live outside the business objects."""

import re
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material import Request
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.gateway.approval.document import Citation
from novel.gateway.schema import StrictModel
from novel.planning.chapter.protocol import ChapterAction, Option, Proposal, Scene
from novel.prompts import RoundKey

KEY = RoundKey("P07", "trial", 2)


class ActionPatch(StrictModel):
    原表: Literal["必要行动"]
    原序: Number
    必要行动: ChapterAction


class OptionPatch(StrictModel):
    原表: Literal["可选行动"]
    原序: Number
    可选行动: Option


class ScenePatch(StrictModel):
    原表: Literal["场次"]
    原序: Number
    场次: Scene


class Same(StrictModel):
    模式: Literal["同位替换"]
    分支标记: Text
    完整替换项: list[Annotated[ActionPatch | OptionPatch | ScenePatch, Field(discriminator="原表")]]


class ActionRow(StrictModel):
    局部键: Text
    业务项: ChapterAction
    结果键: list[Text]


class OptionRow(StrictModel):
    局部键: Text
    业务项: Option
    结果键: list[Text]


class SceneRow(StrictModel):
    局部键: Text
    业务项: Scene


class Edge(StrictModel):
    原定位: Text
    新定位: Text


class Origin(StrictModel):
    原定位: list[Text]
    新定位: list[Text]
    逐边对应: list[Edge]


class Reference(StrictModel):
    使用者: Text
    字段位置: Text
    新目标: list[Text]


class Full(StrictModel):
    模式: Literal["整表重建"]
    分支标记: Text
    必要行动: list[ActionRow]
    可选行动: list[OptionRow]
    场次: list[SceneRow]
    来源映射: list[Origin]
    引用表: list[Reference]


Delta = Annotated[Same | Full, Field(discriminator="模式")]


class New(Proposal):
    共同停点: Text
    两案可变处: list[Delta]


class Existing(StrictModel):
    基案指纹: Text
    共同停点: Text
    两案可变处: list[Delta]


class Blocked(StrictModel):
    试写受阻: Literal[True]
    依据: list[Citation]


class Branch(StrictModel):
    name: Text
    digest: Text
    proposal: Proposal
    origins: list[Origin]
    references: list[Reference]
    keys: dict[str, str]  # local ID -> position in the expanded business lists


class Pair(StrictModel):
    revision: int
    scope: str
    base: Proposal
    base_digest: str
    branches: list[Branch]


@dataclass(frozen=True)
class Common:
    request: Request
    chapter: int
    turn: int
    branch_names: tuple[str, str]
    start: tuple[tuple[str, str], ...]
    stop: str
    viewpoint: str
    material: tuple[tuple[str, str], ...]
    actors: tuple[str, ...]
    editable: tuple[str, ...]
    base: Proposal | None = None
    external: tuple[tuple[str, str], ...] = ()
    scope: str = field(init=False)
    base_digest: str | None = field(init=False)

    def __post_init__(self):
        req = self.request
        number(self.turn, 1)
        check(
            req.parent
            and self.chapter == req.expected.last_chapter + 1
            and len(set(self.branch_names)) == len(self.branch_names) == 2
            and all(n.strip() for n in self.branch_names),
            "trial_scope",
        )
        check(
            self.start and self.stop.strip() and self.viewpoint.strip() and self.actors,
            "trial_boundary",
        )
        check(
            len(dict(self.material)) == len(self.material)
            and all(
                (
                    re.fullmatch(r"[MR][1-9][0-9]*", k)
                    or (k == "Z1" and self.chapter > 1 and self.start == ((k, v),))
                )
                and v.strip()
                for k, v in self.material
            ),
            "trial_alias",
        )
        check(
            all(k == "拟议" or dict(self.material).get(k) == q for k, q in self.start),
            "wrong_opening",
        )
        check(
            len(dict(self.external)) == len(self.external)
            and all(re.fullmatch(r"[HL][1-9][0-9]*", k) for k, _ in self.external),
            "trial_external",
        )
        pin = fingerprint(self.base.model_dump()) if self.base else None
        object.__setattr__(self, "base_digest", pin)
        object.__setattr__(
            self, "scope", fingerprint([2, req.fingerprint, req.parent, self.manifest(), pin])
        )

    def manifest(self):
        return dict(
            章位=self.chapter,
            轮次=self.turn,
            两支=self.branch_names,
            起点=self.start,
            共同停点=self.stop,
            视角=self.viewpoint,
            材料=self.material,
            执行者=self.actors,
            可改=self.editable,
            外部指向=self.external,
        )
