"""Use the actual draft events and receipts. A new display grant cannot replace a reading."""

import json

from novel.core.rights import Window
from novel.core.rights.policy import fingerprint
from novel.learning.receipts import guard_candidate
from novel.library.alignment import Gap, Step, Vector, event_step
from novel.library.checks import Request
from novel.library.evidence import Event, Name
from novel.library.review import Supplement
from novel.memory import opening
from novel.planning import chapter
from novel.prompts.compile.model import canonical


def provenance(c, book, candidate, receipts):
    calls = candidate.manifest["calls"]
    writers = dict.fromkeys(call["task"] for call in calls if call["status"] == "accepted")
    if candidate.writer not in writers:
        return False
    trial = None
    if calls and calls[0]["mode"] == "trial":
        from novel.writing.select.evidence import prefix

        prefix(c, book, candidate.manifest)
        trial = calls[0]["task"]
    for writer in writers:
        guard_candidate(c, book, writer, trial=writer == trial)
    have = {
        (s.grant.catalog, s.bounds, q.sha256)
        for r in receipts
        for s, q in zip(r.selections, r.citations, strict=True)
    }
    for call in calls:
        seen = call["origins"]["reading"]
        if not seen:
            continue
        rows = c.execute(
            """SELECT m.version,m.evidence FROM learning_materials m JOIN learning_uses u
            USING(book_id,packet) WHERE u.book_id=? AND u.packet=? AND u.task_id=? AND u.attempt=?
            AND json_extract(u.manifest,'$.reading')=?""",
            (book, call["packet"], call["task"], call["attempt"], seen),
        ).fetchall()
        if not rows:
            return False
        for row in rows:
            data = json.loads(row["evidence"])
            for w, h in zip(data["windows"], data["hashes"], strict=True):
                if (row["version"], Window(**w), h) not in have:
                    return False
    return True


def basis(c, store, snapshot):
    plan = chapter.results(c, snapshot)
    changes = tuple((f"决定{i}", plan.graph.actions[i].行动.简称) for i in plan.graph.order)
    clauses = [
        q.quote for n in plan.position.requirements for q in opening.evidence(c, store, snapshot, n)
    ]
    return changes, tuple(dict.fromkeys(clauses))


def _steps(encoder, aggregate):
    names = {}
    roles = {}
    for r in aggregate.changes:
        for label in (r.item.主体, *(o.原称 for o in r.item.感知者)):
            if label != "待证" and label not in roles:
                n = len(roles) + 1
                roles[label] = n
                names[n] = Name(scene=1, person=n, original=label)
    rows = sorted(
        aggregate.changes,
        key=lambda r: (r.source.spans[-1].paragraph, r.source.spans[-1].end, r.key),
    )
    for i, r in enumerate(rows, 1):
        x = r.item
        label = x.主体
        role = roles[label]
        target = roles.get(x.对象)
        detail = x.附项
        choice = getattr(detail, "动作", None) or getattr(detail, "命题", None) or x.种类
        event = Event(
            scene=1,
            actor=role,
            target=x.对象,
            target_name=target,
            choice=choice,
            result=x.后态,
            nature=x.种类,
            when=x.时点,
            obstacle=x.前态 if x.前态 != "待证" else None,
        )
        disclose = x.种类 == "知情"
        yield event_step(
            encoder,
            event,
            names,
            r.source,
            action=i,
            reveal=i if disclose else None,
            disclosure=f"角色{role}{detail.态度}：{detail.命题}".replace(label, f"角色{role}")
            if disclose
            else None,
        )
    if not rows:
        # No state change: compare the actual passage once. It cannot supply a made-up event.
        doc = aggregate.candidate.version
        ps = [p for p in doc.paragraphs if p.start != p.end]
        q = doc.excerpt(ps[0].number, 0, ps[-1].number, ps[-1].end - ps[-1].start)
        (v,) = encoder.encode((q.quote,))
        yield Step(1, 1, q, Vector(encoder.version, tuple(v)), 1, common=True)


def request(worker, aggregate, plan, clauses, complete):
    doc = aggregate.candidate
    steps = tuple(_steps(worker.checks.index.encoder, aggregate))
    context = canonical(
        dict(
            经过=[
                dict(
                    种类=r.item.种类,
                    时点=r.item.时点,
                    主体=r.item.主体,
                    对象=r.item.对象,
                    前态=r.item.前态,
                    后态=r.item.后态,
                )
                for r in aggregate.changes
            ],
            未完=[r.item.已到哪一步 for r in aggregate.unfinished],
            决定=plan,
        )
    )
    terms = dict.fromkeys(
        r.item.种类 + " " + getattr(r.item.附项, "动作", "") for r in aggregate.changes
    )
    question = " ".join(terms) or "场景经过"
    for r in aggregate.changes:
        for label in (r.item.主体, r.item.对象, *(o.原称 for o in r.item.感知者)):
            question = question.replace(label, "角色")
    return Request(
        "main",
        fingerprint([doc.manifest, aggregate.digest]),
        f"第{doc.chapter}章",
        doc.version,
        steps,
        worker.background.genre,
        question,
        context,
        "未附独立构想",
        "\n".join(clauses) or "本章无指定原句",
        editable=tuple(key for key, _ in plan) + ("正文",),
        locked=(f"已锁第{worker.locked[-1].number}章",) if worker.locked else (),
        previous=worker.locked[-1].version if worker.locked else None,
        receipts=worker.receipts,
        names=worker.names,
        common=worker.common,
        gaps=() if complete else (Gap("local", "missing_receipt"),),
    )


def gap_list(result):
    return [
        [o.number, o.version, [[g.一侧, g.首段, g.末段] for g in o.decision.缺口]]
        for o in result.outcomes
        if o.status == "pending" and not o.supplemented and o.decision.缺口
    ]


def supplements(request, sources, gaps):
    doc = request.local
    extra = {}
    for issue, version, missing in gaps:
        local = []
        external = []
        for side, first, last in missing:
            if side == "本书":
                if last > len(doc.paragraphs):
                    break
                end = doc.paragraphs[last - 1]
                if end.start < end.end:
                    local.append(doc.excerpt(first, 0, last, end.end - end.start))
                else:
                    break
            else:
                for source in sources:
                    if source.ref.version != version:
                        continue
                    lines = source.prepared.edition.catalog.lines
                    if last > len(lines) or not lines[last - 1].length:
                        continue
                    window = Window(first, 0, last, lines[last - 1].length)
                    if source.selection.bounds.covers(window):
                        external.append(window)
                        break
                else:
                    break
        else:
            extra[issue, version] = Supplement(tuple(local), tuple(external))
    return extra
