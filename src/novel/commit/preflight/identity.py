"""Resolve actual V01 participants before comparing them with a planned result."""

from collections import defaultdict

from novel.memory.transfer.view import distinct_mention
from novel.planning.actions.evidence import witnessed
from novel.planning.actions.terms import boundary, visual
from novel.verify.extract.roles import compatible, named


def debuts(c, book, last, plan, agg, verdict, active):
    """Resolve proposed roles only on this candidate's own E01 occurrences."""
    from novel.book.resolve.protocol import normalized
    from novel.verify.review.protocol import introductions

    declared = defaultdict(set)
    for key, kind in getattr(plan.graph, "entities", {}).items():
        if key.startswith(f"拟议{kind}:"):
            declared[key.partition(":")[2]].add(key)
    approved = defaultdict(set)
    roots = defaultdict(set)
    introduced = set()
    for proof in introductions(verdict):
        name = proof.原称
        key = f"拟议{proof.类别}:{name}"
        roots[normalized(name)].add((key, proof.首次变化号))
        row = agg.changes[proof.编号 - 1]
        approved[row.key, proof.角色].add(key)
        introduced.update(q.spans for q in row.mentions if q.quote == name)
    opening = {normalized(m.spelling) for m in getattr(plan.graph.memory, "mentions", ())}
    seen = {}

    def allowed(name, key, row, role):
        label = normalized(name)
        if (
            not named(name)
            or label in opening
            or key.partition(":")[2] != name
            or len(roots[label]) > 1
            or declared[name] - {key}
            or set(active.get(name, ())) - {key}
        ):
            return False
        if name not in seen:
            seen[name] = (
                c.execute(
                    """SELECT count(*),count(entity_id) FROM chapter_mentions
                   WHERE book_id=? AND chapter<=? AND spelling=?""",
                    (book, last, name),
                ).fetchone()
                if last
                else (0, 0)
            )
        count, bound = seen[name]
        # An old mention can remain unresolved while a later independently
        # attested appearance obtains a new identity. Never rebind the old text.
        if bound:
            return False
        if count or roots[label]:
            return key in approved[row, role]
        return key in declared[name]

    return declared, approved, allowed, introduced


def archive(c, book, last, memory, active):
    """D06 identities and explicit bindings in the already locked prefix only."""
    aliases = defaultdict(set)
    proposals = defaultdict(set)
    for row in memory.records:
        # A D06 requirement can name an identified person without the act having occurred.
        if row.state not in ("已核", "待办", "生效"):
            continue
        for name, n in (
            (row.name, row.subject),
            (row.content, row.target),
            (row.speaker_name, row.speaker),
        ):
            if n and named(name):
                aliases[name].add(n)
    if last:
        for name in active:
            # E02 already replayed the current cut, including V03 corrections.
            # The unedited mention journal would resurrect split identities.
            aliases[name].update(
                int(k.removeprefix("实体")) for k in active.get(name, ()) if k.startswith("实体")
            )
        for key, n in c.execute(
            """SELECT proposal,entity_id FROM chapter_entities
               WHERE book_id=? AND chapter<=? AND proposal IS NOT NULL""",
            (book, last),
        ):
            proposals[key].add(n)
    return aliases, proposals


def conflicts(agg, aliases, introduced):
    """One occurrence can serve several roles. A conflicting identity invalidates all of them."""
    blocked = set()
    longer = {}
    for row in agg.changes:
        for q in row.mentions:
            name = q.quote
            old = aliases.get(name)
            if old and (q.spans in introduced or distinct_mention(agg.candidate.version, q)):
                # A new namesake cannot inherit the old identity even as a second role.
                blocked.add(q.spans)
                continue
            if name not in longer:
                longer[name] = tuple(
                    label
                    for label, ids in aliases.items()
                    if len(label) > len(name)
                    and name in label
                    and ids
                    and not (ids == old and len(ids) == 1)
                )
            if not longer[name] or len(q.spans) != 1:
                continue
            hit = q.spans[0]
            # Resolve against the whole original paragraph, including portions
            # omitted by a narrow V01 quote. A different occurrence is irrelevant.
            if any(
                span.start <= hit.start and hit.end <= span.end
                for label in longer[name]
                for match in agg.candidate.version.locate(hit.paragraph, label).candidates
                for span in match.spans
                if span.paragraph == hit.paragraph
            ):
                blocked.add(q.spans)
    return blocked


def canonical(key, proposals):
    """A previously issued local key must point to exactly one permanent entity."""
    options = proposals.get(key)
    if not options:
        return key
    return f"实体{next(iter(options))}" if len(options) == 1 else None


def bindings(c, snapshot, plan, agg, *, active, verdict=None):
    """Build a read-only role index without supplying any planned identities as evidence."""
    from novel.commit.publish.entities import links

    changes = {i: row for i, row in enumerate(agg.changes, 1)}
    rows = [(i, "change", row) for i, row in changes.items()]
    rows.extend((i, "doubt", row) for i, row in enumerate(agg.doubts, len(rows) + 1))
    _, _, participants = links(rows, {})
    aliases, proposals = archive(
        c, snapshot.book_id, snapshot.last_chapter, plan.graph.memory, active
    )
    # E09 attaches each doubt to the exact overlapping occurrences, not every namesake.
    blocked = {spans for i, _, _, spans, *_ in participants if i not in changes}
    # A proposed key is usable only at an independently located role on the
    # ruled change. It is not an alias for any earlier or unbound occurrence.
    tentative, _, allowed, introduced = debuts(
        c, snapshot.book_id, snapshot.last_chapter, plan, agg, verdict, active
    )
    blocked.update(conflicts(agg, aliases, introduced))
    actual = defaultdict(lambda: defaultdict(set))
    for i, role, name, spans, observation, *_ in participants:
        if role == "提及" or not spans or spans in blocked or name in ("未说明", "待证", "无"):
            continue
        if role == "感知者" and not witnessed(changes[i], name, observation, sight=True):
            continue
        options = aliases[name]
        if len(options) == 1:
            actual[changes[i].key][role].add(f"实体{next(iter(options))}")
        elif not options and len(tentative[name]) == 1:
            key = next(iter(tentative[name]))
            kind = plan.graph.entities[key]
            if not compatible(changes[i].item, role, kind):
                continue
            if proposals.get(key) or not allowed(name, key, changes[i].key, role):
                continue
            actual[changes[i].key][role].add(key)

    selected = {row.key: row for row in agg.changes}

    def valid(action, outcome, row):
        # A V02 correction may keep the key while changing both the text and the participants.
        if selected.get(row.key) != row:
            return False
        roles = actual[row.key]

        def matches(role, keys):
            expected = {canonical(k, proposals) for k in keys}
            return bool(keys) and len(expected) == len(keys) and expected <= roles[role]

        actor = "知情者" if row.item.种类 == "知情" else "主体"
        if row.item.种类 == "物件":
            return (
                matches("交出方", action.执行者)
                and matches("对象", outcome.对象 or action.对象)
                and matches("接收方", outcome.受众)
            )
        if not matches(actor, action.执行者):
            return False
        targets = outcome.对象 or action.对象
        if targets and not matches("对象", targets):
            return False
        if visual(boundary(action)) and outcome.受众 and not matches("感知者", outcome.受众):
            return False
        if row.item.种类 == "言语" and outcome.受众:
            return matches("听者", outcome.受众)
        return True

    return valid
