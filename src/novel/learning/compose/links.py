"""Only approved positions and their receipts cross from learning to creation."""

from dataclasses import dataclass
from itertools import combinations, pairwise, product

from novel.core.rights import Action, Grant, Selection, Window
from novel.core.rights.policy import digest, positive, require
from novel.library.read import Ref
from novel.library.reading import Outcome


@dataclass(frozen=True, slots=True)
class Link:
    ref: Ref
    receipt: str
    stamp: str
    windows: tuple[Window, ...]
    short: bool
    compact: Window | None

    def __post_init__(self):
        require(type(self.ref) is Ref and type(self.short) is bool, "invalid_link")
        positive(self.ref.number)
        for pin in (self.ref.request, self.ref.version, self.receipt, self.stamp):
            digest(pin)
        ws = self.windows
        require(type(ws) is tuple and ws and all(type(w) is Window for w in ws))
        require(
            all((a.last, a.end) <= (b.first, b.start) for a, b in pairwise(ws)), "reading_order"
        )
        require(not self.short or len(ws) == 1, "incomplete_scene")
        require(
            self.compact is None
            or (type(self.compact) is Window and any(w.covers(self.compact) for w in ws)),
            "outside_receipt",
        )


@dataclass(frozen=True, slots=True)
class Offer:
    ref: Ref
    grant: Grant


def receipts(outcomes, *, compact=None):
    """Run on the learning side. compact is a trusted map of verified self-contained units."""
    require(type(outcomes) is tuple and len(outcomes) <= 2, "source_count")
    links = []
    for item in outcomes:
        require(type(item) is Outcome, "invalid_outcome")
        if item.status == "撤例":
            continue
        ref = item.part.ref
        reading = item.reading
        require(
            item.status in ("可用", "局部")
            and reading
            and reading.selections
            and reading.use.mode is Action.DISPLAY
            and reading.use.purpose == "summary"
            and reading.use.project.startswith("learning_")
            and reading.use.receiver
            and reading.use.receiver.role == ("L06" if item.part.long else "L05"),
            "invalid_receipt",
        )
        grant = reading.selections[0].grant
        require(
            grant.catalog == ref.version and all(s.grant == grant for s in reading.selections),
            "changed_source",
        )
        windows = tuple(s.bounds for s in reading.selections)
        require(
            all(
                any(w.covers(x) for w in item.covered)
                and any(w.covers(x) for w in item.part.windows)
                for x in windows
            ),
            "uncovered_example",
        )
        links.append(
            Link(
                ref,
                reading.fingerprint,
                grant.fingerprint,
                windows,
                item.complete and not item.part.long,
                compact.get(ref) if compact else None,
            )
        )
    return tuple(links)


def _variants(link, grant, writer):
    # T02 marks skipped whole paragraphs. Do not imply continuity across a partial seam.
    ordered = all(a.last + 1 < b.first for a, b in pairwise(link.windows))
    options = []
    if ordered and (not writer or link.short):
        options.append(tuple(Selection(grant, w) for w in link.windows))
    if link.compact:
        options.append((Selection(grant, link.compact),))
    return tuple(dict.fromkeys(options))


def alternatives(target, records):
    require(type(records) is tuple and len(records) <= 2, "source_count")
    identity = target.identity
    approved = {}
    for link in records:
        require(
            type(link) is Link and link.ref.request == identity and link.ref not in approved,
            "wrong_reading",
        )
        approved[link.ref] = link
    writer = target.job.schema.key.card == "W04"
    require(
        type(target.offers) is tuple and len(target.offers) <= (1 if writer else 2), "source_count"
    )
    options = []
    versions = set()
    for offer in target.offers:
        require(
            type(offer) is Offer
            and type(offer.grant) is Grant
            and offer.ref in approved
            and offer.grant.catalog == offer.ref.version
            and offer.ref.version not in versions,
            "wrong_source",
        )
        versions.add(offer.ref.version)
        link = approved[offer.ref]
        choices = _variants(link, offer.grant, writer)
        if choices:
            options.append((link, choices))
    for size in range(len(options), 0, -1):
        for group in combinations(options, size):
            for combination in product(*(choices for _, choices in group)):
                selections = tuple(s for choices in combination for s in choices)
                yield tuple(link for link, _ in group), selections
