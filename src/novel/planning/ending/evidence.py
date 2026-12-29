"""Resolve the book's past obligations only from active, locked result events."""

from hashlib import sha256

from novel.core.material.model import check
from novel.planning.actions import ResultRef


def position_of(q):
    return f"第{q.source.local_id}章第{q.spans[0].paragraph}段"


def fulfilled(c, store, snapshot, position, *, chain=None):
    """Return all locked citations for each proven result. Preparation is not delivery."""
    from novel.memory import continuity
    from novel.planning import chapter
    from novel.planning.impact.records import _links

    if not snapshot.last_chapter:
        return {}
    chain = chain or continuity.read(c, store, snapshot, receipt=position.start_receipt)
    book = position.volume.book
    graph = book.graph
    check(
        chain.receipt == position.start_receipt
        and chain.last.chapter == snapshot.last_chapter
        and chain.last.snapshot.book_id == graph.snapshot.book_id == snapshot.book_id
        and chain.last.snapshot.commission == snapshot.commission,
        "wrong_parent_receipt",
    )
    rows = {x.要求号: x for x in book.proposal.要求落实表}
    names = {a.行动.简称: i for i, a in graph.actions.items()}
    links = {}
    output = {}
    for duty in chain.duties:
        if duty.status != "fulfilled":
            continue
        n, k = duty.requirement, duty.chapter
        row = rows.get(n)
        check(
            row and n not in output and row.行动 in names and row.起章 <= k <= row.止章,
            "wrong_delivery_window",
        )
        frame = chain.frames[k - 1]
        ref = ResultRef(snapshot.book_id, graph.version, names[row.行动], row.结果项)
        proof = frame.request.payload["proof"]
        check(
            proof["plan"] == ref.version and dict(proof["actual"]).get(ref.action) == k,
            "wrong_delivery_plan",
        )
        if k not in links:
            links[k] = _links(c, frame, chapter.results(c, frame.request.expected))
        check(
            duty.evidence and links[k].get(ref) == tuple(e.event for e in duty.evidence),
            "changed_delivery_links",
        )
        citations = tuple(dict.fromkeys(q for event in duty.evidence for q in event.row.citations))
        check(
            citations
            and all(
                q.source == frame.version.text.source and frame.version.cite(q.spans) == q
                for q in citations
            ),
            "wrong_delivery_quote",
        )
        output[n] = citations
    return output


def anchors(c, s):
    """F03 approval runs inside the chapter transaction. Rebind to the same final event."""
    if not s.last_chapter:
        return set()
    return {
        (n, version, i, j, k, f"第{k}章第{paragraph}段", sha)
        for n, version, i, j, k, paragraph, sha in c.execute(
            """SELECT d.requirement,d.plan_version,d.action_id,d.result_no,d.chapter,q.paragraph_no,q.sha256
            FROM chapter_duties d JOIN chapter_duty_events e USING(book_id,chapter,requirement)
            JOIN chapter_result_events r USING(book_id,chapter,event_id,action_id,result_no)
            JOIN chapter_event_spans q USING(book_id,chapter,event_id)
            WHERE d.book_id=? AND d.chapter<=? AND d.status='fulfilled' AND d.plan_version=r.version
              AND q.role='quote' AND q.segment_no=1 AND q.domain='final'""",
            (s.book_id, s.last_chapter),
        )
    }


def marker(item, version, action, chapter):
    return (
        item.要求号,
        version,
        action,
        item.结果项,
        chapter,
        item.已有位置,
        sha256(item.已有原句.encode()).hexdigest(),
    )
