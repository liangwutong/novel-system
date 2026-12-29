"""N10. Evidence frozen for one local revision. No authorization to edit the book."""

from dataclasses import asdict, dataclass

from novel.core.material import Citation, Versions
from novel.core.rights.policy import fingerprint
from novel.planning.actions import Action


@dataclass(frozen=True, repr=False)
class Line:
    version: int
    number: int
    action: Action
    deadline: int | None
    reasons: tuple[str, ...]
    status: str
    proof: tuple[Citation, ...]
    requirements: tuple[int, ...]
    neighbors: tuple[tuple[int, int], ...]
    editable: bool = False
    cancelled_allowed: bool = False
    # Explicit ranges, by chapter and inclusive paragraph.
    searched: tuple[tuple[int, int, int], ...] = ()
    missing: tuple[tuple[int, int, int], ...] = ()
    # Aligned with proof. Zero leaves an ambiguous occurrence for further evidence.
    event_ids: tuple[int, ...] = ()

    @property
    def key(self):
        return self.version, self.number


@dataclass(frozen=True, repr=False)
class Case:
    snapshot: Versions
    lock: str
    root: int
    lines: tuple[Line, ...]
    mandates: tuple[tuple[int, int, int, Citation], ...]
    initial: tuple[Citation, ...]
    reserve: tuple[Citation, ...] = ()
    subject: str = ""
    question: str = ""
    moment: int = 0
    scale: str = ""

    @property
    def key(self):
        data = asdict(self)
        if not self.scale:
            del data["scale"]
        for row in data["lines"]:
            row["action"] = row["action"].model_dump()
        return fingerprint(data)
