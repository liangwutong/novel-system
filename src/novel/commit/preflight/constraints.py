"""Solve the D08 instance off the write connection. On re-entry, verify one concrete solution."""

from dataclasses import dataclass

from novel.core.material.model import check
from novel.planning import bounds, joint
from novel.planning.joint import bridge


@dataclass(frozen=True)
class Decision:
    status: str
    proof: dict | None = None
    conflict: bounds.Conflict | None = None
    reasons: tuple = ()


def _basis(p):
    return dict(
        input=p.fingerprint,
        counter=p.counter_version,
        plan=p.version,
        actual=p.actual,
        limits=tuple((r.owner, r.anchor, r.low, r.high) for r in p.length_rules),
    )


def decide(p, size, *, graph=None, terms=None):
    trial = bounds.evaluate(p, size)
    if terms is not None and not p.missing and trial.status != "无解":
        result = joint.solve_prepared(graph, p, terms)
        if result.status != "可行":
            return Decision(result.status, reasons=result.reasons or ("联合约束",))
        w = result.witness
        return Decision(
            "可行",
            dict(
                _basis(p),
                words=w.words,
                positions=tuple(e.chapter for e in w.events),
                joint=bridge.record(result, terms),
            ),
        )
    if trial.status == "待算":
        return Decision("待算", reasons=p.missing + p.coupled)
    if trial.status == "无解":
        return Decision(
            "无解",
            conflict=trial.lengths.conflict,
            reasons=trial.schedule.cycle if trial.schedule else (),
        )
    witness = trial.schedule.witness
    return Decision(
        "可行",
        dict(
            _basis(p),
            words=trial.lengths.witness,
            positions=tuple(witness[i] for i in range(1, size + 1)),
        ),
    )


def verify(p, size, proof, *, graph=None, terms=None):
    layout = p.layout
    check(
        p.candidate is not None
        and not (p.missing or p.length_conflict)
        and proof
        and all(proof.get(k) == v for k, v in _basis(p).items()),
        "trial_changed",
    )
    words = proof.get("words", ())
    positions = proof.get("positions", ())
    w = bridge.verify(graph, p, terms, proof.get("joint"))
    if w:
        check(words == w.words and positions == tuple(e.chapter for e in w.events), "joint_changed")
        return
    # Rebuild the complete forecast from verified inputs. Matching a range would let
    # tampered future figures through, or veto a legitimate observed prefix.
    actual = (*p.locked, p.candidate)
    forecast = bounds.lengths(layout, locked=p.locked, candidate=p.candidate)
    check(
        len(words) == len(layout.chapters)
        and all(type(n) is int and n >= 0 for n in words)
        and words[: len(actual)] == actual
        and words == forecast.witness
        and forecast.book.contains(sum(words)),
        "wrong_length_proof",
    )
    start = 0
    for end, expected in zip(layout.ends, forecast.volumes, strict=True):
        check(expected.contains(sum(words[start:end])), "wrong_volume_proof")
        start = end
    check(
        len(positions) == size and all(type(n) is int and 1 <= n <= len(words) for n in positions),
        "wrong_position_proof",
    )
    values = (0, *positions)
    for edge in p.spans:
        d = values[edge.lhs] - values[edge.rhs]
        check(
            (edge.low is None or edge.low <= d) and (edge.high is None or d <= edge.high),
            "wrong_position_proof",
        )
