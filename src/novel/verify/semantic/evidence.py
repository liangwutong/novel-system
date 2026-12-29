"""Bind a single consequential question to one real occurrence and a bounded reading."""

from novel.core.material import Span
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.memory.knowledge import Trace
from novel.memory.replay import frames
from novel.memory.replay.projection import project
from novel.prompts import RoundKey
from novel.verify import extract
from novel.verify.coverage import groups
from novel.verify.extract.materials import inputs
from novel.verify.extract.protocol import Doubt, Event, Pending
from novel.verify.review.protocol import Comparison, Lookup

from .model import Case, Concern


def _bind(concern, row):
    item, who = row.item, concern.person
    if isinstance(item, Doubt):
        valid = concern.cause == "待辨" and (
            who in item.可能所指 or any(who in q.quote for q in row.citations)
        )
    elif isinstance(item, Pending):
        valid = concern.cause == "未完" and concern.kind == "未完事项" and who in item.在场者
    elif concern.cause == "交接":
        valid = (
            item.种类 == "物件"
            and who in (item.附项.交出方, item.附项.接收方)
            or item.种类 == "约定"
            and who in (item.主体, item.对象)
        )
    else:
        valid = (
            concern.cause == "感知"
            and concern.kind == "知情"
            and (
                any(o.原称 == who for o in item.感知者)
                or item.种类 in ("言语", "称谓", "知情")
                and item.主体 == who
                or who in getattr(item.附项, "听者", ())
            )
        )
    check(valid, "wrong_semantic_trigger")
    return row.source


def _lookup(c, snapshot, agg, concern):
    """A V02 request is evidence only on its own terminal selected comparison."""
    b = snapshot.book_id
    draft = agg.candidate
    row = c.execute(
        """SELECT p.mode,t.task_id,t.result_ref,t.state,t.snapshot_id,r.original,r.status
           FROM candidate_review_turns p JOIN candidate_reviews r USING(book_id,writer)
           JOIN tasks t ON t.book_id=p.book_id AND t.task_id=p.task_id
           LEFT JOIN semantic_rechecks k ON k.book_id=p.book_id AND k.writer=p.writer
           WHERE p.book_id=? AND p.writer=? AND t.parent=r.task_id
             AND (k.start_after IS NULL OR p.step<=k.start_after)
           ORDER BY p.step DESC LIMIT 1""",
        (b, draft.writer),
    ).fetchone()
    check(
        row
        and row["mode"] == "compare"
        and row["state"] == "done"
        and row["snapshot_id"] == snapshot.snapshot_id
        and row["original"] == agg.digest
        and row["status"] == "evidence",
        "missing_semantic_lookup",
    )
    raw = journal.selected(c, b, row["task_id"], row["result_ref"], RoundKey("V02", "compare"))
    from .handoff import concerns

    verdict = Comparison.model_validate_json(raw)
    tagged = [q for q in concerns(verdict) if q.index == concern.index]
    check(not tagged or concern in tagged, "wrong_semantic_trigger")
    item = next((x for x in verdict.逐项裁定 if x.项号 == concern.index), None)
    check(isinstance(item, Lookup), "missing_semantic_lookup")
    q = next((q for q in item.原句 if q.材料别号 == "本稿" and concern.person in q.引句), None)
    check(q and any(v.对象 == concern.person for v in item.待查处), "wrong_semantic_trigger")
    return draft.version.locate(q.段号, q.引句).unique(), fingerprint(
        [agg.digest, row["result_ref"]]
    )


def _size(p):
    return p.end - p.start


def _candidate(c, store, snapshot, concern, parent, cutoff, moment, viewpoint):
    agg = extract.results(c, store, snapshot, parent)
    draft = agg.candidate
    digest = agg.digest
    if concern.cause == "补查":
        anchor, digest = _lookup(c, snapshot, agg, concern)
    else:
        rows = {"待辨": agg.doubts, "未完": agg.unfinished}.get(concern.cause, agg.changes)
        check(concern.index <= len(rows), "missing_semantic_trigger")
        anchor = _bind(concern, rows[concern.index - 1])

    ps = draft.version.paragraphs
    a, z = anchor.spans[0].paragraph, anchor.spans[-1]
    if "segments" in draft.manifest:
        spans = groups(c, store, snapshot, draft)
        g = next((g for g in spans if g.first <= a <= z.paragraph <= g.last), None)
        check(g, "wrong_semantic_scene")
        first, last, who, when, facts = g.first, g.last, g.viewpoint, g.moment, g.facts
    else:
        _, who, when, facts = inputs(c, store, snapshot, draft)
        first, last = 1, len(ps)
    check(viewpoint in (None, who) and moment in (None, when), "wrong_semantic_scene")
    cutoff = cutoff or (draft.chapter, last, _size(ps[last - 1]))
    ch, stop, end = cutoff
    check(
        ch == draft.chapter
        and (z.paragraph, z.end) <= (stop, end)
        and stop <= last
        and end <= _size(ps[stop - 1]),
        "invalid_cutoff",
    )
    initial, reserve = [], []
    for p in ps[first - 1 : stop]:
        n = p.number
        size = end if n == stop else _size(p)
        if size:
            q = draft.version.cite((Span(n, 0, size),))
            if q.quote.strip():
                (initial if a - 1 <= n <= z.paragraph + 1 else reserve).append(q)
    # A remote earlier occurrence is a comparison, not proof of a shared identity.
    remote = next(
        (q for q in reversed(reserve) if q.spans[0].paragraph < a and concern.person in q.quote),
        None,
    )
    if remote:
        reserve.remove(remote)
        initial.insert(0, remote)
    previous = "无可证前态"
    for label, q in facts:
        if label == "上章实发接缝" and len(q.spans) == 1:
            initial.insert(0, q)
        elif label in ("前场可见状态", "已核"):
            text = q.quote if label == "已核" else q.text
            if concern.person in text:
                previous = text
    return Case(
        snapshot,
        concern,
        who,
        when,
        cutoff,
        anchor,
        tuple(initial),
        tuple(reserve),
        previous,
        draft.writer,
        draft.branch,
        parent,
        digest,
    )


def _locked(c, store, snapshot, concern, cutoff, moment, viewpoint):
    pages = frames(c, store, snapshot, through=cutoff[0] if cutoff else None)
    check(pages and viewpoint in (None, concern.person), "wrong_semantic_scene")
    last = pages[-1].version.paragraphs[-1]
    cutoff = cutoff or (len(pages), last.number, _size(last))

    def read(day):
        state = project(c, snapshot, pages, day=day, cutoff=cutoff)
        for seq in (state.events, state.pending, state.unresolved):
            for event in seq:
                if event.event == concern.index:
                    return state, event
        check(False, "missing_semantic_trigger")

    state, event = read(moment)
    anchor = _bind(concern, event.row)
    when = event.moment if isinstance(event.row.item, Event) else event.scene_day
    if moment is None:
        moment = when or 0
        # Identity links also have to be effective at the inferred story time.
        if moment and event.parties:
            state, event = read(moment)
    check(
        when is not None and moment >= when or when is None and moment == 0, "wrong_semantic_time"
    )
    versions = {f.chapter: f.version for f in pages}
    version = versions[event.chapter]
    # Preserve the trigger's own evidence. Other dialogue requires a proven hearing and identity.
    initial = tuple(version.cite((s,)) for s in anchor.spans if s.end > s.start)
    ids = {p.entity for p in event.parties if p.name == concern.person and p.role != "提及"}
    # Select one authorized excerpt per paragraph. Do not combine disjoint fragments.
    visible = {}
    if len(ids) == 1 and None not in ids and moment:
        for block in Trace(state, versions).public(ids.pop(), day=moment):
            q = block.source
            pos = q.source.local_id, q.spans[0].paragraph
            if len(q.spans) == 1 and not (
                pos[0] == event.chapter
                and anchor.spans[0].paragraph <= pos[1] <= anchor.spans[-1].paragraph
            ):
                visible[pos] = q
    before = (event.chapter, anchor.spans[0].paragraph)
    previous = max((p for p in visible if p < before), default=None)
    if previous:
        initial = (visible.pop(previous), *initial)
    return Case(
        snapshot,
        concern,
        concern.person,
        moment,
        cutoff,
        anchor,
        initial,
        tuple(visible[k] for k in sorted(visible)),
        initial[0].quote if previous else "无可证前态",
        digest=fingerprint([pages[event.chapter - 1].receipt, event.event, anchor.sha256]),
    )


def prepare(
    c, store, snapshot, concern: Concern, *, parent=0, cutoff=None, moment=None, viewpoint=None
):
    check(
        concern.kind in ("关系", "知情", "未完事项")
        and concern.impact in ("行动", "披露资格", "重要关系", "普通细节")
        and concern.question.strip()
        and concern.person.strip()
        and concern.question.count("?") + concern.question.count("？") <= 1,
        "invalid_semantic_question",
    )
    if concern.impact == "普通细节":
        return None
    number(parent)
    number(concern.index, 1)
    if moment is not None:
        number(moment)
    if cutoff is not None:
        check(type(cutoff) is tuple and len(cutoff) == 3, "invalid_cutoff")
        for n in cutoff:
            number(n)
    if parent:
        return _candidate(c, store, snapshot, concern, parent, cutoff, moment, viewpoint)
    return _locked(c, store, snapshot, concern, cutoff, moment, viewpoint)
