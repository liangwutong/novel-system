"""Link actual roles to exact mentions in the final text. No identity by spelling alone."""

import re
from collections import defaultdict

from novel.commit.preflight import identity
from novel.commit.preflight.events import carried
from novel.memory.transfer.view import first_holding
from novel.planning.actions.evidence import identified
from novel.planning.actions.terms import boundary, visual
from novel.verify.extract.roles import roles


def _receipt(row):
    """Locate the receipt in a direct handoff, keeping the offer distinct."""
    e = row.item
    if (
        e.种类 != "物件"
        or e.后态 != "已接收"
        or len(row.citations) != 1
        or len(row.source.spans) != 1
    ):
        return None
    giver, receiver, asset = e.附项.交出方, e.附项.接收方, e.对象
    text = row.source.quote
    if len({giver, receiver, asset}) != 3 or text.count(giver) != 1 or text.count(receiver) != 2:
        return None
    if text.count(asset) == 1:
        # Only one object in two adjacent clauses. The repeated addressee is
        # also the subject of the affirmative receipt, whose object is elided.
        g, r, a = map(re.escape, (giver, receiver, asset))
        found = re.fullmatch(
            rf"{g}(?:把|将){a}(?:(?:递|交|送)到{r}手里|(?:递给|交给|交予|递予){r})"
            rf"[，,。] *(?P<receipt>{r}(?:当面|当场|亲手|已经|已)?(?:接过|接收|收下|收到)(?:了)?)[。！!]?",
            text,
        )
        return found["receipt"] if found else None
    if text.count(asset) != 2:
        return None
    reports = defaultdict(set)
    for observer in e.感知者:
        if observer.原称 in (giver, receiver):
            reports[observer.所见所闻].add(observer.原称)
    if len(reports) != 1:
        return None
    ((quote, people),) = reports.items()
    if len(people) != 2 or text.count(quote) != 1:
        return None
    before = text.partition(quote)[0].rstrip(" ，,。；;")
    # The earlier mention must be the direct addressee of the handoff, not e.g.
    # another person with the same name elsewhere in the paragraph.
    if (
        giver in before
        and asset in before
        and before.endswith(("给" + receiver, "交予" + receiver, "递予" + receiver))
        and quote.startswith(receiver)
        and quote.endswith(asset)
        and re.fullmatch(
            "(?:当场|已|已经)?(?:接过|接收|收下|收到)", quote[len(receiver) : -len(asset)]
        )
    ):
        return quote
    return None


def bindings(state):
    """E08 numbers refer to the amended array, not the original extraction batches."""
    binding = defaultdict(lambda: defaultdict(set))
    changes = state.review.aggregate.changes

    def handoff(row, actors, objects, audience):
        item = row.item
        roles = binding[row.key]
        roles["交出方"].update(actors)
        roles["接收方"].update(audience)
        roles["对象"].update(objects)
        if item.主体 == item.附项.交出方:
            roles["主体"].update(actors)
        elif item.主体 == item.附项.接收方:
            roles["主体"].update(audience)

    def bind(numbers, actors, objects, audience, decision=None, *, action=None):
        for n in numbers:
            row = changes[n - 1]
            item = row.item
            roles = binding[row.key]
            if item.种类 == "物件":
                if item.后态 != "已接收":
                    continue
                if decision and (observed := _receipt(row)) and decision.动作 not in observed:
                    continue
                handoff(row, actors, objects, audience)
                if sent := getattr(state, "dispatches", {}).get(n):
                    handoff(changes[sent - 1], actors, objects, audience)
                continue
            elif item.种类 == "知情":
                roles["知情者"].update(actors)
            else:
                roles["主体"].update(actors)
            roles["对象"].update(objects)
            if item.种类 == "言语":
                roles["听者"].update(audience)
            if item.种类 != "物件" and action and visual(boundary(action)):
                roles["感知者"].update(audience)

    if state.terminal:
        report = state.terminal.decision
        for entry in (*report.逐项, *report.自拟结果):
            for act in entry.谁做了什么:
                bind(act.变化序号, act.执行者, [act.对象], act.接收者, act)
    else:
        for i, duty in carried(state.plan):
            action = state.plan.graph.actions[i]
            for j, result in enumerate(action.预期结果, 1):
                bind(
                    state.evidence[duty.action, j],
                    action.执行者,
                    result.对象 or action.对象,
                    result.受众,
                    action=action,
                )
        # A local occurrence can also identify a participant. The action label alone
        # is not evidence that a proposed actor performed a different event.
        for (i, j), numbers in state.local_evidence.items():
            action = state.plan.graph.actions[i]
            result = action.预期结果[j - 1]
            for n in numbers:
                item = changes[n - 1].item
                observed = identified(item, result)
                accepted = (
                    item.种类 == "物件"
                    and item.后态 == "已接收"
                    and result.动作 in ("交给", "交出", "交付", "归还")
                )
                if observed or accepted:
                    bind(
                        (n,), action.执行者, result.对象 or action.对象, result.受众, action=action
                    )
        # A scene's approved viewpoint and the writer's sealed name must agree.
        # This supports only an actual reception, never an intended audience.
        scenes = state.plan.proposal.场次与候选材料编号
        if len(scenes) == 1 and scenes[0].视角.startswith("实体"):
            calls = state.review.aggregate.candidate.manifest["calls"]
            for row in changes:
                x = row.item
                if x.种类 not in ("言语", "称谓", "知情"):
                    continue
                name = calls[0]["viewpoint"]
                if x.种类 == "知情" and x.主体 == name:
                    binding[row.key]["知情者"].add(scenes[0].视角)
                elif any(p.原称 == name and p.所见所闻 in row.source.quote for p in x.感知者):
                    binding[row.key]["感知者"].add(scenes[0].视角)
    return binding


def _opening(c, book, chapter, memory):
    if chapter == 1:
        c.execute(
            """INSERT INTO chapter_entities(book_id,entity_id,kind,opening_revision)
            SELECT e.book_id,e.id,e.kind,e.revision FROM memory_entities e
            JOIN memory_publications p USING(book_id,revision)
            JOIN receipts r USING(book_id,operation,request_id)
            WHERE e.book_id=? AND r.receipt_id=?""",
            (book, memory.receipt),
        )


def links(rows, agreed):
    """Find the exact occurrences and the narrower set of supported identity links."""
    occurrences = {}
    assertions = defaultdict(dict)
    questions = defaultdict(list)
    participants = []
    for event, group, row in rows:
        labels = defaultdict(list)
        for i, q in enumerate(row.mentions, 1):
            occurrences.setdefault(q.spans, (event, i, q.quote))
            labels[q.quote].append(q.spans)
        if group == "doubt":
            for q in row.citations:
                for span in q.spans:
                    questions[span.paragraph].append((span, event))
            continue
        claims = agreed.get(row.key, {}) if group == "change" else {}
        remaining = {q.spans: q.quote for q in row.mentions}
        receipt = _receipt(row) if group == "change" else None
        for role, name, observation, path, stance in roles(row.item):
            hits = labels.get(name, ())
            if receipt and name in (row.item.附项.接收方, row.item.对象) and len(hits) > 1:
                offset = row.source.spans[0].start + row.source.quote.index(receipt)
                hits = [
                    ss
                    for ss in hits
                    if offset <= ss[0].start and ss[0].end <= offset + len(receipt)
                ]
            found = hits[0] if len(hits) == 1 else None
            if found:
                remaining.pop(found, None)
                for key in claims.get(role, ()):
                    assertions[found][key] = (event, role)
            participants.append((event, role, name, found, observation, path, stance))
        # Keep every unused occurrence distinct, including the preceding offer.
        for spans, name in remaining.items():
            participants.append((event, "提及", name, spans, "", "", ""))

    # An explicit V01 doubt has citations but normally no mentions. Only its
    # intersecting occurrences are unresolved, even if the label recurs elsewhere.
    for spans, (_, _, name) in occurrences.items():
        overlap = {
            event
            for s in spans
            for q, event in questions.get(s.paragraph, ())
            if s.start < q.end and q.start < s.end
        }
        if overlap:
            assertions.pop(spans, None)
            for event in sorted(overlap):
                participants.append((event, "提及", name, spans, "", "", ""))
    return occurrences, assertions, participants


def _custody(state, agreed):
    """Attach a known viewpoint to a reviewed physical role, never to a planned outcome."""
    for row in state.review.aggregate.changes:
        item = row.item
        if not (item.种类 == "物件" and item.附项.事项 == "持有") and not first_holding(item):
            continue
        for first, last, key, label in state.scene_views:
            if not key.startswith("实体") or not all(
                first <= span.paragraph <= last for q in row.citations for span in q.spans
            ):
                continue
            # links() still requires one exact mention. Conflicts, V01 doubts
            # and ambiguous prior identities override the scene association.
            for role, name, *_ in roles(item):
                if role in ("主体", "接收方", "交出方") and name == label:
                    agreed[row.key][role].add(key)
            break


def write(c, after, state, rows):
    """Run after registering the final spans and before inserting the chapter lock."""
    book, chapter = after.book_id, after.last_chapter
    memory = state.plan.graph.memory
    agreed = bindings(state)
    _custody(state, agreed)
    kinds = dict(state.plan.graph.entities)
    _, approved, allowed, introduced = identity.debuts(
        c,
        book,
        chapter - 1,
        state.plan,
        state.review.aggregate,
        state.review.verdict,
        state.active_aliases,
    )
    for (row, role), keys in approved.items():
        for key in keys:
            if allowed(key.partition(":")[2], key, row, role):
                kinds[key] = key.partition(":")[0].removeprefix("拟议")
                agreed[row][role].add(key)
    by_event = {event: row.key for event, kind, row in rows if kind == "change"}
    occurrences, assertions, participants = links(rows, agreed)
    _opening(c, book, chapter, memory)
    archive, prior = identity.archive(
        c,
        book,
        chapter - 1,
        memory,
        state.active_aliases,
    )
    for spans in identity.conflicts(state.review.aggregate, archive, introduced):
        assertions.pop(spans, None)
    last = c.execute(
        "SELECT coalesce(max(entity_id),0) FROM chapter_entities WHERE book_id=?", (book,)
    ).fetchone()[0]
    cursor = c.execute(
        "SELECT coalesce(max(mention_id),0) FROM chapter_mentions WHERE book_id=?", (book,)
    ).fetchone()[0]
    cursor = max(cursor, max((m.id for m in memory.mentions), default=0))
    numbers = {}
    minted = {}
    for spans, (event, quote, name) in occurrences.items():
        cursor += 1
        numbers[spans] = cursor
        options = archive[name]
        keys = {
            known: proof
            for key, proof in assertions[spans].items()
            if (known := identity.canonical(key, prior))
        }
        target, reason = None, "待辨"
        proposals = {
            key
            for key, (origin, role) in keys.items()
            if key.startswith("拟议") and allowed(name, key, by_event[origin], role)
        }
        if len(options) + len(proposals) == 1:
            if proposals:
                key = next(iter(proposals))
                if key not in minted:
                    local = len(minted) + 1
                    minted[key] = last + local
                    c.execute(
                        "INSERT INTO chapter_entities VALUES(?,?,?,NULL,?,?,?)",
                        (book, minted[key], kinds[key], chapter, local, key),
                    )
                target, reason = minted[key], key
            else:
                number = next(iter(options))
                if f"实体{number}" in keys:
                    target, reason = number, f"实体{number}"
        if target is not None:
            source, role = keys[reason]
            reason = f"事件{source}·{role}·{reason}"
        c.execute(
            """INSERT INTO chapter_mentions(book_id,chapter,mention_id,event_id,quote_no,spelling,entity_id,basis)
            VALUES(?,?,?,?,?,?,?,?)""",
            (book, chapter, cursor, event, quote, name, target, reason),
        )
        if target is None:
            c.executemany(
                "INSERT INTO chapter_mention_options VALUES(?,?,?)",
                ((book, cursor, n) for n in sorted(options)),
            )

    c.executemany(
        "INSERT INTO event_participants VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            (book, chapter, event, i, role, name, numbers.get(found), obs, path, stance)
            for i, (event, role, name, found, obs, path, stance) in enumerate(participants, 1)
        ),
    )
    return tuple(enumerate(minted.values(), 1))
