"""Private P07/P02 lookback on the current lock chain. No extra knowledge grants."""

from collections import defaultdict


def _ids(chain, labels):
    return {n for key in labels if (n := chain.entity(key))}


def _parties(event, role):
    return {p.entity for p in event.parties if p.role == role and p.entity}


def _repeats(chain, action, alias):
    actors = _ids(chain, action.执行者)
    for index, result in enumerate(action.预期结果, 1):
        objects = _ids(chain, result.对象 or action.对象)
        hits, fallback = {}, {}
        for e in chain.projection.events:
            item = e.row.item
            if item.种类 != "行动":
                continue
            who, what = _parties(e, "主体"), _parties(e, "对象")
            shared = objects & what
            same_place = item.附项.地点 == result.场合
            if objects and what and not shared:
                continue
            if not shared and not (actors & who and same_place):
                continue
            pos = e.position[:2]
            if item.附项.结果 == result.完成标准 and result.完成标准 not in ("无", "待证"):
                hits[pos] = ("同结果", e)
            elif item.附项.动作 == result.动作:
                hits.setdefault(pos, ("同做法", e))
            elif shared and actors & who and same_place:
                fallback.setdefault(pos, ("同人同物同场，目标待核", e))
        # A shared setting alone must not push a direct match out of the small window.
        selected = hits or fallback
        positions = sorted(selected)
        for pos in (positions[:1] if len(positions) > 2 else []) + positions[-2:]:
            why, event = selected[pos]
            when = "远次" if pos not in positions[-2:] else "近次"
            reason = f"待写{alias}结果{index}，{when}{why}"
            if pos == positions[-1]:
                reason += "。核对这次选择。有新代价或关系进展可保留。若只是换名重演，指出待写处并只在可改范围内调整"
            yield reason, event


def _reunions(snapshot, chain, person, partners):
    from novel.memory import voice

    index = voice.Index(snapshot, chain, {})
    for other in sorted(partners - {person}):
        meeting = index.plan(voice.Scene(person, other, other, "未指定"))
        if not meeting.contact:
            continue
        yield "最后同场", meeting.contact
        if meeting.exchange:
            yield "最后直接交流", meeting.exchange
        for who, side in ((person, meeting.speaker), (other, meeting.listener)):
            changes = [
                e
                for e in side.experiences
                if index.order[e.event] > index.order[meeting.contact.event]
                and e.row.item.种类 not in ("称谓", "言语")
            ]
            latest = {e.row.item.种类: e for e in changes}
            for event in latest.values():
                yield f"分别后实体{who}的变化", event
        agreements = [e for e in meeting.speaker.agreements if e in meeting.listener.agreements]
        if agreements:
            yield "早期约定", agreements[0]
            yield "最近约定或进展", agreements[-1]


def _returning(chain, actions):
    """Tie adopted local keys to effective occurrences, never to a same-spelled stranger."""
    from novel.core.material.model import MaterialError

    keys = set()
    for a in actions:
        keys.update(a.执行者, a.对象)
        for result in a.预期结果:
            keys.update(result.对象, result.受众)
    tracked = {chain.identities[k]: k for k in sorted(keys) if k in chain.identities}
    if not tracked:
        return
    seen = set()
    for e in chain.projection.events:
        for party in e.parties:
            key = tracked.get(party.entity)
            if (
                key
                and key not in seen
                and party.role != "提及"
                and party.name == key.partition(":")[2]
            ):
                seen.add(key)
                yield f"{key}已登场为实体{party.entity}，沿用原规划键，勿重复登场", e
    assets = {f"实体{n}": n for n, key in tracked.items() if key.startswith("拟议物件:")}
    for interest in chain.view.periods:
        asset = assets.get(interest.asset)
        if not asset or interest.right != "持有" or not interest.valid(chain.day):
            continue
        try:
            origin = chain.holding(asset, int(interest.party.removeprefix("实体")))
        except MaterialError as error:
            if str(error) != "unconfirmed_holding":
                raise
            continue
        yield (
            f"截至上章，{tracked[asset]}当前持有者为{interest.party}，不据此推定所有或许可",
            origin,
        )


def recall(snapshot, chain, actions, person):
    """Return only locked paragraphs; a recalled similarity is not an executable premise."""
    notes = defaultdict(list)

    def remember(label, event):
        for q in event.row.citations:
            for span in q.spans:
                key = event.chapter, span.paragraph
                if label not in notes[key]:
                    notes[key].append(label)

    for label, event in _returning(chain, actions):
        remember(label, event)
    for e in chain.pending:
        remember(f"未完动作「{e.row.item.事项}」进展「{e.row.item.已到哪一步}」", e)
    partners = set()
    neighbours = defaultdict(set)
    for index, a in enumerate(actions, 1):
        partners.update(_ids(chain, [*a.执行者, *a.对象]))
        for out in a.预期结果:
            partners.update(_ids(chain, [*out.对象, *out.受众]))
        for label, e in _repeats(chain, a, f"A{index}"):
            remember(label, e)
            chapter, paragraph, _ = e.position
            parties = _parties(e, "主体") | _parties(e, "对象")
            for p in (paragraph - 1, paragraph + 1):
                neighbours[chapter, p].update(parties)
    if neighbours:
        for event in chain.projection.events:
            related = neighbours.get(event.position[:2])
            if (
                related
                and event.row.item.种类 != "行动"
                and related & (_parties(event, "主体") | _parties(event, "对象"))
            ):
                remember(f"相邻{event.row.item.种类}记录，须核关联", event)
    partners.intersection_update(chain._people)
    if person is not None and partners - {person}:
        for label, e in _reunions(snapshot, chain, person, partners):
            remember(label, e)
    for e in chain.agreements:
        if e.chapter == chain.last.chapter:
            remember("上章约定或进展", e)
    paragraphs = []
    for (n, p), labels in sorted(notes.items()):
        doc = chain.frames[n - 1].version
        span = doc.paragraphs[p - 1]
        q = doc.excerpt(p, 0, p, span.end - span.start)
        paragraphs.append(("、".join(labels), q))
    return tuple(paragraphs)


def pressure(plan, locked, *, actual, fixed):
    """Describe the trajectory using received actions and independent estimates. No pacing verdict."""
    parts = plan.book.proposal.分卷草案
    here = parts[plan.index - 1]
    if not locked or len(locked) >= here.末章:
        return None
    done = dict(actual)
    actions = plan.book.graph.actions
    return dict(
        全书原案估计=plan.book.layout.target,
        已锁至=len(locked),
        全书实收=sum(locked),
        本卷已写=sum(locked[here.首章 - 1 :]),
        本卷原估=here.篇幅,
        结构="明确指定总章数" if fixed else "现行章位是安排，可以因内容需要提请改动待写部分",
        已发生=[
            (a.行动.简称, done[i]) for i, a in actions.items() if i in done and done[i] >= here.首章
        ][-6:],
        待展开=[a.行动.简称 for i, a in actions.items() if i not in done][:6],
        处理="实收看上章证据，未落地的安排不算已发生。对照主要变化、人物经历和待兑现内容，判断详略。若背景或重复挤掉正事，转入关键选择；若经历跳得太快，补足必要过程。值得读的展开可保留。不得按字数比例追进度，只调整待写内容。",
    )
