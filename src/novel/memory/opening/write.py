"""Assign IDs and bind each issued record to the exact cited commission text."""

from collections import defaultdict
from dataclasses import astuple, replace

from novel.book import resolve
from novel.book.resolve.protocol import compatible_context, compatible_profiles, sole_mention
from novel.core.material.model import check

from .model import UNKNOWN, Knowledge, Mention, Record, classify, coordinate, grant_terms


def _identities(c, book, revision, verified):
    profiles = {n.候选号: n for g in verified.groups for n in g.原称}
    leaders = {
        n: g.保留对象[0] for g in verified.groups if g.决定 == "归为同一对象" for n in g.候选号
    }
    # A relation preserves both predicates but does not decide their subjects.
    # Only undecided links to the exact same original occurrence can share an ID.
    decided = {n for g in verified.groups if g.决定 != "关联两项要求" for n in g.候选号}
    occurrences = defaultdict(set)
    for n in profiles.keys() - decided:
        location = sole_mention(verified.approved[n])
        if location is not None:
            occurrences[location].add(n)
    for ids in occurrences.values():
        if len(ids) < 2:
            continue
        group = [profiles[n] for n in ids]
        if compatible_profiles(group, ids) and compatible_context(group):
            leaders.update(dict.fromkeys(ids, min(ids)))

    classes, assigned, names = {}, {}, defaultdict(set)
    for n in sorted(profiles):
        p = profiles[n]
        if (
            n in verified.superseded
            or p.原称 != verified.approved[n].item.原称与内容.原称
            or p.类别 in ("未说明", "事项")
            or p.collective_reference
            or p.原称 == UNKNOWN
            or not any(p.原称 in x.原句 for x in verified.approved[n].item.段号与原句)
        ):
            continue
        leader = leaders.get(n, n)
        if leader not in classes:
            classes[leader] = len(classes) + 1
            c.execute(
                "INSERT INTO memory_entities VALUES(?,?,?,?)",
                (book, revision, classes[leader], p.类别),
            )
        assigned[n] = classes[leader]
        names[p.原称].add(assigned[n])
    unique = {name: next(iter(group)) for name, group in names.items() if len(group) == 1}
    return profiles, assigned, unique


def _proof(c, book, revision, record, source, rows, profile, locations):
    seen = set()
    for i, (p, ev) in enumerate(zip(source.item.段号与原句, source.evidence, strict=True), 1):
        row = rows[p.段号]
        check((row.file, row.unit.number) == (ev.local_id, ev.paragraph), "wrong_origin")
        cite = row.version.excerpt(ev.paragraph, ev.start, ev.paragraph, ev.end)
        check(cite.quote == p.原句 and cite.sha256 == ev.sha256, "changed_origin")
        c.execute(
            "INSERT INTO memory_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                book,
                revision,
                record.id,
                i,
                row.file,
                cite.source.revision,
                ev.paragraph,
                ev.start,
                ev.end,
                cite.quote,
                cite.sha256,
            ),
        )
        if record.name == UNKNOWN:
            continue
        cursor = 0
        while (start := cite.quote.find(record.name, cursor)) >= 0:
            left = ev.start + start
            right = left + len(record.name)
            key = row.file, ev.paragraph, left, right
            number = locations.setdefault(key, len(locations) + 1)
            if number in seen:
                cursor = start + 1
                continue
            seen.add(number)
            attrs = (
                (profile.听者, profile.场合, profile.任期, profile.身份)
                if profile
                else (UNKNOWN,) * 4
            )
            mention = Mention(number, record.id, i, left, right, record.name, *attrs)
            c.execute(
                "INSERT INTO memory_mentions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (book, revision, *astuple(mention)),
            )
            cursor = start + 1


def _identity_options(c, book, revision, ids, unresolved):
    if not unresolved:
        return
    options = {}

    def update(proposal):
        for n in proposal.未定项:
            options[n.候选号] = n.可能所指

    for proposal in resolve.results(c, book).proposals:
        update(proposal)
    for (response,) in c.execute(
        """SELECT o.response FROM verify_steps s JOIN verify_outputs o
              USING(book_id,step,task_id) WHERE s.book_id=? AND s.mode='I02' ORDER BY s.step""",
        (book,),
    ):
        update(resolve.Proposal.model_validate_json(response))
    for n in unresolved:
        c.executemany(
            "INSERT INTO memory_choices VALUES(?,?,?,?)",
            ((book, revision, ids[n], ids[other]) for other in options.get(n, ()) if other in ids),
        )


def _knowledge(c, book, revision, record, item, unique):
    if record.state in ("已替代", "待证") or record.kind in (
        "要求",
        "禁令",
        "偏好",
        "可选办法",
        "明确留白",
    ):
        return
    if record.kind == "认知":
        k = Knowledge(record.id, record.subject, record.name, record.action, record.day)
    else:
        observer = item.谁知情与何时能公开.知情者
        if observer == UNKNOWN:
            return
        # A named observer is not proof of belief. No reception date follows from the event date.
        k = Knowledge(record.id, unique.get(observer), observer, "知情", None)
    c.execute("INSERT INTO memory_knowledge VALUES(?,?,?,?,?,?,?)", (book, revision, *astuple(k)))


def _authority(c, book, revision, records, claims):
    grants = []
    for r in records:
        if r.kind != "授权" or r.state == "已替代":
            continue
        quota, delegation = grant_terms(r.activation)
        c.execute(
            "INSERT INTO memory_grants VALUES(?,?,?,?,?)", (book, revision, r.id, quota, delegation)
        )
        if r.subject and r.speaker and r.state == "已核":
            grants.append(r)
    for event in records:
        if event.kind != "行使" or event.state != "已核" or not event.subject:
            continue
        raw = claims[event.candidate].item.段号与原句
        # Only an expressly identified, unique grant can consume a use. No inferred authority.
        matches = [
            r
            for r in grants
            if r.subject == event.subject
            and r.content == event.content
            and r.day is not None
            and event.day is not None
            and r.day <= event.day
            and any("依" + r.speaker_name + "授权" in p.原句 for p in raw)
        ]
        if len(matches) == 1:
            grant = matches[0]
            quota, _ = grant_terms(grant.activation)
            if quota is not None:
                used = c.execute(
                    "SELECT count(*) FROM memory_exercise WHERE book_id=? AND revision=? AND grant_id=?",
                    (book, revision, grant.id),
                ).fetchone()[0]
                check(used < quota, "grant_usage_conflict")
            c.execute(
                "INSERT INTO memory_exercise VALUES(?,?,?,?)",
                (book, revision, matches[0].id, event.id),
            )


def issue(c, book, revision, verified, rows):
    profiles, assigned, unique = _identities(c, book, revision, verified)
    claims = verified.approved | verified.unresolved
    ids = {n: i for i, n in enumerate(sorted(claims), 1)}
    locations = {}
    records = []
    old = verified.superseded
    for n, rid in ids.items():
        source = claims[n]
        item = source.item
        info = item.原称与内容
        profile = profiles.get(n)
        if profile and profile.原称 != info.原称:
            profile = None
        moment = item.适用时点或章位
        disclosure = item.谁知情与何时能公开.公开时点
        chapter = coordinate(moment.叙述章位, "章")
        visible = coordinate(disclosure, "章")
        unresolved = n in verified.unresolved
        subject = None if unresolved else assigned.get(n, unique.get(info.原称))
        target = None if unresolved else unique.get(info.内容)
        speaker = None if unresolved else unique.get(info.说者)
        kind, state = ("未决", "待证") if unresolved else classify(item)
        if (
            kind == "授权"
            and (not subject or not speaker)
            or kind == "关系"
            and (not subject or not target)
        ):
            state = "待证"
        if kind == "授权" and info.条件 != UNKNOWN and grant_terms(info.条件) == (None, "待证"):
            state = "待证"
        if n in old:
            state = "已替代"
        access = "规划"
        if (
            visible is not None
            and state == "已核"
            and kind in ("事实", "事件", "关系", "说法")
            and info.条件 == UNKNOWN
            and len(source.evidence) == 1
            and subject is not None
            and (moment.叙述章位 == UNKNOWN or chapter is not None)
        ):
            access = "限场"
        record = Record(
            rid,
            n,
            item.类别,
            kind,
            state,
            subject,
            target,
            speaker,
            info.原称,
            info.动作,
            info.内容,
            info.说者,
            info.性质,
            info.否定,
            info.条件,
            moment.故事时间,
            coordinate(moment.故事时间, "日"),
            moment.叙述章位,
            chapter,
            disclosure,
            visible,
            access,
            ids.get(old.get(n)),
        )
        c.execute(
            """INSERT INTO memory_records(book_id,revision,id,candidate,category,kind,state,
                subject,target,speaker,name,action,content,speaker_name,nature,negative,activation,
                story,day,position,chapter,disclosure,visible_at,access,replaced_by)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (book, revision, *astuple(record)),
        )
        _proof(c, book, revision, record, source, rows, profile, locations)
        _knowledge(c, book, revision, record, item, unique)
        records.append(record)
    _identity_options(c, book, revision, ids, verified.unresolved)
    _authority(c, book, revision, records, claims)
    for rule in verified.conditions:
        official = replace(rule, owner=ids[rule.owner], lhs=ids[rule.lhs], rhs=ids.get(rule.rhs))
        c.execute(
            "INSERT INTO memory_conditions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (book, revision, *astuple(official)),
        )
    return tuple(ids.items())
