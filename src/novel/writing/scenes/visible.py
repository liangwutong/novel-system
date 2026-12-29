"""Project already verified scene evidence. Narrative order alone cannot confer knowledge."""

from dataclasses import dataclass

from novel.core.material.model import check
from novel.memory import transfer
from novel.memory.replay.projection import heard_words
from novel.memory.transfer.view import distinct_mention, distinct_participant, first_holding


@dataclass(frozen=True, repr=False)
class Carry:
    start: str
    lines: tuple[str, ...]
    known: frozenset[tuple[str, str]]
    moved: frozenset[str]
    unheard: frozenset[str]


def group(plan, segment):
    """Use the original plan's numbering. No transfer of rights across viewpoints."""
    scenes = plan.proposal.场次与候选材料编号
    check(1 <= segment.first <= segment.last <= len(scenes), "wrong_scene_range")
    parts = scenes[segment.first - 1 : segment.last]
    check(all(p.视角 == parts[0].视角 for p in parts), "mixed_viewpoints")
    check(not any(p.time_cut for p in parts[1:]), "mixed_time")
    return parts[0].model_copy(
        update={
            "停点": parts[-1].停点,
            "候选材料号": list(dict.fromkeys(k for p in parts for k in p.候选材料号)),
            "新消息": [m for p in parts for m in p.新消息],
        }
    )


def _order(row):
    end = row.source.spans[-1]
    return end.paragraph, end.end, row.key


def _present(e, day):
    return e.时点 in ("本场当时", "当时", "此时") or day and e.时点 == f"第{day}日"


def _actual(text, quote):
    return text not in ("待证", "未说明") and text in quote


def carry(c, snapshot, plan, segment, viewpoint, moment):
    """Replay only the current branch's prefix. Give neither role another viewpoint's raw text."""
    basis = transfer.initial(c, snapshot, plan, day=moment or None)
    assets = transfer.View(basis)
    away, known, moved = set(), set(), set()
    lines, holdings = [], {}
    partial = {}
    start = fallback = f"从{viewpoint}此刻可见的现场接起。"
    # Replay in story time, preserving narrative order on the same day. Only the
    # immediate narrative predecessor can supply the seam.
    # Apply the last cut before sorting. A third scene must not recover the
    # first scene's state merely because it continues directly from the second.
    scenes = plan.proposal.场次与候选材料编号
    boundary = max((i for i, s in enumerate(scenes[: segment.first], 1) if s.time_cut), default=1)
    timeline = sorted(
        (
            (i, r)
            for i, r in enumerate(segment.prior, 1)
            if r.candidate.manifest["scene"] >= boundary
        ),
        key=lambda pair: pair[1].candidate.manifest["calls"][0]["moment"],
    )
    for seq, prior in timeline:
        doc = prior.candidate
        call = doc.manifest["calls"][0]
        day = call["moment"]
        if day != moment and not 0 < day < moment:
            continue
        last = seq == len(segment.prior)
        same = day == moment and call["viewpoint"] == viewpoint
        ambiguous = {s.paragraph for r in prior.doubts for q in r.citations for s in q.spans}
        tail = doc.version.paragraphs[-1]
        seam = None
        # Use the event's result position, even when the extraction listed the events out of order.
        for i, row in enumerate(sorted(prior.changes, key=_order), 1):
            event, text = row.item, row.source.quote
            if row.source.spans[-1].paragraph in ambiguous or not _present(event, day):
                continue
            kind, actor, detail = event.种类, event.主体, event.附项
            if actor == "待证":
                continue
            if (kind == "物件" and detail.事项 == "持有") or first_holding(event):
                point = (plan.chapter, seq, i)
                assets.apply(point, row, day, version=doc.version)
                if assets.unresolved and assets.unresolved[-1][0] == point:
                    continue
            elif distinct_participant(doc.version, row, basis):
                continue
            motion = kind == "行动" and event.对象 == "位置" and actor in text
            if motion and event.后态 == "已抵达":
                away.discard(actor)
            who = {
                x.原称: x.所见所闻
                for x in event.感知者
                if x.原称 not in away
                and _actual(x.所见所闻, text)
                and any(x.原称 in q.quote for q in row.citations)
                and not any(
                    q.quote == x.原称 and distinct_mention(doc.version, q) for q in row.mentions
                )
            }
            seeing = viewpoint not in away and (
                viewpoint == actor and actor in text or viewpoint in who
            )
            if kind in ("言语", "知情") and _actual(detail.命题, text):
                claim = detail.命题
                known.add(("读者", claim))
                if (
                    actor in text
                    and actor not in away
                    and (kind == "言语" or detail.态度 != "待证")
                ):
                    known.add((actor, claim))
                    if actor == viewpoint and kind == "知情":
                        lines.append(f"{actor}{detail.态度}“{claim}”，仅按其所知承接。")
                for name, heard in who.items():
                    # A terminal stop may fall just outside either quoted span.
                    # Compare only after locating both spans in this source.
                    marks = "。！？.!? \t"
                    if heard.rstrip(marks) == claim.rstrip(marks) and (
                        heard.startswith(claim) or claim.startswith(heard)
                    ):
                        heard = claim
                    if not heard_words(row, name, heard, claim):
                        continue
                    if heard == claim:
                        known.add((name, claim))
                    elif name == viewpoint and kind == "言语" and actor != viewpoint:
                        partial[claim] = heard
                        lines.append(f"此前只听清“{heard}”，不据此补全原话或推定真伪。")
                if seeing and (viewpoint, claim) in known and kind == "言语":
                    lines.append(f"此前发言为“{claim}”，不据此推定真伪。")
            elif first_holding(event):
                key = basis.identify(event.对象)
                if any(x.start == point for x in assets.periods):
                    moved.add(event.对象)
                    if seeing and (actor == viewpoint or event.对象 in who[viewpoint]):
                        holdings[key] = f"{actor}持有{event.对象}。"
            elif kind == "物件" and detail.事项 == "持有":
                key = basis.identify(event.对象)
                changed = any(x.start == point and x.right == "持有" for x in assets.periods)
                if changed or event.后态 == "已交出" and key:
                    moved.add(event.对象)
                    holdings.pop(key, None)
                    witness = who.get(viewpoint, "")
                    if (
                        changed
                        and viewpoint not in away
                        and (
                            viewpoint in (detail.交出方, detail.接收方)
                            or detail.接收方 in witness
                            and event.对象 in witness
                        )
                    ):
                        holdings[key] = f"{detail.接收方}持有{event.对象}。"
            elif kind == "称谓" and seeing and detail.新称 in text and detail.所指 in text:
                if viewpoint == actor or (
                    detail.新称 in who[viewpoint] and detail.所指 in who[viewpoint]
                ):
                    lines.append(f"当时对{detail.所指}的称呼是“{detail.新称}”，仅限原场合。")
            elif motion and seeing and _actual(detail.结果, text):
                lines.append(detail.结果)
            elif viewpoint in who and kind == "行动":
                lines.append(who[viewpoint])
            if motion and (event.后态 in ("已离开", "已离场", "在途") or f"{actor}离开了" in text):
                away.add(actor)
                if seeing:
                    departed = f"{actor}离开了{detail.地点}"
                    lines.append(departed if departed in text else f"{actor}已离开原现场。")
            # A partial observer never receives the whole sentence as a seam.
            point = row.source.spans[-1]
            if (
                last
                and same
                and point.paragraph == tail.number
                and point.end == tail.end - tail.start
            ):
                seam = (
                    text if seeing and (actor == viewpoint or who.get(viewpoint) == text) else None
                )
        if last and day == moment:
            for r in prior.unfinished:
                e = r.item
                if (
                    viewpoint in e.在场者
                    and viewpoint not in away
                    and viewpoint in r.source.quote
                    and _actual(e.已到哪一步, r.source.quote)
                    and r.source.spans[-1].paragraph not in ambiguous
                ):
                    lines.append(f"未完动作只到“{e.已到哪一步}”。")
            if same and viewpoint not in away and tail.number not in ambiguous:
                raw = doc.text[tail.start : tail.end]
                if not prior.changes and not prior.unfinished and raw.strip():
                    start = raw
                elif seam:
                    start = seam
    # Several extractions may share a source. An action cannot release its
    # surrounding conversation, regardless of the extraction order.
    private = {s for who, s in known if who == "读者" and (viewpoint, s) not in known}
    for claim in private.intersection(partial):
        before, _, after = claim.partition(partial[claim])
        # Hide complete neighbouring clauses, without blacklisting a word
        # fragment if the listener missed the middle of a phrase.
        marks = "，,。；;！？ "
        for side, boundary in ((before, before[-1:]), (after, after[:1])):
            rest = side.strip(marks)
            if (
                boundary in marks
                and len(rest) > 1
                and rest not in partial[claim]
                and (viewpoint, rest) not in known
            ):
                private.add(rest)

    def permitted(line):
        return not any(secret in line for secret in private)

    return Carry(
        start if permitted(start) else fallback,
        tuple(dict.fromkeys(line for line in (*holdings.values(), *lines) if permitted(line))),
        frozenset(known),
        frozenset(moved),
        frozenset(private),
    )
