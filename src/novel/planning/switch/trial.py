"""N11. Build a private, immutable trial and check a witness independently at publication."""

from dataclasses import dataclass, replace

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import continuity
from novel.planning import book, bounds, impact, joint, replan, volume
from novel.planning.actions import ResultRef
from novel.planning.book.materials import digest, specification
from novel.planning.book.protocol import project
from novel.planning.joint import bridge
from novel.planning.volume.constraints import _honor, inherit
from novel.planning.volume.protocol import bindings
from novel.workflow import graph

from . import patch


@dataclass(frozen=True, repr=False)
class Staged:
    case: replan.Case
    book: book.Adopted
    volume: volume.Adopted
    problem: bounds.Problem
    follow: tuple[tuple[int, int], ...]
    digest: str
    disabled: tuple[tuple[int, int], ...]
    resources: bool


def _bindings(plan, changes, follow, actual):
    """Project the unmodified slot assignments onto the new graph. Never infer a fulfilment."""
    g, upper = plan.graph, plan.book.graph
    needed = {d.id: d for d in plan.duties}
    slots = bindings(plan.proposal, needed, plan.window)
    ids = {a.行动.简称: i for i, a in g.actions.items()}
    where = {
        ids[a.行动.简称]: (ch.章号, j)
        for ch in plan.proposal.近期行动
        for j, a in enumerate(ch.有序行动)
    }
    spans = []
    carried = {}
    records = {r.id: r for r in upper.memory.records}
    for n, duty in needed.items():
        pos, label = slots[n]
        parent = upper.version, duty.action
        local = (g.version, ids[label]) if label else None
        if local in changes:
            follow.add(parent)
        if parent in changes and local:
            follow.add(local)
        if duty.kind == "准备":
            if label:
                basis = g.actions[ids[label]].依据
                check(
                    not any(f"要求{r}" in basis for r in duty.requirements)
                    and not any(
                        x.startswith(f"上案:{upper.version}:{duty.action}:") for x in basis
                    ),
                    "prep_as_delivery",
                )
            continue
        if label:
            carried[duty.action] = ids[label]
            _honor(
                upper, duty.action, g.actions[ids[label]], plan.book.proposal.要求落实表, records
            )
        spans.append(
            bounds.Span(duty.action, 0, pos if label else plan.window[-1] + 1, pos, "本卷安排")
        )
    inherit(upper, g, carried, where, actual, plan.window[0])
    return where, tuple(spans)


def _routes(report, changes, local, where):
    """Never borrow a satisfied term from another route. A later result cannot support an earlier slot."""
    disabled = []
    for key, new in changes.items():
        if new is None:
            continue
        v, i = key
        check(
            key in report.actions and i not in report.index.graphs[v].pending,
            "unbound_switch_action",
        )
        options = report.index.graphs[v].routes[i]
        viable = not options
        for j, path in enumerate(options, 1):
            for k, dep in enumerate(path, 1):
                state = report.terms[v, i, j, k].status
                if state == "满足":
                    continue
                src = dep.source
                if (
                    state == "等待"
                    and isinstance(src, ResultRef)
                    and src.version == v
                    and dep.condition == "无"
                    and (v != local or src.action in where and where[src.action] < where[i])
                ):
                    continue
                if v != local:
                    disabled.append((i, j))
                break
            else:
                viable = True
        check(viable, "failed_switch_premise")
    return tuple(sorted(disabled))


def stage(c, store, case, draft) -> Staged:
    s = case.snapshot
    check(replan.prepare(c, store, s, case.lock) == case, "changed_replan_case")
    check(
        isinstance(draft, replan.Draft) and replan.restore(c, case).result == draft,
        "changed_replan_turn",
    )
    changes = draft.changes
    check(changes and not draft.pending, "unresolved_replan")
    original = volume.results(c, s)
    before = impact.Index((original.book.graph, original.graph))
    parent, upper = patch.apply(original.book.proposal, original.book.graph, changes)
    proposal, group = patch.apply(original.proposal, original.graph, changes)
    revised = replace(
        original.book, proposal=parent, graph=upper, digest=digest(parent.model_dump())
    )
    plan = replace(original, book=revised, proposal=proposal, graph=group)
    chain = continuity.read(c, store, s, receipt=case.lock)
    report = impact.read(c, store, s, case.lock, chain=chain, plan=plan)
    check(
        not (report.failed or report.referrals or report.stopped or report.overdue),
        "failed_switch_premise",
    )
    affected = set(patch.propagate(before, changes))
    proof = chain.last.request.payload["proof"]
    check(proof["counter"] == "正文1" and proof["plan"] == upper.version, "history_needs_recheck")
    actual = dict(proof["actual"])
    where, spans = _bindings(plan, changes, affected, actual)
    disabled = _routes(report, changes, group.version, where)
    follow = tuple(
        sorted(
            (affected & report.actions.keys()) - changes.keys(),
            key=lambda k: (report.index.due.get(k, float("inf")), k),
        )
    )
    spec = specification(
        c.execute(
            "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (s.book_id,)
        ).fetchone()
    )
    base = project(
        parent,
        upper,
        spec,
        prepare=True,
        snapshot=s,
        scope="局部替代",
        locked=proof["words"][: s.last_chapter],
        actual=proof["actual"],
        absent=tuple(i for i in upper.actions if i not in actual),
        last_receipt=case.lock,
    )
    problem = replace(base, spans=(*base.spans, *spans))
    key = fingerprint(
        [case.key, draft.basis, revised.digest, group.digest, problem.fingerprint, follow, disabled]
    )
    resources = bool(proof.get("joint", {}).get("terms", {}).get("resources"))
    return Staged(case, revised, plan, problem, follow, key, disabled, resources)


def _terms(staged, source):
    t = bridge.read("D10", staged.book.graph, staged.problem, staged, source) or joint.Terms()
    check(not staged.resources or t.resources, "joint_terms_required")
    return replace(t, unavailable=tuple(sorted(set(t.unavailable) | set(staged.disabled))))


def solve(staged, terms=None):
    """Run CP-SAT outside the adoption transaction, including a simple single-route revision."""
    live = _terms(staged, terms)
    check(not staged.problem.length_conflict, "joint_infeasible")
    result = joint.solve_prepared(staged.book.graph, staged.problem, live)
    return dict(stage=staged.digest, **bridge.record(result, live))


def verify(c, staged, proof, terms=None):
    """The caller rebuilds stage inside this transaction. No optimizer or transport here."""
    s = staged.problem.snapshot
    check(graph.head(c, s.book_id) == s and proof.get("stage") == staged.digest, "stale_switch")
    live = _terms(staged, terms)
    bridge.continuity(c, "D10", s.book_id, staged.book.graph.version, live)
    bridge.continuity(c, "D12", s.book_id, staged.volume.graph.version, live)
    return bridge.verify(staged.book.graph, staged.problem, live, proof)
