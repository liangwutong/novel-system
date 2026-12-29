"""A contiguous scene assignment and its accepted, branch-local pre-state."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from novel.verify.extract import Aggregate


@dataclass(frozen=True, slots=True)
class Segment:
    root: int
    parent: int
    first: int
    last: int
    epoch: int
    chain: str
    minimum: int
    maximum: int
    prior: tuple["Aggregate", ...] = field(repr=False)

    def revision(self, turn):
        # Each epoch can have one P08 reread and one W04 replacement.
        return (self.epoch - 1) * 3 + turn
