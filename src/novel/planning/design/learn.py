"""Only a released G08 envelope reaches study(). References never enter P06."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256

from novel.core.material import RecordRef
from novel.gateway.tools.protocol import require
from novel.learning.compose import Composer, KeepOriginal, Offer, Target
from novel.learning.question import Desk, Topic
from novel.learning.receipts import Context, Ledger, Provenance
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import protocol
from .work import Work, saved, state


@dataclass(frozen=True)
class Reading:
    offers: tuple[Offer, ...]
    learned: Callable
    sources: tuple[Provenance, ...]
    prohibited: tuple[str, ...] = ()
    comparison_reader: object = None


@dataclass(frozen=True)
class Learning:
    desk: Desk
    study: Callable[[bytes], Reading | None]
    restricted: tuple[str, ...]
    history: tuple[Block, ...] = ()


def _topic(w, original=None):
    s = w.session
    ref = RecordRef(s.book, "专项", w.node.task, w.generation)

    def block(slot, value):
        return Block(slot, canonical(value), ref)

    draft = (
        original.model_dump()
        if original
        else [a["value"] for a in w.results.values() if a["role"] == "P05" and not a["empty"]]
        or s.brief.independent
    )
    require(draft, "no_original")
    return Topic(
        w.request("study", own=True),
        w.data["问题"],
        "重大专项",
        "规划",
        s.view.address or "规划视角",
        s.chapter or 0,
        s.view.cutoff,
        s.view.day or 0,
        block("任务", w.data["问题"]),
        (block("本书依据", draft), *(Block("本书依据", q.quote, q) for q in w.evidence.values())),
        block("可变处", w.data["影响范围"]),
        block("外查限制", "仅限匿名问题，不交本书身份、原文与安排。"),
        w.owner.learning.restricted,
        triggered_by="P04" if w.node.role == "L04" else "默认",
        event={"多线汇合": "汇合"}.get(w.state.impact, w.state.impact),
    )


def _ask(w, topic):
    s = w.session
    desk = w.owner.learning.desk
    require(desk.service is s.service, "wrong_service")
    permit = desk.access(topic)
    if not permit or not permit.queries or not permit.reads:
        return None

    def current(c):
        w.live(c)
        return c.execute(
            "SELECT review_task FROM learning_questions WHERE book_id=? AND scope=?",
            (s.book, topic.scope(permit)),
        ).fetchone()

    old = s.db.read(current)
    if not old:
        desk.open(topic, s._claim(w.node.task), w.request("L04").task_id)
    reply = desk.decide(topic)
    if reply["决定"] == "先查本书":
        return reply
    if reply["决定"] != "请求范例":
        return None
    old = s.db.read(current)
    lease = None if old["review_task"] else s._claim(w.node.task)
    verdict = desk.review(topic, lease, w.request("anonymous").task_id)
    return desk.release(topic) if verdict == "可发送" else None


def select(w):
    if not w.owner.learning:
        return w.finish(None)
    used = [i for i, r in w.results.items() if r["role"] == "P05" and not r["empty"]]
    topic = _topic(w)
    raw = _ask(w, topic)
    if isinstance(raw, dict):
        # An optional L04 item has no book-search grant. Return the actual gap.
        return w.finish(None, missing=[raw["问题"]])
    if not raw:
        return w.finish(None)
    if used:
        original = protocol.Proposal.model_validate(w.results[used[0]]["value"])
        merged = _merge(w, original, topic, raw)
        if not w.reading:
            return w.finish(None)
        require(used[0] in merged.成立条件.采用子项, "missing_original_link")
        return merged
    return w.finish(dict(状态="已批准匿名请求"))


def _explicit(w, i):
    s = w.session
    node = w.owner.nodes[i]

    def recover(c):
        row = saved(c, w.owner, node)
        prior = {k: saved(c, w.owner, w.owner.nodes[k]) for k, _ in row["pins"]}
        return Work(
            w.owner,
            node,
            row["generation"],
            state(c, w.owner, node),
            prior,
            c.execute(
                "SELECT inputs FROM design_work WHERE book_id=? AND node=? AND generation=?",
                (s.book, node.task, row["generation"]),
            ).fetchone()[0],
        )

    return _topic(s.db.read(recover))


def integrate(w, original):
    learning = w.owner.learning
    if not learning:
        return original
    explicit = [i for i, r in w.results.items() if r["role"] == "L04" and not r["reading"]]
    if explicit:
        active = next((i for i in explicit if not w.results[i]["empty"]), None)
        if active is None:
            return original
        topic = _explicit(w, active)
        raw = learning.desk.release(topic)
    else:
        topic = _topic(w, original)
        raw = _ask(w, topic)
    if isinstance(raw, dict):
        reason = "missing_evidence"
        if w.session.brief.topic:
            outcome = w.lookup(raw["问题"], raw["对象"])
            if outcome.action == "proceed":
                return original
            if outcome.action == "hold":
                reason = "inquiry_missing"
        if w.data["是否可跳过"] and reason != "inquiry_missing":
            reason = None
        return w.finish(None, blocked=reason, missing=[raw["问题"]])
    if not raw:
        return original
    value = _merge(w, original, topic, raw)
    if explicit and w.reading:
        require(active in value.成立条件.采用子项, "missing_learning_link")
    return value


def _merge(w, original, topic, raw):
    learning = w.owner.learning
    s = w.session
    gw = s.gateway
    grant = learning.desk.access(topic)
    require(grant and learning.desk.release(topic) == raw, "changed_permission")
    reading = learning.study(raw)
    if not reading or not reading.offers:
        return original
    job = replace(protocol.build(w, w.request("merge"), original), reviewer=learning.desk.auditor)
    ref = next(b.source for b in job.blocks if b.slot == "本案")
    target = Target(
        job, sha256(raw).hexdigest(), reading.offers, original=ref, prohibited=reading.prohibited
    )
    composer = Composer(gw.authority, resolve=lambda *_: target, learned=reading.learned)
    try:
        package = composer.prepare(job.request, job.schema.key)
    except KeepOriginal:
        return original
    if not package.links:
        return original
    by_ref = {p.ref: p for p in reading.sources}

    def context(fresh):
        require(learning.desk.access(topic) == grant, "changed_permission")
        return Context(
            topic, grant, w.generation, s.brief.objective, tuple(by_ref[x.ref] for x in fresh.links)
        )

    ledger = Ledger(gw, composer, context=context, comparison_reader=reading.comparison_reader)

    def send(target, stamp, check, write):
        require(ledger.stage(package) == stamp, "wrong_packet")
        req = replace(w.request("W01"), parent=job.request.task_id)
        review = gw.approval.prepare(
            gw,
            req,
            (target,),
            limits=Block("限制", "只读写法，禁止带入外书身份、情节与措辞。", ref),
            basis=Block(
                "私有依据", canonical(w.state.keep or w.data["核验条件"]), ref, scope="private"
            ),
            history=learning.history,
        )

        def attach(c, head):
            w.live(c)
            graph.add(
                c,
                s.book,
                s.run_id,
                (
                    graph.Task(
                        req.task_id,
                        "check",
                        head.snapshot_id,
                        review.expected,
                        "W01",
                        parent=req.parent,
                    ),
                ),
            )
            return Change(
                head, (RecordRef(s.book, "专项审件", req.task_id, 1),), successors=(req.task_id,)
            )

        def status(c):
            return c.execute(
                "SELECT state,scope FROM tasks WHERE book_id=? AND task_id=?", (s.book, req.task_id)
            ).fetchone()

        if not s.db.read(status):
            lease = s._claim(req.parent)
            request = replace(
                req, task_id=req.parent, parent=None, payload={"review": review.expected}
            )
            s.committer.apply(
                "design_review", request, guard=s.service.guard(lease, request), write=attach
            )
        row = s.db.read(status)
        require(row["scope"] == review.expected, "changed_review")
        if row["state"] != "done":
            review.run(gw, s._claim)

        def declined(c):
            verdict = c.execute(
                "SELECT decision FROM send_reviews WHERE book_id=? AND target_task=? AND packet=? ORDER BY review_id DESC LIMIT 1",
                (s.book, req.parent, stamp),
            ).fetchone()
            if verdict and verdict[0] != "可发送":
                require(
                    not c.execute(
                        "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?",
                        (s.book, req.parent),
                    ).fetchone(),
                    "reconcile_required",
                )
                graph.skip(c, s.book, req.parent, "empty")
                return True

        if s.db.write(declined):
            return
        require(ledger.ready(package) == stamp, "changed_packet")
        lease = s._claim(req.parent)
        with s.service.heartbeat(lease):
            gw.dispatch(target, lease, expected=stamp, check=check, write=write)

    return w.call(package.job, dispatch=send) or original
