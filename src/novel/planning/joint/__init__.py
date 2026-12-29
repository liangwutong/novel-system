"""H04. CP-SAT trials run outside book transactions. Only a checked witness can be used."""

from dataclasses import replace

from novel.planning.bounds import prepare

from .model import Event, Gap, Point, Result, Terms, Witness, instance, stamp, valid, verify
from .solver import attempt as _attempt

__all__ = [
    "Event",
    "Gap",
    "Point",
    "Result",
    "Terms",
    "Witness",
    "solve",
    "solve_prepared",
    "verify",
]


def _trial(graph, p, t, previous):
    key = stamp(p, t)
    for scale in (1, 2):
        x, missing = instance(graph, p, t, scale)
        if missing:
            return Result("待算", key, reasons=missing)
        for seconds in (5, 30):
            status, w = _attempt(x, seconds, previous)
            if status != "待算":
                break
        if status == "待算" and previous and valid(x, previous):
            status, w = "可行", previous
        if status == "可行":
            if not valid(x, w):
                raise ValueError("invalid_joint_witness")
            return Result(status, key, w)
        if status == "待算":
            return Result(status, key, reasons=("超时",))
        if not x.temporary:
            if x.unresolved or (t.resources and t.resources.uncertain):
                # Only a failure even with all unverified choices open proves infeasibility.
                status, _ = _attempt(x, 30, None, optimistic=True)
                if status != "无解":
                    reason = "分支依据待核" if x.unresolved else "资源依据待核"
                    return Result("待算", key, reasons=(reason,))
            return Result("无解", key)
    return Result("待算", key, reasons=("临时章数域不足",))


def _causes(graph, p, t):
    # Group all bounds that refer to the same source sentence. Never relax the
    # actual prefix, system domain or a restriction from the permanent layout.
    ids = sorted({s.record for s in (*p.spans, *t.gaps) if s.record is not None})
    kept = []
    for i in ids:
        relaxed = replace(p, spans=tuple(s for s in p.spans if s.record != i))
        terms = replace(t, gaps=tuple(s for s in t.gaps if s.record != i))
        if _trial(graph, relaxed, terms, None).status == "无解":
            p, t = relaxed, terms
        else:
            kept.append(f"记录{i}")
    return tuple(kept)


def solve_prepared(graph, problem, terms, *, previous=None):
    """Check an already frozen problem without laying its constraints down twice."""
    return _trial(graph, problem, terms, previous)


def solve(graph, layout, terms=None, *, previous=None, **inputs):
    if terms is None:
        terms = Terms()
    p = prepare(graph, layout, **inputs)
    result = solve_prepared(graph, p, terms, previous=previous)
    if result.status != "无解":
        return result
    if p.candidate is not None:
        locked = tuple((i, ch) for i, ch in p.actual if ch <= len(p.locked))
        unwritten = p.absent + tuple(i for i, ch in p.actual if ch > len(p.locked))
        p = prepare(
            graph, layout, **(inputs | dict(candidate=None, actual=locked, absent=unwritten))
        )
        trial = _trial(graph, p, terms, None)
        if trial.status != "无解":
            return replace(
                result, return_to="候选" if trial.witness else "待算", reasons=trial.reasons
            )
    spec = terms.resources
    if terms.chosen or terms.chosen_ends or (spec and spec.chosen):
        terms = replace(
            terms, chosen=(), chosen_ends=(), resources=replace(spec, chosen=()) if spec else None
        )
        trial = _trial(graph, p, terms, None)
        if trial.status != "无解":
            return replace(
                result, return_to="方案" if trial.witness else "待算", reasons=trial.reasons
            )
    return replace(result, return_to="复核", reasons=_causes(graph, p, terms))
