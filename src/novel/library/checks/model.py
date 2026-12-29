"""Frozen inputs and evidence for the three points at which comparison is mandatory."""

from dataclasses import asdict, dataclass, field

from novel.core.material import Domain, TextVersion
from novel.core.rights import Reading, Selection, Use, Window
from novel.core.rights.policy import digest, fingerprint, require
from novel.library.alignment import Case, Gap, Seam, Step
from novel.library.index import IndexRef
from novel.library.ingest import Prepared
from novel.library.review import Outcome


@dataclass(frozen=True, slots=True)
class Request:
    mode: str
    candidate: str
    scope: str
    local: TextVersion = field(repr=False)
    steps: tuple[Step, ...]
    genre: str
    query: str = field(repr=False)
    context: str = field(repr=False)
    independent: str = field(repr=False)
    commission: str = field(repr=False)
    editable: tuple[str, ...] = ()
    locked: tuple[str, ...] = ()
    receipts: tuple[Reading, ...] = ()
    previous: TextVersion | None = field(default=None, repr=False)
    names: tuple[str, ...] = ()
    common: tuple[str, ...] = ()
    gaps: tuple[Gap, ...] = ()

    def __post_init__(self):
        digest(self.candidate)
        src = self.local.text.source
        require(
            self.mode in ("main", "plan", "book")
            and src.domain != Domain.EXTERNAL
            and self.scope.strip()
            and self.genre.strip()
            and self.query.strip(),
            "check_scope",
        )
        if self.mode == "book":
            require(src.domain == Domain.FINAL and self.locked, "locked_only")
        if self.mode == "main":
            require(src.domain == Domain.CANDIDATE, "draft_only")
        if self.previous:
            self.previous.text.source.check_scope(src.owner_id, final_evidence=True)
        versions = {v.text.source: v for v in (self.local, self.previous) if v}
        for step in self.steps:
            for q in (step.evidence, step.reveal_evidence):
                if q:
                    require(
                        q.source in versions and versions[q.source].cite(q.spans) == q,
                        "unbound_event",
                    )

    def key(self):
        return fingerprint(
            [
                self.mode,
                self.candidate,
                self.scope,
                asdict(self.local.text),
                asdict(self.previous.text) if self.previous else None,
                self.genre,
                self.query,
                self.context,
                self.independent,
                self.commission,
                self.editable,
                self.locked,
                self.names,
                self.common,
                [r.fingerprint for r in self.receipts],
                [asdict(s) for s in self.steps],
                [asdict(g) for g in self.gaps],
            ]
        )


@dataclass(frozen=True, slots=True)
class Source:
    prepared: Prepared = field(repr=False)
    selection: Selection
    ref: IndexRef
    steps: tuple[Step, ...]
    readings: tuple[Reading, ...]
    joined: tuple[int, ...] = ()

    def key(self):
        return fingerprint(
            [
                self.prepared.version,
                self.prepared.edition.batch,
                self.ref.values(),
                self.selection.grant.fingerprint,
                asdict(self.selection.bounds),
                self.joined,
                [r.fingerprint for r in self.readings],
                [asdict(s) for s in self.steps],
            ]
        )


@dataclass(frozen=True, slots=True)
class Checked:
    version: str
    batch: str
    stamp: str
    build: str
    local: Window
    external: Window
    previous: Window | None
    events: tuple[int, ...]
    readings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Result:
    candidate: str
    scope: str
    mode: str
    key: str
    checked: tuple[Checked, ...]
    cases: tuple[Case, ...]
    clues: tuple[Case, ...]
    seams: tuple[Seam, ...]
    outcomes: tuple[Outcome, ...]
    pending: tuple[str, ...]
    gaps: tuple[Gap, ...]
    permits: tuple[tuple[Use, Selection], ...] = field(repr=False)

    @property
    def passed(self):
        return (
            bool(self.checked)
            and not self.pending
            and not self.gaps
            and all(o.status == "clear" for o in self.outcomes)
        )
