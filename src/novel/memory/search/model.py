"""Task-owned authority is distinct from model-proposed search terms."""

from dataclasses import dataclass, field

from novel.core.material import Citation, Status, Versions

type Position = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Visible:
    position: Position
    day: int | None
    learned: int | None
    start: int = 0
    stop: int | None = None


@dataclass(frozen=True, slots=True)
class Alias:
    entity: int
    word: str
    recorded: int = 0
    until: int | None = None


@dataclass(frozen=True, slots=True)
class Note:
    position: Position
    people: tuple[int, ...] = ()
    scene: int | None = None
    actor: int | None = None
    target: int | None = None
    object_id: int | None = None
    place: int | None = None
    transfer: bool = False
    causes: tuple[Position, ...] = ()
    counter: bool = False
    recorded: int = 0
    revision: int = 0
    day: int | None = None


@dataclass(frozen=True, slots=True)
class View:
    snapshot: Versions
    task: int
    role: str
    cutoff: int
    viewpoint: int | None
    day: int | None = None
    allowed: tuple[Visible, ...] | None = None
    notes: tuple[Note, ...] = ()
    aliases: tuple[Alias, ...] = ()
    address: str | None = None


@dataclass(frozen=True, slots=True)
class Query:
    text: str = field(repr=False)
    people: tuple[int, ...] = ()
    actor: int | None = None
    target: int | None = None
    object_id: int | None = None
    place: int | None = None
    holder: bool = False
    cause: Position | None = None
    depth: int = 1
    first: int = 1
    last: int | None = None
    # Force semantic retrieval even for a literal identity. Narrative lookup is hybrid when equipped.
    semantic: bool = False


@dataclass(frozen=True, slots=True)
class Hit:
    position: Position
    citation: Citation
    routes: tuple[str, ...]
    score: float
    scope: str
    first: int
    last: int | None


@dataclass(frozen=True, slots=True)
class Result:
    status: Status
    hits: tuple[Hit, ...] = ()
    reason: str = ""
