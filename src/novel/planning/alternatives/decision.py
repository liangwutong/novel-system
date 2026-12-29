"""Freeze a ballot after independent P02, joint and C08 checks. Publish one version."""

from dataclasses import dataclass, replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.learning.receipts import Adoption
from novel.library.alignment import Case, Variant
from novel.library.review import Issue, Review
from novel.library.review.protocol import bounds
from novel.planning import book, joint
from novel.planning.comparison import Comparison
from novel.planning.joint import bridge
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import Verdict, decide, distinct, mapping, outline


def _candidate(f, last):
    if f.module is book:
        return f.plan.db.read(lambda c: book.ledger.candidate(c, f.inputs, through=last))
    return f.plan.db.read(
        lambda c: f.module.ledger.recover(c, f.inputs, approval=True, through=last)
    )


@dataclass(frozen=True)
class Checked:
    candidate: object
    proof: joint.Result
    port: Comparison
    material: object
    result: object

    @property
    def pin(self):
        return (
            self.candidate.digest,
            book.digest(self.candidate.review.model_dump()),
            self.candidate.graph.version,
            self.proof.fingerprint,
            self.result.key,
        )


def _terms(f, candidate):
    if f.plan.terms is not None:
        check(not f.terms, "ambiguous_joint_terms")
        stage = "D09" if f.module is book else "D10"
        graph = candidate.graph if f.module is book else f.inputs.book.graph
        return bridge.read(stage, graph, candidate.trial.problem, candidate, f.plan.terms)
    return f.terms(candidate) if f.terms else joint.Terms()


def _inspect(f, source, turns, receipts=()):
    indexes = [
        n
        for n, t in enumerate(turns, 1)
        if t.scope.get("source") == source and t.scope["mode"] == f.plan.level
    ]
    check(turns[source - 1].decision["next"] != "pending", "joint_pending")
    if not indexes or turns[indexes[-1] - 1].decision["next"] != "comparison":
        return None
    selected = _candidate(f, indexes[-1])
    check(selected.source == source, "wrong_plan_review")
    problem = selected.trial.problem
    g = selected.graph if f.module is book else f.inputs.book.graph
    terms = _terms(f, selected)
    proof = joint.solve_prepared(g, problem, terms)
    check(proof.status != "待算", "joint_pending")
    base = f.plan.comparison
    check(isinstance(base, Comparison), "comparison_required")
    check(
        all(s.selection.grant.subject == f.plan.db.identity.subject for s in base.sources),
        "comparison_subject",
    )
    port = Comparison(
        base.store,
        base.checks,
        base.sources,
        background=base.background,
        receipts=(*base.receipts, *receipts),
        names=base.names,
    )
    evidence = f.module.material(selected, f.inputs)
    result = port.check(evidence)
    check(result.checked and not result.pending and not result.gaps, "comparison_unconfirmed")
    if not result.passed or proof.status == "无解":
        return None
    check(
        proof.current(problem, terms)
        and joint.verify(g, problem, terms, proof.witness)
        and port.confirm(evidence, result),
        "invalid_plan_proof",
    )
    return Checked(selected, proof, port, evidence, result)


def _blocks(f, rows):
    p = f.plan
    i = f.inputs if f.module is book else f.inputs.opening
    originals = tuple(book.blocks(i, dict(mode="main"), ()))
    ref = RecordRef(p.book, "规划比较", f.inputs.parent, 1)
    yield Block("层级", p.label, ref, "private")
    for b in originals:
        if b.slot in ("委托", "意图"):
            yield b
        if b.slot in ("开场", "条件", "责任清单"):
            yield replace(b, slot="起点" if b.slot == "开场" else "硬边界")
    if f.module is not book:
        for b in f.module.blocks(f.inputs, dict(mode="main"), ()):
            if b.slot in ("全书计划", "期限", "篇幅", "开篇或交接"):
                yield replace(b, slot="起点" if b.slot == "开篇或交接" else "硬边界")
    yield Block("匿名双案", canonical(dict(甲=rows[0], 乙=rows[1])), ref, "private")


def _row(c, key):
    return c.execute(
        "SELECT * FROM alternative_ballots WHERE book_id=? AND parent=?", key
    ).fetchone()


def _ballot(f, pair):
    p = f.plan
    row = p.db.read(lambda c: _row(c, f.key))
    task = row["task_id"] if row else f.next_task()
    first = mapping(task)
    rows = tuple(outline(pair[x].candidate.proposal) for x in (first, 1 - first))
    basis = book.digest([x.pin for x in pair])
    req = Request(
        p.book,
        "planning",
        task,
        f"decision_{task}",
        f.inputs.snapshot,
        dict(basis=basis, first=first),
        parent=f.inputs.parent,
    )
    key, profile = RoundKey("P09"), p.profiles.get("P09")
    route = p.gateway.route_for(key, profile)
    receiver = p.receivers.get(
        "P09", replace(p.receivers["P02"], role="P09", provider=route.provider)
    )
    job = Job(
        req,
        ReplySchema(key, Verdict, route=route),
        tuple(_blocks(f, rows)),
        receiver,
        "planning",
        p.label,
        f.inputs.snapshot.last_chapter,
        0,
        budget=p.budget,
        profile=profile,
    )
    packet = p.gateway.prepare(job).frozen.fingerprint
    if not row:
        f.enroll(
            "ballot_open",
            (
                graph.Task(
                    task, "check", req.expected.snapshot_id, "匿名择案", "P09", parent=req.parent
                ),
            ),
            packet,
            lambda c: c.execute(
                """INSERT INTO alternative_ballots
                 (book_id,parent,task_id,first,basis,packet) VALUES(?,?,?,?,?,?)""",
                (*f.key, task, first, basis, packet),
            ),
        )
        row = p.db.read(lambda c: _row(c, f.key))
    check((row["packet"], row["basis"], row["first"]) == (packet, basis, first), "ballot_drift")
    if not row["response"]:

        def validate(answer):
            try:
                decide(rows, first, answer)
                return True
            except ValueError:
                return False

        def write(c, head, accepted, ref):
            check(_row(c, f.key) == row, "ballot_drift")
            c.execute(
                "UPDATE alternative_ballots SET response=?,result_ref=? WHERE book_id=? AND parent=?",
                (canonical(accepted.value.model_dump()), ref, *f.key),
            )
            return Change(head, (RecordRef(p.book, "择案", task, 1),))

        submit(p.gateway, job, p._claim, expected=packet, check=validate, write=write)
        row = p.db.read(lambda c: _row(c, f.key))
    reply = Verdict.model_validate_json(
        p.db.read(lambda c: journal.selected(c, p.book, task, row["result_ref"], key))
    )
    check(canonical(reply.model_dump()) == row["response"], "ballot_drift")
    return row, decide(rows, first, reply)


def _source_review(f, prior, readings, index, doubt, ballot):
    """The comparison target is a real C08 line and the actually read G13 windows."""
    worker = prior.port.checks.review
    check(worker and readings, "source_review_required")
    verdict = Verdict.model_validate_json(ballot["response"])
    anchor = (verdict.甲的依据 if index == ballot["first"] else verdict.乙的依据).引句
    local = [i for i, a in enumerate(prior.material.actions) if a.行动.描述 == anchor]
    check(len(local) == 1, "ambiguous_anchor")
    n = local[0]
    request = prior.port._latest[1]
    names = (prior.material.actions[n].行动.简称,)
    passed = True
    for reading in readings:
        s = next(
            (
                s
                for s in prior.port.sources
                if s.ref.stamp == reading.selections[0].grant.fingerprint
            ),
            None,
        )
        check(s, "source_review_required")
        variant = Variant(s.ref, reading.citations, (reading,))
        issue = Issue(
            book.digest((ballot["result_ref"], s.ref.version)),
            prior.candidate.digest,
            Case("action", s.prepared.edition.group, (request.steps[n].evidence,), (variant,)),
            variant,
            doubt + "\n" + request.context,
            request.independent,
            request.commission,
            names,
            mode="plan",
        )
        review = worker(issue, tuple(map(bounds, variant.external)))
        check(isinstance(review, Review) and review.service is f.plan.service, "wrong_review_scope")
        answer = review.run(issue)
        check(answer.status in ("clear", "rewrite", "replan"), "source_review_required")
        f.extra.append(answer.task_id)
        passed &= answer.status == "clear"
    return passed


def _recheck(f, target, prior, learned, ballot):
    """Reread only the questioned plan. Do not send its rival or the other source."""
    index, kind, doubt = target
    p = f.plan
    source = prior.candidate.source
    if kind == "P02":
        turns = p.db.read(f.history)
        if not turns[-1].scope.get("doubt"):
            step = len(turns) + 1
            proposal = turns[source - 1]
            scope = dict(
                mode=p.level,
                source=source,
                proposal=proposal.ref,
                provider=p.receivers["P02"].provider,
                version=proposal.version,
                basis=f.inputs.basis,
                doubt=doubt,
                ballot=ballot["task_id"],
            )
            existing = p.db.read(
                lambda c: c.execute(
                    "SELECT task_id FROM tasks WHERE book_id=? AND parent=? AND scope='重核本案'",
                    f.key,
                ).fetchone()
            )
            if not existing:
                task = f.next_task()
                packet = p.gateway.prepare(p._job(task, scope, f.inputs, turns)).frozen.fingerprint
                f.enroll(
                    "plan_recheck",
                    (
                        graph.Task(
                            task,
                            "check",
                            f.inputs.snapshot.snapshot_id,
                            "重核本案",
                            "P02",
                            parent=f.inputs.parent,
                        ),
                    ),
                    packet,
                    lambda c: f.insert(c, step, task, scope, packet),
                )
            p.execute(step)
        last = p.db.read(f.history)[-1]
        check(
            last.scope.get("doubt") == doubt
            and last.scope.get("ballot") == ballot["task_id"]
            and last.scope["source"] == source,
            "recheck_drift",
        )
    elif not _source_review(f, prior, learned[3], index, doubt, ballot):
        return None
    return _inspect(f, source, p.db.read(f.history), learned[3] if index else ())


class Decision:
    def __init__(self, f, pair, chosen, ballot, learned, reason):
        self.flow, self.pair, self.chosen, self.ballot = f, pair, chosen, ballot
        self.learned = learned
        self.port = pair[chosen].port
        self.result = pair[chosen].result
        self.turns = f.plan.db.read(f.history)
        self.branch = f.plan.db.read(f._row)
        self.audit = dict(
            selected=chosen,
            reason=reason,
            extra=f.extra,
            proposals=[(x.version, x.decision["digest"]) for x in self.turns if x.version],
            checks=[x.pin if x else None for x in pair],
            ballot=dict(task=ballot["task_id"], first=ballot["first"], ref=ballot["result_ref"])
            if ballot
            else None,
        )

    def current(self, c):
        f = self.flow
        check(
            f.history(c) == self.turns
            and f._row(c) == self.branch
            and _row(c, f.key) == self.ballot,
            "decision_changed",
        )
        if self.ballot:
            row = graph.current(c, f.plan.book, self.ballot["task_id"])
            check(
                row["state"] == "done" and row["result_ref"] == self.ballot["result_ref"],
                "ballot_drift",
            )
        for task in f.extra:
            check(graph.current(c, f.plan.book, task)["state"] == "done", "review_revoked")
        for x in self.pair:
            if not x:
                continue
            if f.plan.terms is not None:
                check(
                    x.proof.current(x.candidate.trial.problem, _terms(f, x.candidate)),
                    "joint_changed",
                )
            if not x.port.fence(c, x.material, x.result):
                return False
        return True

    def choose(self, c, plan):
        if self.chosen:
            ledger, packet, step, readings = self.learned
            f = self.flow
            ref = f.ref(step)
            deps = tuple((r.selections[0].grant.catalog, ref) for r in readings)
            basis = (
                RecordRef(f.plan.book, "择案", self.ballot["task_id"], 1)
                if self.ballot
                else f.ref(self.pair[1].candidate.last)
            )
            ledger.selection = lambda *_: Adoption(ref, plan, basis, deps)
            ledger.choose(packet, connection=c)


def approve(f, learned, request_id):
    f.extra = []
    p = f.plan
    turns = p.db.read(f.history)
    turns = [t for t in turns if not t.scope.get("doubt")]
    a = _inspect(f, f.source, turns)
    b = _inspect(f, learned[2], turns, learned[3]) if learned else None
    pair = [a, b]
    check(a or b, "replan_required")
    choice = int(not a)
    ballot = None
    reason = "single"
    if a and b:
        if f.biased:
            reason = "position_bias"
        elif distinct(a.candidate.proposal, b.candidate.proposal):
            reason = "comparison"
            ballot, choice = _ballot(f, pair)
            if isinstance(choice, tuple):
                reason = choice[1]
                index = choice[0]
                pair[index] = _recheck(f, choice, pair[index], learned, ballot)
                choice = int(not pair[0])
        else:
            reason = "equivalent"
    decision = Decision(f, pair, choice, ballot, learned, reason)
    selected = pair[choice]
    return p._approve(
        f.inputs,
        selected.candidate,
        request_id,
        selected.material,
        f.module.ledger.adopt,
        decision=decision,
    )
