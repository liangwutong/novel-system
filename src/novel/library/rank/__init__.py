"""G06. Fuse positions, rerank confirmed local windows, shortlist independent sources."""

import math
from dataclasses import dataclass, field
from fractions import Fraction

from novel.core.rights.policy import digest, positive, require
from novel.library.retrieve import Candidate, Drop, Recall
from novel.library.retrieve.paths import overlaps

from .scope import Direction, Scope, requested

__all__ = ["Batches", "Direction", "Entry", "Ranker", "Result", "Score", "select"]


@dataclass(frozen=True, slots=True)
class Score:
    logit: float
    tokens: int
    description_end: int
    quote_end: int
    windows: tuple[tuple[int, int, int], ...] = ()  # start, end, actual input tokens per pair


@dataclass(frozen=True, slots=True)
class Batches:
    version: str
    items: tuple[Score, ...]


@dataclass(slots=True)
class Entry:
    candidate: Candidate
    hits: list[Candidate] = field(default_factory=list, repr=False)
    ranks: dict[str, int] = field(default_factory=dict)
    score: Score | None = None
    reason: str = ""

    @property
    def rrf(self):
        return sum((Fraction(1, 60 + r) for r in self.ranks.values()), Fraction())


@dataclass(frozen=True, slots=True)
class Result:
    identity: str
    version: str | None
    selected: tuple[Candidate, ...]
    audit: tuple[Entry, ...]
    excluded: tuple[Drop, ...]


def _order(c):
    w = c.target
    return c.version, w.first, w.start, w.last, w.end


def _representative(c):
    return not c.complete, len(c.gaps), c.rank, c.route, c.hit.first, c.hit.start


_EXTENDED = {"跨卷过程", "完整过程"}
# Provisional same-query preference only, never a relevance or authorization threshold.
_NEAR = 2.0


def _fuse(recall):
    entries = {}
    for route, items in recall.lanes.items():
        parents = set()
        for i, c in enumerate(items, 1):
            require(c.route == route and c.rank == i and i <= 20, "invalid_rank")
            row = entries.setdefault(c.key, Entry(c))
            require(row.candidate.group == c.group, "conflicting_group")
            row.hits.append(c)
            if _representative(c) < _representative(row.candidate):
                row.candidate = c
            if c.process is not None:
                parent = c.version, c.stamp, c.batch, c.process
                if parent in parents:
                    continue
                parents.add(parent)
            row.ranks.setdefault(route, i)
    rows = sorted(entries.values(), key=lambda r: (-r.rrf, *_order(r.candidate)))
    pool = []
    for i, row in enumerate(rows):
        if not row.ranks:
            row.reason = "duplicate_process"
        elif i < 12 or 1 in row.ranks.values():
            pool.append(row)
        else:
            row.reason = "fusion_cut"
    if not any(not r.candidate.has_event for r in pool):
        for row in rows:
            if (
                row.reason == "fusion_cut"
                and not row.candidate.has_event
                and row.ranks.keys() & {"original", "situation", "keyword"}
            ):
                row.reason = ""
                pool.append(row)
                break
    # One extra comparison, not a guaranteed reading slot. A process hit
    # outside the dense cluster of local scenes must be compared on its merits.
    if recall.question.需读范围.粒度 in _EXTENDED and not any(r.candidate.complete for r in pool):
        for row in rows:
            if row.reason == "fusion_cut" and row.candidate.complete:
                row.reason = ""
                pool.append(row)
                break
    # A dense cluster of literal matches can hide a different work's best situation.
    # Give it one local comparison, with no entitlement to a reading slot.
    represented = {r.candidate.group for r in pool}
    unseen = (
        r
        for r in rows
        if r.reason == "fusion_cut"
        and "situation" in r.ranks
        and r.candidate.group not in represented
    )
    alternative = min(unseen, key=lambda r: r.ranks["situation"], default=None)
    if alternative:
        alternative.reason = ""
        pool.append(alternative)
    return rows, pool


def _rescore(scorer, question, pool):
    # Keep the exclusion field out of the positive query.
    scope = question.需读范围
    text = "\n".join((question.眼前写法, question.关系与处境, scope.粒度, scope.起, scope.止))
    choices = tuple((r.candidate.description, r.candidate.quote) for r in pool)
    batch = scorer.score(text, choices)
    require(
        type(batch) is Batches and type(batch.items) is tuple and len(batch.items) == len(pool),
        "incomplete_rerank",
    )
    digest(batch.version)
    for row, score in zip(pool, batch.items, strict=True):
        c = row.candidate
        require(
            type(score) is Score
            and type(score.logit) in (float, int)
            and math.isfinite(score.logit),
            "invalid_logit",
        )
        positive(score.tokens)
        positive(score.description_end, 0)
        positive(score.quote_end)
        require(
            score.description_end <= len(c.description) and score.quote_end <= len(c.quote),
            "invalid_score_window",
        )
        require(type(score.windows) is tuple, "invalid_score_window")
        if score.windows:
            covered = tokens = 0
            for piece in score.windows:
                require(type(piece) is tuple and len(piece) == 3, "invalid_score_window")
                start, end, count = piece
                positive(start, 0)
                positive(end)
                positive(count)
                require(
                    start <= covered < end <= score.quote_end and count <= 1024,
                    "invalid_score_window",
                )
                covered = end
                tokens += count
            require(
                covered == score.quote_end == len(c.quote) and tokens == score.tokens,
                "invalid_score_window",
            )
        row.score = score
    return batch.version


def independent_process(candidate, version, previous):
    """One approved edition. A disjoint anchor alone does not prove a separate process."""
    return (
        candidate.complete
        and candidate.version == version
        and (candidate.stamp, candidate.batch) == (previous.stamp, previous.batch)
        and candidate.process is not None
        and previous.process is not None
        and candidate.process != previous.process
        and not overlaps(candidate.target, previous.target)
    )


def _near(row, anchor):
    return row.score.logit >= anchor.score.logit - _NEAR


def _choose(pool, recall, direction):
    target = requested(recall.question.关系与处境)
    extended = recall.question.需读范围.粒度 in _EXTENDED
    eligible = []
    for row in sorted(pool, key=lambda r: -r.score.logit):
        c = row.candidate
        if target and direction and direction(recall.identity, c) == target.reversed():
            row.reason = "opposite_direction"
        else:
            eligible.append(row)

    # Choose a representative for each work *after* assessing requested scope.
    best = {}
    for row in eligible:
        c = row.candidate
        first = best.setdefault(c.group, row)
        if extended and c.complete and not first.candidate.complete and _near(row, first):
            best[c.group] = row
    winners = [r for r in eligible if best[r.candidate.group] is r]
    chosen = {}

    def take(predicate):
        for row in winners:
            if predicate(row):
                chosen[row.candidate.key] = row.candidate
                return

    take(lambda _: True)
    if extended and winners:
        threshold = winners[min(2, len(winners) - 1)]
        take(lambda r: r.candidate.complete and _near(r, threshold))
        if recall.genres and len(winners) > 3:
            # A complete arc may already occupy the nominal third slot.
            remaining = [r for r in winners if r.candidate.key not in chosen]
            cutoff = remaining[3 - len(chosen) - 1]
            take(
                lambda r: (
                    r.candidate.genres
                    and set(recall.genres).isdisjoint(r.candidate.genres)
                    and "situation" in r.ranks
                    and _near(r, cutoff)
                )
            )
    for row in winners:
        if len(chosen) < 3:
            chosen[row.candidate.key] = row.candidate

    # Fill only spare capacity, and only with another complete independent arc.
    for row in eligible:
        c = row.candidate
        first = best[c.group]
        if (
            extended
            and len(chosen) < 3
            and first.candidate.complete
            and _near(row, first)
            and all(
                independent_process(c, old.version, old)
                for old in chosen.values()
                if old.group == c.group
            )
        ):
            chosen[c.key] = c
        if c.key not in chosen:
            row.reason = "shortlist_cut" if row is first else "same_source"
    return tuple(r.candidate for r in eligible if r.candidate.key in chosen)


class Ranker:
    def __init__(self, scorer, *, verify, direction=None):
        self.scorer = scorer
        self.verify = verify
        self.direction = direction

    def rank(self, recall: Recall) -> Result:
        require(self.verify(recall) is True, "stale_recall")
        rows, pool = _fuse(recall)
        version = _rescore(self.scorer, recall.question, pool) if pool else None
        selected = _choose(pool, recall, self.direction)
        require(self.verify(recall) is True, "stale_recall")
        return Result(recall.identity, version, selected, tuple(rows), recall.excluded)


def select(retriever, scorer, raw):
    """Production entry point. Source lookup and scoring use the same authorization."""
    scope = Scope(retriever, raw)
    recall = retriever.search(raw)
    return Ranker(scorer, verify=scope.verify, direction=scope.direction).rank(recall)
