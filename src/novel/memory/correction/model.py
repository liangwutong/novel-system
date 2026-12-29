"""N07. Stable event identity and approved passages in an already locked book."""

from dataclasses import asdict, dataclass

from novel.core.material import Citation, Versions
from novel.core.rights.policy import fingerprint
from novel.memory.replay.ledger import Frame
from novel.memory.replay.projection import Event, Party
from novel.verify.extract import Located


@dataclass(frozen=True, repr=False)
class Doubt:
    reason: str
    question: str
    events: tuple[int, ...]
    ranges: tuple[tuple[int, int, int], ...]
    affected: tuple[str, ...] = ()
    source: str = ""
    resolves: int = 0
    commission: tuple[tuple[int, int, int], ...] = ()


@dataclass(frozen=True, repr=False)
class Case:
    snapshot: Versions
    doubt: Doubt
    events: tuple[Event, ...]
    quotes: tuple[Citation, ...]
    pages: tuple[Frame, ...]
    new_materials: tuple[str, ...] = ()
    history: tuple[Event, ...] = ()

    @property
    def key(self):
        return fingerprint(
            [
                asdict(self.snapshot),
                asdict(self.doubt),
                [asdict(q) for q in self.quotes],
                [(e.event, e.memory) for e in self.events],
            ]
        )


@dataclass(frozen=True, repr=False)
class Effect:
    kind: str
    events: tuple[int, ...]
    proof: tuple[Citation, ...]
    name: str = ""
    change: Located | None = None
    parties: tuple[Party, ...] = ()
    day: int | None = None
    viewers: tuple[int, ...] = ()
    affects: tuple[str, ...] = ()
