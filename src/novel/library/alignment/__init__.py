"""C06. Grouped evidence for L07. No score is a literary or release decision."""

from collections import defaultdict
from dataclasses import replace
from itertools import groupby, pairwise
from statistics import median

from novel.core.material import Domain
from novel.core.rights.policy import digest, require
from novel.library.fingerprint import Hit

from .model import (
    Background,
    Case,
    Gap,
    Report,
    Seam,
    Source,
    Step,
    Variant,
    Vector,
    check_reading,
    event_step,
)
from .trace import regions

__all__ = [
    "Background",
    "Case",
    "Gap",
    "Report",
    "Seam",
    "Source",
    "Step",
    "Variant",
    "Vector",
    "align",
    "event_step",
]


def _unique(items):
    return tuple(dict.fromkeys(items))


def _parts(steps, gaps, revealed=False):
    # Normalize the disclosure run onto its own clock, without reusing action similarity.
    if revealed:
        steps = tuple(
            replace(
                s, action=s.reveal, vector=s.disclosure, evidence=s.reveal_evidence or s.evidence
            )
            for s in steps
            if s.reveal is not None
        )
    ordered = sorted(steps, key=lambda s: s.action)
    require(len({s.action for s in ordered}) == len(ordered), "ambiguous_order")

    def segment(step):
        return sum(g.last < step.scene for g in gaps)

    return tuple(tuple(entries) for _, entries in groupby(ordered, segment))


def _check_steps(steps, encoder, gaps):
    for s in steps:
        require(
            s.vector.encoder == encoder and (not s.disclosure or s.disclosure.encoder == encoder),
            "encoder_version",
        )
        require(not any(g.first <= s.scene <= g.last for g in gaps), "inside_gap")


def _links(pairs):
    roles = _unique(
        (name, getattr(a, name), getattr(b, name))
        for a, b in pairs
        for name in ("actor", "target", "beneficiary", "liable")
        if getattr(a, name) and getattr(b, name)
    )
    changes = []
    links = {(x, y) for _, x, y in roles}
    if len({x for x, _ in links}) < len(links):
        changes.append("split")
    if len({y for _, y in links}) < len(links):
        changes.append("merge")
    rare = _unique(rule for a, b in pairs for rule in a.rare if rule in b.rare)
    return roles, tuple(changes), rare


def _case(kind, src, readings, left, right, pairs=()):
    local = _unique(s.evidence for s in left)
    external = _unique(s.evidence for s in right)
    v = Variant(
        src.ref,
        external,
        _unique(readings[q] for q in external),
        tuple((a.action, b.action) for a, b in pairs),
        *_links(pairs),
    )
    return Case(kind, src.group, local, (v,))


def _group(cases):
    grouped = defaultdict(list)
    for case in cases:
        grouped[case.kind, case.group, case.local].extend(case.variants)
    return tuple(Case(*key, _unique(variants)) for key, variants in grouped.items())


def _continuity(local, joined, sources, cases):
    by_scene = sorted((s for s in local if s.scene in joined), key=lambda s: s.scene)
    for x, y in pairwise(sorted(joined)):
        if y != x + 1:
            continue
        citations = _unique(s.evidence for s in by_scene if s.scene in (x, y))
        for src in sources:
            if (x in src.joined or y in src.joined) and src.readings:
                variant = Variant(
                    src.ref, _unique(q for r in src.readings for q in r.citations), src.readings
                )
                cases.append(Case("continuity", src.group, citations, (variant,)))


def _compare(kind, src, readings, left, right, baseline, closest):
    gains = [[a.vector.cosine(b.vector) - baseline for b in right] for a in left]
    matched = set()
    for region in regions(gains):
        pairs = tuple((left[i], right[j]) for i, j in sorted(region.pairs))
        candidate = _case(
            kind,
            src,
            readings,
            left[region.first : region.last + 1],
            right[region.start : region.end + 1],
            pairs,
        )
        distinct = sum(not (a.common or b.common) for a, b in pairs)
        yield candidate, distinct > 1 or bool(candidate.variants[0].rare)
        matched.update(region.pairs)
    if kind == "disclosure":
        return
    # Test rule exceptions independently. A weak cosine need not mean a common choice.
    for i, a in enumerate(left):
        for j, b in enumerate(right):
            rare = any(rule in b.rare for rule in a.rare)
            if rare and (i, j) not in matched:
                yield _case("rule", src, readings, (a,), (b,), ((a, b),)), True
            gain = gains[i][j]
            if not rare and (gain <= 0 or a.common or b.common):
                continue
            if a.scene not in closest or gain > closest[a.scene][0]:
                closest[a.scene] = (gain, _case("action", src, readings, (a,), (b,), ((a, b),)))


def _receipts(src):
    readings = {}
    for r in src.readings:
        check_reading(src.ref, r)
        readings.update((q, r) for q in r.citations)
    require(
        all(
            s.evidence in readings and (not s.reveal_evidence or s.reveal_evidence in readings)
            for s in src.steps
        ),
        "missing_receipt",
    )
    return readings


def _local(local, wording):
    cites = [q for s in local for q in (s.evidence, s.reveal_evidence) if q]
    cites.extend(q for hit in wording for q in hit.local)
    require(
        len({q.source.owner_id for q in cites}) <= 1
        and not any(q.source.domain == Domain.EXTERNAL for q in cites)
        and len({q.source.branch for q in cites if q.source.branch}) <= 1,
        "mixed_local",
    )
    versions = {}
    for q in cites:
        key = q.source.domain, q.source.local_id
        value = q.source.revision, q.original_sha256, q.text_sha256
        require(versions.setdefault(key, value) == value, "local_version")


def align(
    local: tuple[Step, ...],
    sources: tuple[Source, ...],
    *,
    encoder: str,
    genre: str,
    background: Background,
    wording: tuple[Hit, ...] = (),
    gaps: tuple[Gap, ...] = (),
) -> Report:
    """Consume frozen C04 windows and C05 hits. The caller supplies uncovered intervals."""
    digest(encoder)
    require(genre and background.genre == genre and background.pairs, "missing_background")
    require(
        all(a.encoder == b.encoder == encoder for a, b in background.pairs), "background_version"
    )
    baseline = median(a.cosine(b) for a, b in background.pairs)
    local_gaps = tuple(g for g in gaps if g.first and g.side == "local")
    _check_steps(local, encoder, local_gaps)
    _local(local, wording)
    windows = {
        kind: _parts(local, local_gaps, kind == "disclosure") for kind in ("action", "disclosure")
    }
    cases, clues = [], []
    missing = list(gaps)
    closest = {}
    groups = defaultdict(list)
    group_by_version = {}
    if not sources and not gaps:
        missing.append(Gap("external", "no_sources"))
    by_grant = defaultdict(list)
    local_scenes = {s.scene for s in local}
    for src in sources:
        ref = src.ref
        require(src.group and ref.encoder == encoder and ref.mode == "compare", "index_version")
        external_gaps = tuple(
            g for g in gaps if g.first and g.side == "external" and g.version == ref.version
        )
        _check_steps(src.steps, encoder, external_gaps)
        readings = _receipts(src)
        require(group_by_version.setdefault(ref.version, src.group) == src.group, "source_group")
        if not src.steps and local:
            missing.append(Gap("external", "events_missing", version=ref.version))
        groups[src.group].append(src)
        by_grant[ref.version, ref.stamp].append(src)
        for kind, parts in windows.items():
            for right in _parts(src.steps, external_gaps, kind == "disclosure"):
                for left in parts:
                    for candidate, required in _compare(
                        kind, src, readings, left, right, baseline, closest
                    ):
                        (cases if required else clues).append(candidate)

    for sources_in_group in groups.values():
        joined = {i for src in sources_in_group for i in src.joined}
        for i in sorted(joined - local_scenes):
            missing.append(Gap("local", "receipt_without_scene", i, i))
        _continuity(local, joined & local_scenes, sources_in_group, cases)
    for hit in wording:
        sel = hit.reading.selections[0]
        src = next(
            (
                s
                for s in by_grant[hit.version, sel.grant.fingerprint]
                if s.ref.bounds.covers(sel.bounds)
            ),
            None,
        )
        require(src is not None, "unknown_wording_source")
        check_reading(src.ref, hit.reading)
        v = Variant(src.ref, (hit.external,), (hit.reading,))
        (clues if hit.kind == "common" else cases).append(
            Case(hit.kind, src.group, hit.local, (v,))
        )

    seams = tuple(
        Seam(i, j, closest[i][1], closest[j][1])
        for i, j in pairwise(sorted(closest))
        if j == i + 1 and closest[i][1].group != closest[j][1].group
    )
    return Report(_group(cases), _group(clues), seams, _unique(missing))
