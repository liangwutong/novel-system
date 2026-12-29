"""Carry the approved whole-book constraints through planning and a prospective lock."""

from dataclasses import asdict

from novel.core.material.model import check
from novel.planning import bounds, joint
from novel.planning.resources import Allocation, Leg

from .model import estimate


def solve(graph, layout, **inputs):
    """Project the unconditional windows only. Their Cartesian product is not an approval."""
    p = bounds.prepare(graph, layout, **inputs)
    direct = bounds.evaluate(p, len(graph.actions))
    if not p.coupled or p.missing or direct.status != "待算":
        return direct
    result = joint.solve_prepared(graph, p, joint.Terms())
    if result.status != "可行":
        return bounds.Trial(p, result.status)
    timeline = bounds.schedule(len(graph.actions), p.spans)
    sizes = estimate(p, result.witness.ends)
    check(not timeline.cycle, "invalid_joint_projection")
    return bounds.Trial(p, "可行", timeline, sizes)


def read(stage, graph, problem, local, source):
    """Source reopens only locally verified facts. It may not call a model or a solver."""
    if source is None:
        return joint.Terms() if problem.coupled else None
    terms = source(stage, graph, problem, local)
    check(
        isinstance(terms, joint.Terms) and (not terms.resources or terms.resources.stage == stage),
        "wrong_joint_terms",
    )
    return terms


def continuity(c, stage, book, version, terms):
    """Dropping the resource reader on restart must not turn a constrained book into a free one."""
    if stage == "D09" or (terms and terms.resources):
        return
    table = {
        "D10": "book_plan_adoptions",
        "D12": "volume_adoptions",
        "E08": "chapter_plan_adoptions",
    }[stage]
    row = c.execute(
        f"""SELECT json_type(comparison, '$.approval.joint.terms.resources') FROM {table}
             WHERE book_id=? AND version=?""",
        (book, version),
    ).fetchone()
    check(row and row[0] in (None, "null"), "joint_terms_required")
    if stage in ("D10", "D12"):
        # A switch may be the first adoption to introduce a constrained resource.
        # Its graph ids deliberately stay stable, so consult the new receipt as well.
        key = "$.book" if stage == "D10" else "$.volume"
        constrained = c.execute(
            """SELECT 1 FROM plan_switches WHERE book_id=? AND json_extract(proof,?)=?
               AND json_type(proof,'$.joint.terms.resources')='object' LIMIT 1""",
            (book, key, version),
        ).fetchone()
        check(not constrained, "joint_terms_required")


def record(result, terms):
    check(result.status != "待算", "joint_pending")
    check(result.status == "可行" and result.witness, "joint_infeasible")
    return dict(input=result.fingerprint, terms=asdict(terms), witness=asdict(result.witness))


def verify(graph, problem, terms, data):
    """Only integer verification here. Both the source digest and the actual assignment matter."""
    if terms is None:
        check(not problem.coupled and data is None, "joint_changed")
        return
    check(data and data["terms"] == asdict(terms), "joint_changed")
    raw = data["witness"]
    a = raw["allocation"]
    allocation = (
        None if a is None else Allocation(tuple(a["assigned"]), tuple(Leg(**v) for v in a["legs"]))
    )
    witness = joint.Witness(
        tuple(raw["words"]),
        tuple(raw["ends"]),
        tuple(joint.Point(**v) for v in raw["events"]),
        allocation,
    )
    result = joint.Result("可行", data["input"], witness)
    check(
        result.current(problem, terms) and joint.verify(graph, problem, terms, witness),
        "joint_changed",
    )
    return witness
