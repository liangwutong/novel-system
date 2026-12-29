"""Hold a comparison source out of the study library."""

from dataclasses import dataclass

from .reading_cases import Commission
from .study_sources import Origin, StudyScope


@dataclass(frozen=True, slots=True)
class Reference:
    author: str
    series: tuple[str, ...]
    form: str
    target_chars: int
    brief: Commission

    def scope(self, sources, *, held_out=()):
        # The source itself is withheld even when a caller omits the optional controls.
        source = Origin(None, (self.author,), self.series, use="对照")
        return StudyScope.reviewed(sources, held_out=(source, *held_out))
