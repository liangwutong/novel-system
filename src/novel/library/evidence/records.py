"""Typed annotations. All integer references are local to one edition and permit."""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from novel.core.rights import Window

Number = Annotated[int, Field(gt=0, lt=2**63)]
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


class _Data(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )


class Scene(_Data):
    narrator: Text
    participants: tuple[Text, ...]
    occasion: Text
    readable: Window | None = None
    speech: Text | None = None
    response: Text | None = None
    limits: Text | None = None


class Name(_Data):
    scene: Number
    person: Number
    original: Text


class Event(_Data):
    scene: Number
    actor: Number
    target: Text
    target_name: Number | None = None
    choice: Text
    result: Text | None
    goal: Text | None = None
    obstacle: Text | None = None
    nature: Text = "行动"
    when: Text | None = None
    until: Text | None = None


class Process(_Data):
    question: Text


class Member(_Data):
    process: Number
    position: Number
    scene: Number
    event: Number | None = None
    when: Text | None = None
    result: Text | None = None
    skipped: Window | None = None


class Link(_Data):
    left: Number
    right: Number
    relation: Literal["before", "cause", "echo", "response", "reinterpret"]
    basis: Text | None = None


class Relation(_Data):
    sender: Number
    recipient: Number
    before: Text | None
    after: Text
    scope: Text


class Awareness(_Data):
    member: Number
    person: Number
    claim: Text
    source: Text
    layer: Annotated[int, Field(ge=0)]
    basis: Text
    when: Text
    attitude: Text


class Disclosure(_Data):
    member: Number
    claim: Text
    scope: Text
    previous: Number | None = None


class Description(_Data):
    target: Literal["work", "volume", "scene", "event", "process", "member"]
    object_id: Number
    search: Text
    voice: Text
    revision: Text


KINDS = {
    model.__name__.lower(): model
    for model in (
        Scene,
        Name,
        Event,
        Process,
        Member,
        Link,
        Relation,
        Awareness,
        Disclosure,
        Description,
    )
}


@dataclass(frozen=True, slots=True)
class Quote:
    version: str
    paragraph: int
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Record:
    number: int
    data: _Data = field(repr=False)
    quotes: tuple[Quote, ...] = field(repr=False)
    verified: bool = False


@dataclass(frozen=True, slots=True)
class Located(Quote):
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Result:
    kind: str
    number: int
    data: _Data = field(repr=False)
    verified: bool
    quotes: tuple[Located, ...] = field(repr=False)
    stamp: str

    @property
    def version(self):
        return self.quotes[0].version


def dependencies(number, data):
    """(role, target kind, target number); both endpoints share the outer version."""
    if isinstance(data, (Name, Event, Member)):
        yield "scene", "scene", data.scene
    match data:
        case Name() if data.person != number:
            yield "person", "name", data.person
        case Event():
            yield "actor", "name", data.actor
            if data.target_name:
                yield "target_name", "name", data.target_name
        case Member():
            yield "process", "process", data.process
            if data.event:
                yield "event", "event", data.event
        case Link():
            yield "left", "member", data.left
            yield "right", "member", data.right
        case Relation():
            yield "sender", "name", data.sender
            yield "recipient", "name", data.recipient
        case Awareness() | Disclosure():
            yield "member", "member", data.member
            if isinstance(data, Awareness):
                yield "person", "name", data.person
            elif data.previous:
                yield "previous", "disclosure", data.previous
        case Description() if data.target not in ("work", "volume"):
            yield "object", data.target, data.object_id
