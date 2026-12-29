"""B03. Public aliases and questions only. No model-supplied database coordinates."""

from dataclasses import asdict, dataclass, field
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from novel.core.material import Citation, Request
from novel.core.rights import Receiver, Window
from novel.gateway.schema import StrictModel
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

READ = "回读原段"
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


def require(ok, code="invalid_tool_request"):
    if not ok:
        raise ValueError(code)


def fingerprint(value):
    return sha256(canonical(value).encode()).hexdigest()


class Proceed(StrictModel):
    决定: Literal["继续"]


class Evidence(StrictModel):
    材料编号: Text
    段号: int = Field(ge=1)
    引句: Text


class Return(StrictModel):
    决定: Literal["退回"]
    受影响的事: Text
    依据: list[Evidence] = Field(min_length=1)


class Question(StrictModel):
    材料编号: Text
    起段偏移: int = Field(description="相对锚段，负数向前，0 为本段")
    止段偏移: int = Field(description="含末段，起止共不超过三段")
    疑点: Text
    用途: Text


class Read(StrictModel):
    决定: Literal["回读原段"]
    条目: list[Question] = Field(min_length=1, max_length=3)


@dataclass(frozen=True, slots=True)
class Passage:
    focus: Citation
    limit: Window

    def __post_init__(self):
        require(len(self.focus.spans) == 1)
        s = self.focus.spans[0]
        require(self.limit.covers(Window(s.paragraph, s.start, s.paragraph, s.end)))

    @property
    def anchor(self):
        return self.focus.spans[0].paragraph


@dataclass(frozen=True, slots=True)
class Inquiry:
    request: Request
    host: str
    receiver: Receiver
    purpose: str
    viewpoint: str
    cutoff: int
    moment: int
    goal: Block
    materials: tuple[Passage, ...]
    allowed: tuple[str, ...]
    hard: bool = False

    def item(self, alias):
        for i, material in enumerate(self.materials, 1):
            if alias == f"M{i}":
                return i - 1, material
        raise ValueError("unknown_material")

    def bounds(self, question):
        i, p = self.item(question.材料编号)
        start = p.anchor + question.起段偏移
        stop = p.anchor + question.止段偏移
        require(
            p.limit.first <= start <= stop <= p.limit.last and stop - start < 3,
            "outside_permission",
        )
        return i, start, stop

    def context(self, pins):
        # Independent of the child attempt. A fresh parent or changed clue is not equivalent.
        r = self.request
        return fingerprint(
            [
                r.book_id,
                r.run_id,
                r.parent,
                r.branch,
                asdict(r.expected),
                self.host,
                asdict(self.receiver),
                self.purpose,
                self.viewpoint,
                self.cutoff,
                self.moment,
                asdict(self.goal),
                [asdict(p) for p in self.materials],
                pins,
                self.allowed,
                self.hard,
            ]
        )


@dataclass(frozen=True, slots=True)
class Finding:
    ordinal: int
    status: str
    citation: Citation | None = field(repr=False)
    gap: str | None
    reused: bool


def decision_profile(profiles, tools):
    """The no-operations decision has an independently approved contract."""
    if not isinstance(profiles, tuple):
        return profiles
    choices = [p for p in profiles if p.tools == tools]
    require(len(choices) == 1, "decision_profile")
    return choices[0]
