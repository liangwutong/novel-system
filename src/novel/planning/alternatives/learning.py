"""G08 leaves the book once. Only linked, re-authorized positions return, never a rationale."""

import json
from dataclasses import asdict, dataclass, replace
from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.learning.compose import Composer, Link, Offer, Target
from novel.learning.question import Topic, choose
from novel.learning.receipts import Context, Ledger, Provenance
from novel.planning.actions import ResultRef
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


@dataclass(frozen=True)
class Examples:
    links: tuple[Link, ...]
    offers: tuple[Offer, ...]
    sources: tuple[Provenance, ...]
    prohibited: tuple[str, ...] = ()


def impacts(g):
    """Count distinct dependent actions, including downstream transitive dependencies."""
    reachable = {n: set() for n in g.actions}
    for ref, edges in g.reverse.items():
        if isinstance(ref, ResultRef) and ref.version == g.version:
            reachable[ref.action].update(i for i, *_ in edges)
    for n, m in g.before.items():
        reachable[n].add(m)
    for n in reversed(g.order):
        for later in tuple(reachable[n]):
            reachable[n].update(reachable[later])
    return {n: len(d) for n, d in reachable.items()}


def topic(plan, inputs, g, source, restricted, original):
    archive = inputs if plan.card == "P01" else inputs.opening
    parent = Request(
        plan.book,
        "planning",
        inputs.parent,
        "study",
        inputs.snapshot,
        dict(basis=inputs.basis, origin=g.digest),
    )
    limits = Block(
        "外查限制",
        "只交匿名处境、写法问题、需读范围与回避条件。不得透露专名、案情或照录原句。",
        source,
        "private",
    )
    basis = tuple(
        Block("本书依据", c.quote, c, "private") for n in archive.required for c in archive.proof[n]
    )
    terms = tuple(dict.fromkeys((*restricted, *(x.spelling for x in archive.plan.mentions))))

    def proposals():
        weight = impacts(g)
        for n, a in g.actions.items():
            room = a.可改范围
            if not (room.办法 or room.对象 or room.执行者):
                continue
            task = Block("任务", a.行动.描述, source, "private")
            yield Topic(
                parent,
                f"{plan.card}_{g.version}_{n}",
                "开书" if plan.card == "P01" else "开卷",
                "规划",
                plan.label,
                0 if plan.card == "P01" else inputs.window[0],
                inputs.snapshot.last_chapter,
                0,
                task,
                basis or (replace(task, slot="本书依据"),),
                Block("可变处", canonical(room.model_dump()), source, "private"),
                limits,
                terms,
                impact=weight[n],
            )

    selected = choose(proposals())
    if not selected:
        return None
    # Reopen an already issued question against its original, frozen material.
    if plan.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM learning_questions WHERE book_id=? AND topic=?",
            (plan.book, selected.scope()),
        ).fetchone()
    ):
        return selected
    context = (
        "首案的全书方向：" + original.全书方向
        if plan.card == "P01"
        else "首案的卷内难题：" + original.本卷问题与各方选择.问题
    )
    direction = Block("本书依据", context + "。仅供判断选材，不得照录。", source, "private")
    return replace(selected, basis=(*selected.basis, direction))


def release(plan, desk, t, next_task):
    if not t:
        return None
    p = desk.access(t)
    if not p or not p.queries or not p.reads:
        desk.decide(t)
        return None
    row = plan.db.read(
        lambda c: c.execute(
            "SELECT scope,review_task FROM learning_questions WHERE book_id=? AND topic=?",
            (plan.book, t.scope()),
        ).fetchone()
    )
    if row and row["scope"] != t.scope(p):
        return None
    if not row:
        desk.open(t, plan._claim(t.parent.task_id), next_task())
    reply = desk.decide(t)
    check(reply["决定"] != "先查本书", "book_lookup_required")
    if reply["决定"] != "请求范例":
        return None
    task = row and row["review_task"]
    if (
        desk.review(t, None if task else plan._claim(t.parent.task_id), task or next_task())
        == "可发送"
    ):
        return desk.release(t)


def package(flow, raw, examples, task, version, step):
    plan, t, inputs = flow.plan, flow.topic, flow.inputs
    gw = plan.gateway
    identity = sha256(raw).hexdigest()
    req = Request(
        plan.book,
        "planning",
        task,
        f"alternate_{task}",
        inputs.snapshot,
        dict(basis=inputs.basis, identity=identity, version=version),
        parent=inputs.parent,
    )
    key = RoundKey(plan.card, "alternate")
    profile = plan.profiles.get((plan.card, "alternate"))
    schema = ReplySchema(key, flow.module.Proposal, route=gw.route_for(key, profile))
    receiver = plan.receivers.get(
        (plan.card, "alternate"), replace(plan.receivers[plan.card], provider=schema.route.provider)
    )
    check(
        receiver.role == key.card and receiver.provider == schema.route.provider,
        "independent_receiver",
    )
    permit = flow.desk.access(t)
    question = plan.db.read(
        lambda c: c.execute(
            "SELECT task_id FROM learning_questions WHERE book_id=? AND scope=? AND released=?",
            (plan.book, t.scope(permit), raw),
        ).fetchone()
    )
    check(question, "wrong_question")
    inquiry = Block(
        "问题",
        json.loads(raw)["眼前写法"],
        RecordRef(plan.book, "学习分流", question[0], 1),
        "private",
    )
    base = list(flow.module.blocks(inputs, dict(mode="main"), ()))
    scope = json.loads(base[0].text)
    base[0] = replace(base[0], text=canonical(dict(scope, 模式="alternate")))
    blocks = (*base, inquiry)
    job = Job(
        req,
        schema,
        blocks,
        receiver,
        "planning",
        t.viewpoint,
        t.cutoff,
        t.moment,
        reviewer=flow.desk.auditor,
        chapter=t.chapter,
        step=step,
        budget=plan.budget,
        profile=profile,
        optional=True,
    )
    target = Target(
        job, identity, examples.offers, original=t.choice.source, prohibited=examples.prohibited
    )
    composer = Composer(gw.authority, resolve=lambda *_: target, learned=lambda _: examples.links)
    result = composer.prepare(req, key)
    selected = tuple(x for link in result.links for x in examples.sources if x.ref == link.ref)
    check(
        tuple(x.ref for x in selected) == tuple(link.ref for link in result.links), "missing_source"
    )
    check(
        plan.comparison
        and all(
            any(
                s.ref.version == x.ref.version
                and s.ref.stamp == x.comparison.fingerprint
                and s.selection.grant == x.comparison
                and s.selection.bounds.covers(part.bounds)
                for s in plan.comparison.sources
            )
            for x in selected
            for part in result.compiled.reading.selections
            if part.grant.catalog == x.ref.version
        ),
        "missing_comparison_source",
    )

    def context(_):
        check(flow.desk.access(t) == permit, "permission_changed")
        return Context(t, permit, flow.original.version, t.decision, selected)

    ledger = Ledger(gw, composer, context=context, comparison_reader=plan.comparison.checks.library)
    return result, ledger, selected


def resume(trace, package, sources):
    # A sent proposal keeps its evidence even when its discovery index is retired.
    # Package pins the links and example grants. Ledger.compare reopens the exact cuts.
    check(
        trace.task == package.job.request.task_id
        and trace.attempt == package.job.attempt
        and trace.manifest["package"] == package.fingerprint
        and len(trace.sources) == len(sources),
        "reading_changed",
    )
    for saved, source in zip(trace.sources, sources, strict=True):
        prefix = source.prefix
        check(
            saved["version"] == source.ref.version
            and saved["comparison"] == source.comparison.fingerprint
            and saved["search"] == source.search
            and saved["batch"] == source.index
            and saved["evidence"]["family"] == source.family
            and saved["evidence"]["prefix"] == ([asdict(prefix[0]), prefix[1]] if prefix else None),
            "reading_changed",
        )
