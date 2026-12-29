"""Resolve each expanded branch against the same frozen parent before the P02 call."""

import json
from copy import copy
from dataclasses import asdict, dataclass, replace

from novel.core.material.model import check
from novel.planning import actions, chapter, joint
from novel.planning.actions.terms import same_outcome
from novel.planning.book.protocol import _require
from novel.planning.chapter import questions
from novel.planning.chapter.protocol import _resolve
from novel.planning.comparison import Comparison
from novel.planning.expand.tables import Table, _edges
from novel.planning.expand.verify import stop_scene
from novel.planning.joint import bridge
from novel.planning.volume.constraints import _sequence
from novel.prompts.compile.model import canonical


@dataclass(frozen=True, repr=False)
class Draft:
    branch: str
    alias: str
    inputs: object
    proposal: chapter.Proposal
    digest: str
    graph: actions.Graph
    trial: object
    origins: dict
    responsibility: dict[str, str]


def audience(p, end=None):
    # One common writing unit may contain several scenes. Retain actual disclosure order.
    scenes = p.场次与候选材料编号[:end]
    materials = {k for s in scenes for k in s.候选材料号 if k.startswith(("M", "R", "Z"))}
    messages = tuple(
        (tuple(sorted(m.听者)), m.可说范围, m.来源 if m.来源 in materials else "行动")
        for s in scenes
        for m in s.新消息
    )
    return materials, messages


def project(c, inputs, pair, branch, version, task, trial, *, stop=None):
    base = Table(pair.base)
    new = Table(branch.proposal)
    check(audience(pair.base) == audience(branch.proposal), "unequal_disclosure")
    positions = {}
    for group in branch.origins:
        for anchor, key in _edges(group):
            positions.setdefault(anchor, []).append(branch.keys[key])
    for key, a in base.actions.items():
        # A split may supply the source in its first step. A scene label alone is not a citation.
        cited = {k for child in positions.get(key, ()) for k in new.actions[child].依据}
        required = {k for k in a.依据 if k in inputs.records}
        check(required <= cited, "missing_action_evidence")
    if inputs.entrance:
        # Rebuilding a trial can split actions, but cannot grant a new use of a private fact.
        allowed = {
            (child, d.引用)
            for key, action in base.actions.items()
            for child in positions.get(key, ())
            for group in action.前提
            for d in group
        }
        check(
            all(
                (key, d.引用) in allowed
                for key, action in new.actions.items()
                for group in action.前提
                for d in group
                if inputs.records.get(d.引用) in inputs.entrance
            ),
            "unequal_disclosure",
        )
    # Pass the old responsibility only to the outcome that actually preserves it.
    labels = {}
    for old, out in base.outcomes.items():
        matches = [n for n in positions.get(old, ()) if same_outcome(out, new.outcomes[n])]
        check(len(matches) == 1, "unclear_responsibility")
        labels[old] = matches[0]
    if stop and stop != pair.base.场次与候选材料编号[-1].停点:

        def prefix(p):
            end = stop_scene(p.场次与候选材料编号, stop)
            active = {k for s in p.场次与候选材料编号[:end] for k in s.候选材料号}
            return audience(p, end), active

        before, left = prefix(pair.base)
        after, right = prefix(branch.proposal)
        check(
            before == after
            and all(
                (base.owners[r] in left) == (new.owners[dest] in right)
                for r, dest in labels.items()
            ),
            "unequal_disclosure",
        )
    rows = []
    for row in inputs.rows:
        if row.要求号 in inputs.position.requirements:
            anchor = f"{base.names[row.行动]}:{row.结果项}"
            key = labels[anchor]
            owner = new.actions[new.owners[key]]
            row = row.model_copy(update=dict(行动=owner.行动.简称, 结果项=int(key.split(":")[1])))
            _require(inputs.archive.records[row.要求号], row, _resolve(owner, inputs))
        rows.append(row)
    local = replace(inputs, rows=tuple(rows))
    seq = []
    for k, a in new.actions.items():
        if inputs.cue:
            a = inputs.cue.remaining(a)
        item = _resolve(a, inputs)
        check(
            not any(f"要求{n}" in item.依据 for n in inputs.position.preparations),
            "prep_as_delivery",
        )
        # Intermediate steps may cite an upstream action as context, without claiming its effects.
        inherited = {
            f"上案:{inputs.position.volume.graph.version}:{inputs.upstream[base.owners[old]]}:{old.split(':')[1]}"
            for old, destination in labels.items()
            if new.owners[destination] == k
        }
        refs = [x for x in item.依据 if not x.startswith("上案:") or x in inherited]
        check(inherited <= set(refs), "missing_action_evidence")
        seq.append(item.model_copy(update=dict(依据=refs or ["拟议"])))
    g = actions.build(
        c,
        inputs.snapshot,
        version,
        seq,
        parents=(inputs.position.volume.graph.version,),
        near=range(1, len(seq) + 1),
    )
    check(
        not _sequence(g, {n: (inputs.position.chapter, n) for n in g.actions}),
        "pending_local_condition",
    )
    material = {x for a in branch.proposal.actions() for x in a.依据}
    material.update(k for s in new.scenes.values() for k in s.候选材料号)
    origins = {k: questions.origin(inputs, k) for k in material if k in inputs.records}
    for k in (*new.actions, *new.options):
        origins[k] = dict(
            alias=k,
            kind="action" if k.startswith("A") else "option",
            number=int(k[1:]),
            version=version,
            proof=branch.digest,
        )
    for q in new.queries.values():
        if q.类别 == "前情疑点":
            check(inputs.records.get(q.关联号) in inputs.valid_facts, "unknown_anchor")
    return Draft(
        f"trial{task}_{branch.name}",
        branch.name,
        local,
        branch.proposal,
        branch.digest,
        g,
        trial,
        origins,
        labels,
    )


@dataclass(frozen=True, repr=False)
class Evidence:
    port: Comparison
    material: object
    result: object
    proof: dict

    @property
    def entry(self):
        return canonical(
            dict(key=self.result.key, sources=[asdict(x) for x in self.result.checked])
        )

    def fence(self, c, p, d):
        graph = d.inputs.position.volume.book.graph
        live = bridge.read("D12", graph, d.trial.problem, d, p.terms) or joint.Terms()
        bridge.continuity(c, "D12", p.book, d.graph.data.parents[0], live)
        bridge.verify(graph, d.trial.problem, live, self.proof)
        check(self.port.fence(c, self.material, self.result), "trial_source_revoked")


def verify(p, d, saved):
    upper = d.inputs.position.volume.book.graph
    problem = d.trial.problem
    terms = bridge.read("D12", upper, problem, d, p.terms) or joint.Terms()
    if saved:
        # A fresh solution need not be the same witness. Recheck the actual prior receipt.
        witness = json.loads(saved["witness"])
        check(canonical(witness["terms"]) == canonical(asdict(terms)), "joint_changed")
        witness["terms"] = asdict(terms)
    else:
        witness = bridge.record(joint.solve_prepared(upper, problem, terms), terms)
    port = copy(p.comparison)
    check(
        isinstance(port, Comparison)
        and all(x.selection.grant.subject == p.db.identity.subject for x in port.sources)
        and all(x.use.subject == p.db.identity.subject for x in port.receipts),
        "comparison_subject",
    )
    material = chapter.material(d, d.inputs)
    result = port.check(material)
    check(
        result.passed
        and result.candidate == d.digest
        and result.scope == material.scope
        and result.mode == "plan"
        and port.confirm(material, result),
        "comparison_unconfirmed",
    )
    return Evidence(port, material, result, witness)
