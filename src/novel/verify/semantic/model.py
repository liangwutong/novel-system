"""One consequential question and the material actually available for this reading."""

from dataclasses import asdict, dataclass

from novel.core.material import Citation, Versions
from novel.core.rights.policy import fingerprint


@dataclass(frozen=True, repr=False)
class Concern:
    kind: str
    question: str
    person: str
    impact: str
    cause: str
    index: int


@dataclass(frozen=True, repr=False)
class Case:
    snapshot: Versions
    concern: Concern
    viewpoint: str
    moment: int
    cutoff: tuple[int, int, int]
    anchor: Citation
    initial: tuple[Citation, ...]
    reserve: tuple[Citation, ...]
    previous: str
    writer: int = 0
    branch: str | None = None
    parent: int = 0
    digest: str = ""

    @property
    def key(self):
        return fingerprint(asdict(self))
