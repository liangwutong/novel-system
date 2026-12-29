"""C06. Selected evidence only. Comparisons never confer display or transmission rights."""

from dataclasses import KW_ONLY, dataclass, field
from math import hypot, sumprod

from novel.core.material import Citation, Domain
from novel.core.rights import Action, Reading
from novel.core.rights.policy import digest, positive, require
from novel.library.index import Hit, IndexRef, event_text


@dataclass(frozen=True, slots=True)
class Vector:
    encoder: str
    values: tuple[float, ...] = field(repr=False)

    def __post_init__(self):
        digest(self.encoder)
        require(len(self.values) == 1024 and abs(hypot(*self.values) - 1) < 1e-5, "invalid_vector")

    def cosine(self, other):
        return sumprod(self.values, other.values) / (hypot(*self.values) * hypot(*other.values))


@dataclass(frozen=True, slots=True)
class Background:
    genre: str
    pairs: tuple[tuple[Vector, Vector], ...]


@dataclass(frozen=True, slots=True)
class Step:
    scene: int
    action: int
    evidence: Citation
    vector: Vector
    actor: int
    target: int | None = None
    _: KW_ONLY
    reveal: int | None = None
    disclosure: Vector | None = None
    reveal_evidence: Citation | None = None
    rare: tuple[str, ...] = ()
    beneficiary: int | None = None
    liable: int | None = None
    common: bool = False

    def __post_init__(self):
        for n in (self.scene, self.action, self.actor):
            positive(n)
        require((self.reveal is None) == (self.disclosure is None), "incomplete_disclosure")
        if self.reveal is not None:
            positive(self.reveal)
        if self.reveal_evidence:
            require(self.reveal is not None, "incomplete_disclosure")


def event_step(
    encoder,
    event,
    names,
    evidence: Hit | Citation,
    *,
    action,
    reveal=None,
    disclosure=None,
    **details,
):
    """C04 canonical events and independently anonymized disclosure, if available."""
    if isinstance(evidence, Hit):
        require(
            evidence.kind == "event"
            and event.scene in evidence.scenes
            and evidence.ref.encoder == encoder.version,
            "index_event",
        )
        check_reading(evidence.ref, evidence.reading)
        evidence = evidence.citation
    texts = (event_text(event, names),)
    if disclosure is not None:
        require(disclosure.strip(), "empty_disclosure")
        texts += (disclosure,)
    vectors = tuple(Vector(encoder.version, tuple(v)) for v in encoder.encode(texts))
    require(len(vectors) == len(texts), "encoder_response")
    return Step(
        event.scene,
        action,
        evidence,
        vectors[0],
        names[event.actor].person,
        names[event.target_name].person if event.target_name else None,
        reveal=reveal,
        disclosure=vectors[1] if disclosure is not None else None,
        **details,
    )


@dataclass(frozen=True, slots=True)
class Source:
    ref: IndexRef
    group: str
    steps: tuple[Step, ...]
    readings: tuple[Reading, ...]
    joined: tuple[int, ...] = ()


def check_reading(ref, r):
    require(
        ref.mode == r.use.mode == Action.COMPARE
        and not r.use.receiver
        and r.use.purpose == ref.purpose
        and len(r.selections) == len(r.citations) > 0,
        "not_local_compare",
    )
    for sel, cite in zip(r.selections, r.citations, strict=True):
        require(
            sel.grant.catalog == ref.version
            and sel.grant.fingerprint == ref.stamp
            and ref.bounds.covers(sel.bounds)
            and cite.source.domain is Domain.EXTERNAL,
            "source_version",
        )


@dataclass(frozen=True, slots=True)
class Gap:
    side: str
    reason: str
    first: int | None = None
    last: int | None = None
    version: str | None = None

    def __post_init__(self):
        require(self.side in ("local", "external") and self.reason.strip(), "unknown_gap")
        if self.first is not None or self.last is not None:
            positive(self.first)
            positive(self.last, self.first)
            if self.side == "external":
                digest(self.version)


@dataclass(frozen=True, slots=True)
class Variant:
    ref: IndexRef
    external: tuple[Citation, ...]
    readings: tuple[Reading, ...]
    pairs: tuple[tuple[int, int], ...] = ()
    roles: tuple[tuple[str, int, int], ...] = ()
    changes: tuple[str, ...] = ()
    rare: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Case:
    kind: str
    group: str
    local: tuple[Citation, ...]
    variants: tuple[Variant, ...]


@dataclass(frozen=True, slots=True)
class Seam:
    left_scene: int
    right_scene: int
    first: Case
    second: Case


@dataclass(frozen=True, slots=True)
class Report:
    cases: tuple[Case, ...]
    clues: tuple[Case, ...]
    seams: tuple[Seam, ...]
    gaps: tuple[Gap, ...]
