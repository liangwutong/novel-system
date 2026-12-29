"""Use G08/G09 and H02 results in their original book and current scope."""

from dataclasses import asdict, replace

from novel.core.material.model import check
from novel.memory.inquiry import Topic
from novel.memory.search import Query, _collect
from novel.planning.book.materials import digest
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing.examples import _next, _projection, _scoped, prepare
from novel.writing.questions import lookup


def _reading(unit, run, op, decision, item):
    check(
        run
        and run.examples
        and run.service is unit.work.gateway.service
        and run.examples.desk.service is run.service,
        "wrong_learning_book",
    )

    def state(c):
        finished = c.execute(
            "SELECT parent FROM candidate_handoffs WHERE book_id=? AND original=? LIMIT 1",
            (run.book, unit.writer.request.task_id),
        ).fetchone()
        return run.restore(c, finished[0]) if finished else run._read(c)

    p, view, row, _ = run.db.read(state)
    base = run._plain(p, view, row)
    check(
        base.fingerprint == unit.work.batch.writer_packet and not base.scene.trial,
        "different_writer",
    )
    topic = _projection(run, p, view, row, run.examples.voice)
    parent = replace(topic.parent, task_id=op, request_id=f"选读{decision}")
    choice = replace(topic.choice, text=f"{item.effect}。{item.question}\n{topic.choice.text}")
    topic = replace(
        topic,
        parent=parent,
        decision=f"选例{decision}",
        stage="执笔",
        triggered_by="W03",
        choice=choice,
    )
    return _scoped(run, view, topic), base


def example(unit, run, choice, item):
    topic, base = _reading(unit, run, choice.task, choice.decision, item)
    claim = unit.work.claim
    service = run.examples
    desk = service.desk
    permit = desk.access(topic)
    if not permit or not permit.queries or not permit.reads:
        return claim(), dict(outcome="无命中")
    scope = topic.scope(permit)
    existing = run.db.read(
        lambda c: c.execute(
            "SELECT review_task FROM learning_questions WHERE book_id=? AND scope=?",
            (run.book, scope),
        ).fetchone()
    )
    if not existing:
        desk.open(topic, claim(), _next(run))
    reply = desk.decide(topic)
    if reply["决定"] == "先查本书":
        return claim(), dict(outcome="矛盾", scope=scope, reason="先查本书")
    if reply["决定"] != "请求范例" or reply["需读范围"]["粒度"] not in ("对话", "场景"):
        return claim(), dict(outcome="无命中")
    review = existing and existing[0]
    if not review:
        verdict = desk.review(topic, claim(), _next(run))
    else:
        verdict = desk.review(topic, None, review)
    raw = desk.release(topic) if verdict == "可发送" else None
    if not raw:
        return claim(), dict(outcome="无命中")
    if not service.selector:
        return None, raw
    check(service.rights, "missing_access")
    record = dict(
        topic=topic.scope(),
        scope=scope,
        packet=None,
        task=choice.task,
        decision=choice.decision,
        question=item.question_id,
    )
    selected = prepare(service, run, base, topic, record)
    record.update(
        packet=selected and selected.fingerprint, outcome="充分" if selected else "无命中"
    )
    return claim(), record


def restore_example(unit, run, base, record):
    items = run.db.read(lambda c: lookup(c, unit.work.req, unit.work.batch.packet).items)
    item = next(x for x in items if x.question_id == record["question"])
    topic, _ = _reading(unit, run, record["task"], record["decision"], item)
    check(run.examples.selector and run.examples.rights and record["packet"], "missing_selection")
    target = prepare(run.examples, run, base, topic, record)
    check(target, "changed_example")
    return target


def _receipt(c, search, parent, ticket):
    rows = c.execute(
        """SELECT i.task_id,i.step,i.fingerprint,t.result_ref,i.readings
        FROM inquiry_steps i JOIN tool_rounds t USING(book_id,task_id)
        JOIN dispatch_replies r USING(book_id,task_id,result_ref)
        WHERE i.book_id=? AND i.parent=? AND i.ticket=? AND r.status='accepted'
        ORDER BY i.step""",
        (search.book, parent, ticket),
    ).fetchall()
    check(rows, "missing_inquiry")
    return digest([tuple(r) for r in rows])


def supplement(inquiry, parent, decision, item, writer, lease=None):
    """Only verified H02 spans may become visible prose inputs."""
    ticket = f"执笔查{decision}"
    topic = Topic(
        1,
        item.question,
        item.effect,
        Query(item.subject + " " + item.focus),
        anchors=(item.subject, item.focus),
    )
    result = inquiry.run(parent, ticket, (topic,), lease=lease)
    (answer,) = result.answers
    receipt = inquiry.db.read(lambda c: _receipt(c, inquiry.search, parent, ticket))
    origin = dict(task=parent, ticket=ticket, question=item.question_id, receipt=receipt)
    if result.action in ("hold", "replan") or answer.blocked:
        return dict(**origin, outcome="矛盾", reason=answer.impact)
    if result.action != "reapprove" or not answer.citations:
        return dict(**origin, outcome="部分" if answer.citations else "无命中")
    check(result.readings, "missing_readback")
    if writer.schema.key.card != "W04":
        # A revised paragraph cannot silently grow beyond its assigned range.
        return dict(**origin, outcome="矛盾", reason="修订范围待核")
    attached = result.for_writer(writer)
    positions = {p for r in result.readings for p in r.positions}
    search = inquiry.search

    def bind(c):
        view = search.view(c, parent)
        docs = {search.reopen(c, view, p): p for p in positions}
        selected = attached.blocks[len(writer.blocks) :]
        check(selected and all(b.source in docs for b in selected), "unmatched_quote")
        return dict(
            **origin,
            outcome="充分",
            view=digest(asdict(view)),
            quotes=[[list(docs[b.source]), b.source.sha256] for b in selected],
        )

    return inquiry.db.read(bind)


def recall(unit, choice, item):
    if unit.writer.cutoff == 0:
        return unit.work.claim(), dict(outcome="无命中")
    inquiry = unit.inquiry
    check(inquiry and inquiry.db is unit.work.db, "missing_inquiry")
    started = inquiry.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM inquiry_steps WHERE book_id=? AND parent=?",
            (unit.work.req.book_id, choice.task),
        ).fetchone()
    )
    evidence = supplement(
        inquiry,
        choice.task,
        choice.decision,
        item,
        unit.writer,
        None if started else unit.work.claim(),
    )
    return unit.work.claim(), evidence


def quotes(c, inquiry, writer, proof):
    """Recover after the query parent has finished. Reapply the exact visibility filter."""
    task = proof["task"]
    search = inquiry.search
    view = search.authority(c, graph.current(c, search.book, task))
    check(
        view
        and digest(asdict(view)) == proof["view"]
        and view.snapshot == writer.request.expected
        and (view.address, view.day, view.cutoff)
        == (writer.viewpoint, writer.moment, writer.cutoff)
        and _receipt(c, search, task, proof["ticket"]) == proof["receipt"],
        "changed_visibility",
    )
    selected = {tuple(p) for p, _ in proof["quotes"]}
    docs = _collect(c, view, search.store, 1, view.cutoff, selected)
    additions = []
    for p, stamp in proof["quotes"]:
        q = docs.get(tuple(p))
        check(q and q.sha256 == stamp, "changed_evidence")
        additions.append(Block("本书原段", q.quote, q))
    check(additions, "missing_evidence")
    return replace(writer, blocks=(*writer.blocks, *additions))


def restore_quotes(unit, run, base, proof):
    check(unit.inquiry and unit.inquiry.db is run.db and proof.get("quotes"), "missing_inquiry")
    job = run.db.read(lambda c: quotes(c, unit.inquiry, base.job, proof))
    packet = run.gateway.prepare_target(job)
    for b in job.blocks[len(base.job.blocks) :]:
        check(b in packet.compiled.manifest, "missing_supplement")
    return replace(base, job=job, fingerprint=packet.frozen.fingerprint)
