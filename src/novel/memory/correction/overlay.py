"""Apply only approved, visible memory revisions. Frame text and source rows are immutable."""

from dataclasses import replace

from novel.commit.publish.entities import links
from novel.core.material import Domain
from novel.core.material.model import check
from novel.memory.replay.projection import Event


def _visible(pages, proof, cutoff):
    for q in proof:
        if q.source.domain == Domain.COMMISSION:
            continue  # Verified in the commission domain before the decision was recorded.
        check(q.source.domain == Domain.FINAL, "wrong_correction_source")
        ch = q.source.local_id
        end = q.spans[-1]
        if ch > len(pages) or cutoff and (ch, end.paragraph, end.end) > cutoff:
            return False
        pages[ch - 1].version.verify(q)
    return True


def _split(current, revision, effect):
    """The same mention can ground several roles, even in a second event."""
    origin = current[effect.events[0]]
    hits = [q for q in origin.row.mentions if q.quote == effect.name]
    check(len(hits) == 1, "ambiguous_correction_mention")
    ids = {p.entity for p in origin.parties if p.name == effect.name and p.entity}
    check(len(ids) <= 1, "ambiguous_correction_identity")
    if not ids:
        return  # The disputed link may already be invisible at this story time.
    # A role in a wider quote can be bound to the second occurrence of the same name.
    rows = [(n, "change", e.row) for n, e in current.items() if hits[0] in e.row.mentions]
    _, _, connections = links(rows, {})
    targets = {
        (n, role)
        for n, role, name, spans, *_ in connections
        if name == effect.name and spans == hits[0].spans
    }
    for n, _, _ in rows:
        e = current[n]
        people = tuple(
            replace(p, entity=None)
            if (n, p.role) in targets and p.name == effect.name and p.entity in ids
            else p
            for p in e.parties
        )
        if people != e.parties:
            current[n] = replace(e, memory=revision, parties=people)


def _change(pages, current, revision, effect):
    row = effect.change
    n = (1 << 62) + revision
    key = (n, 1)
    if effect.kind in ("更正", "解除"):
        old = current[effect.events[0]]
        n = old.event
        if row.source.source.local_id == old.chapter:
            key = old.row.key
    people = tuple(
        p
        for p in effect.parties
        if p.role not in ("感知者", "知情者") or p.entity in effect.viewers
    )
    # E02 also uses the observer names directly when verifying witnessed delivery.
    names = {p.name for p in people if p.role == "感知者"}
    witnesses = [v for v in row.item.感知者 if v.原称 in names]
    row = replace(row, key=key, item=row.item.model_copy(update={"感知者": witnesses}))
    ch = row.source.source.local_id
    scene_day = pages[ch - 1].day_at(row.source.spans[-1].paragraph)
    current[n] = Event(n, ch, revision, scene_day, row, people)
    check(current[n].moment == effect.day, "wrong_correction_day")


def apply(pages, events, edits, *, day=None, cutoff=None):
    """Replay the selected revision prefix before deriving any facts or balances."""
    current = {e.event: e for e in events}
    disputes = {}
    for revision, resolves, effect in edits:
        if effect.kind in ("原判断有据", "证据不足", "变化"):
            continue  # A subsequent change has its own independent event.
        if not all(n in current for n in effect.events) or not _visible(
            pages, effect.proof, cutoff
        ):
            continue
        if effect.kind == "拆分":
            _split(current, revision, effect)
        elif effect.kind == "定稿冲突":
            disputes[revision] = tuple(current[n] for n in effect.events)
        else:
            change = effect.change
            check(change and change.source.source.domain == Domain.FINAL, "missing_correction")
            if not _visible(
                pages, (*change.citations, *change.requirements, *change.mentions), cutoff
            ):
                continue
            if effect.kind == "解除":
                pair = disputes.pop(resolves, None)
                if not pair:
                    continue
                check(effect.events[0] in {e.event for e in pair}, "wrong_dispute")
            _change(pages, current, revision, effect)
    # A later correction can move either occurrence to before the original conflict.
    if day is not None:
        disputes = {
            k: pair
            for k, pair in disputes.items()
            if all(e.moment is not None and e.moment <= day for e in pair)
        }
    for pair in disputes.values():
        for e in pair:
            current.pop(e.event, None)
    return list(current.values()), disputes


def mask(out):
    """Do not let removing disputed outcomes expose an older value as current."""
    view = out.view
    for pair in out.disputes.values():
        e = pair[0]
        item, point = e.row.item, (e.chapter, *e.row.key)
        detail = item.附项
        role = "对象" if item.种类 == "物件" else "主体"
        entity = next((p.entity for p in e.parties if p.role == role and p.entity), None)
        check(entity, "unbound_dispute")
        key = f"实体{entity}"
        if item.种类 == "物件":
            for i, period in enumerate(view.periods):
                if period.asset == key and period.right == detail.事项 and period.end is None:
                    view.periods[i] = replace(period, end=point)
        elif item.种类 == "资源":
            out.resources.pop((entity, item.对象, detail.批次, detail.保管处, detail.单位), None)
        elif item.种类 == "行动" and detail.动作 == "位置变化":
            for table in (view.positions, view.travel):
                if previous := table.pop(key, None):
                    view.ended.append(replace(previous, end=point))
