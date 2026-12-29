"""Route only approved changes into one P07 revision, then reuse D12's ordinary review."""

from dataclasses import asdict, replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch import DispatchError, Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.learning.receipts import Adoption
from novel.planning import chapter
from novel.planning.book.materials import digest
from novel.planning.comparison import Comparison
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import ballot, merged


def _job(flow, decision, task, basis, using):
    p, i = flow.plan, flow.inputs
    req = Request(
        p.book, "planning", task, f"合流{task}", i.snapshot, dict(basis=basis), parent=i.parent
    )
    blocks = list(chapter.blocks(i, dict(mode="merge"), (), task))
    blocks.append(Block("本案", canonical(flow.original.model_dump()), flow.ref, "private"))
    if decision.status == "alternative":
        # Pass the chosen direction. A02's comparison, source labels and discarded costs stay private.
        scope = flow.common.focus
        changed = flow.pair.alternative.model_dump(exclude={"后续影响", "不确定事项"})
        data = dict(
            范围=scope,
            选中变化=changed,
            保留=decision.keep,
            限制="仅按本案获准处整合一次，原有硬要求与禁令保持。后续设想不作本章结果。",
        )
        blocks.append(
            Block(
                "获准变化或阅读材料",
                canonical(data),
                RecordRef(p.book, "择案范围", i.parent, 1),
                "private",
            )
        )
    key = RoundKey("P07", "merge")
    profile = p.profiles.get(("P07", "merge"), p.profiles.get("P07"))
    view = flow.reading.topic.viewpoint if using else flow.original.场次与候选材料编号[0].视角
    reviewer = flow.reading.desk.auditor if using else p.receivers["W01"]
    return Job(
        req,
        ReplySchema(key, chapter.Proposal, route=p.gateway.route_for(key, profile)),
        tuple(blocks),
        p.receivers["P07"],
        "planning",
        view,
        i.snapshot.last_chapter,
        0,
        reviewer=reviewer,
        chapter=i.position.chapter,
        budget=p.budget,
        profile=profile,
        optional=True,
    )


def _authorize(flow, job, row):
    p = flow.plan
    gw = p.gateway
    reviewer = row["reviewer"]
    if p.db.read(lambda c: graph.current(c, p.book, reviewer)["state"]) != "done":
        ref = RecordRef(p.book, "合流范围", flow.root, 1)
        review = gw.approval.prepare(
            gw,
            replace(job.request, task_id=reviewer, request_id=f"审合流{reviewer}"),
            (job,),
            limits=Block(
                "限制", "仅复核本次规划。获准阅读不能改变本书事实、必要结果或认知范围。", ref
            ),
            basis=Block(
                "私有依据",
                canonical(dict(原案=flow.original.当章作用, 章号=job.chapter)),
                ref,
                "private",
            ),
            profile=p.profiles.get("W01"),
        )
        review.run(gw, p._claim)
    verdict = p.db.read(
        lambda c: c.execute(
            "SELECT decision FROM send_reviews WHERE book_id=? AND target_task=? AND packet=?",
            (p.book, row["task_id"], row["packet"]),
        ).fetchone()
    )
    check(verdict, "missing_review")
    if verdict[0] == "可发送":
        return True
    p.db.write(lambda c: graph.skip(c, p.book, row["task_id"], "empty"))
    return False


def _send(flow, decision, job, row):
    p, i = flow.plan, flow.inputs
    task = row["task_id"]
    scope = dict(
        mode="main",
        basis=i.basis,
        provider=job.receiver.provider,
        version=row["version"],
        merge=task,
    )
    if i.entrance:
        scope["entrance"] = True
    turns = p._history(i)
    step = len(turns) + 1
    check(not turns or (step == 2 and turns[0].version and not flow.pair), "already_merged")
    assessed = None

    def validate(value):
        nonlocal assessed
        try:
            if flow.common:
                acts = [s for s in value.场次与候选材料编号 if flow.common.focus in s.候选材料号]
                target = (
                    flow.pair.alternative
                    if decision.status == "alternative"
                    else flow.pair.original
                )
                check(
                    len(acts) == 1 and acts[0].视角 == target.视角 and acts[0].停点 == target.停点,
                    "outside_boundary",
                )
            assessed = p.db.read(lambda c: chapter._assess(c, i, turns, scope, value))
            return assessed[0]["next"] == "review"
        except ValueError:
            return False

    def write(c, current, accepted, ref):
        check(
            assessed and assessed[0]["digest"] == digest(accepted.value.model_dump()),
            "changed_merge",
        )
        check(merged(c, flow.key) == row, "changed_merge")
        c.execute(
            "INSERT INTO chapter_plan_steps VALUES(?,?,?,?,?,?)",
            (*flow.key, step, task, canonical(scope), row["packet"]),
        )
        saved = chapter.ledger.save(c, current, job.request, step, ref, accepted.value, *assessed)
        return Change(current, (*saved.outputs, RecordRef(p.book, "合流稿", task, 1)))

    submit(p.gateway, job, p._claim, expected=row["packet"], check=validate, write=write)


def _invalid(p, task):
    """Recover a completed, unusable merge even after the process died before skipping it."""

    def discard(c):
        saved = c.execute(
            """SELECT r.status FROM task_calls a JOIN dispatch_replies r
                        USING(book_id,task_id,attempt,result_ref)
                        WHERE a.book_id=? AND a.task_id=? AND a.state='complete'
                        ORDER BY a.attempt DESC LIMIT 1""",
            (p.book, task),
        ).fetchone()
        if saved and saved[0] in ("schema_error", "repair_required"):
            graph.skip(c, p.book, task, "empty")
            return True
        return False

    return p.db.write(discard)


def _merge(flow, decision):
    p, i = flow.plan, flow.inputs
    row = p.db.read(lambda c: merged(c, flow.key))
    if row:
        state = p.db.read(lambda c: graph.current(c, p.book, row["task_id"]))
        if state["state"] == "done":
            if state["outcome"] != "value":
                return None
        elif _invalid(p, row["task_id"]):
            return None
    using = (
        (row is None or row["has_example"])
        and flow.reading is not None
        and bool(flow.reading.request())
    )
    check(not row or bool(row["has_example"]) == bool(using), "reading_changed")
    if not using and decision.status != "alternative":
        check(not row, "missing_direction")
        return None
    basis = digest([flow.basis, asdict(decision)])
    task = row["task_id"] if row else flow.next_task() + 1
    job = _job(flow, decision, task, basis, using)
    package = flow.reading.package(flow.read, job) if using else None
    if package:
        pkg, ledger, sources = package
        job = pkg.job
    elif using:
        check(not row, "reading_changed")
        if decision.status != "alternative":
            return None
        job = _job(flow, decision, task, basis, False)
    pin = p.gateway.prepare_target(job).frozen.fingerprint
    if not row:
        snap = i.snapshot.snapshot_id
        common = dict(parent=i.parent, chapter=i.position.chapter)
        version = p.db.read(flow.fork._version)
        flow.add(
            "merge_open",
            (
                graph.Task(task - 1, "check", snap, "合流审件", "W01", **common),
                graph.Task(task, "plan", snap, "章案合流", "P07.merge", optional=True, **common),
            ),
            pin,
            lambda c: c.execute(
                "INSERT INTO chapter_merges VALUES(?,?,?,?,?,?,?,?)",
                (*flow.key, basis, task - 1, task, int(bool(package)), pin, version),
            ),
            (graph.Edge(task, task - 1),),
        )
        row = p.db.read(lambda c: merged(c, flow.key))
    check(
        row["basis"] == basis and row["packet"] == pin and row["has_example"] == bool(package),
        "merge_changed",
    )
    state = p.db.read(lambda c: graph.current(c, p.book, task))
    if state["state"] != "done":
        if package:
            check(ledger.stage(pkg) == pin, "reading_changed")
        if not _authorize(flow, job, row):
            return None
        if package:
            check(ledger.ready(pkg) == pin, "reading_changed")
        try:
            _send(flow, decision, job, row)
        except DispatchError:
            if not _invalid(p, task):
                raise
            return None
    receipts = ()
    if package:
        trace = ledger.trace(pin)
        check(trace.transport == "complete" and not trace.quarantine, "unverified_delivery")
        receipts = tuple(ledger.compare(pin, x.comparison) for x in sources)
    return row, receipts, ledger if package else None


class Confirm:
    def __init__(self, flow, selected, evidence, merged_info):
        self.flow = flow
        self.row, readings, self.ledger = merged_info
        base = flow.plan.comparison
        self.port = Comparison(
            base.store,
            base.checks,
            base.sources,
            background=base.background,
            receipts=(*base.receipts, *readings),
            names=base.names,
        )
        self.result = self.port.check(evidence)
        self.readings = readings
        self.selected = selected
        self.vote = flow.db.read(lambda c: ballot(c, flow.key))
        self.audit = dict(
            ballot=self.vote["result_ref"] if self.vote else None, packet=self.row["packet"]
        )

    def current(self, c):
        flow = self.flow
        check(
            merged(c, flow.key) == self.row and ballot(c, flow.key) == self.vote, "decision_changed"
        )
        task = self.row["task_id"]
        r = graph.current(c, flow.b, task)
        check(
            r["state"] == "done" and self.selected.graph.version == self.row["version"],
            "stale_merge",
        )
        text = journal.selected(c, flow.b, task, r["result_ref"], RoundKey("P07", "merge"))
        return chapter.Proposal.model_validate_json(text) == self.selected.proposal

    def choose(self, c, plan):
        if not self.ledger:
            return
        ref = RecordRef(self.flow.b, "合流稿", self.row["task_id"], 1)
        deps = tuple((r.selections[0].grant.catalog, ref) for r in self.readings)
        self.ledger.selection = lambda *_: Adoption(ref, plan, self.flow.ref, deps)
        self.ledger.choose(self.row["packet"], connection=c)


def adopt(flow, decision, request_id):
    p = flow.plan
    info = _merge(flow, decision)
    if not info and flow.pair:
        flow.fork._file_original()

    def review():
        while steps := p.schedule():
            check(p.job(steps[0]).schema.key.card == "P02", "unexpected_round")
            p.execute(steps[0])

    review()
    if info:
        turns = p._history(flow.inputs)
        source = turns[turns[-1].scope["source"] - 1]
        if not source.scope.get("merge"):
            info = None  # restored after a prior return to the initial draft
        elif p.status() == "replan":
            check(flow.decide() == decision, "changed_decision")
            if flow.pair:
                flow.fork._file_original()
            else:
                p._enqueue(
                    flow.inputs, turns, dict(mode="chapter", source=1, proposal=turns[0].ref)
                )
            info = None
            review()
    check(p.status() == "comparison", "unapproved_chapter")
    check(flow.decide() == decision, "changed_decision")
    if not info:
        return p.adopt(request_id)
    selected = p.candidate()
    i = flow.inputs
    evidence = chapter.material(selected, i)
    return p._approve(
        i,
        selected,
        request_id or f"chap{i.position.chapter}",
        evidence,
        chapter.ledger.adopt,
        decision=Confirm(flow, selected, evidence, info),
    )
