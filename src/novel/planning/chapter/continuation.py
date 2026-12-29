"""Bind an optional observed quotation separately from the locked narrative end."""

import json
from dataclasses import dataclass

from novel.core.material import Citation
from novel.core.material.model import MaterialError, check
from novel.core.rights.policy import fingerprint
from novel.memory import opening
from novel.planning.actions import ResultRef


@dataclass(frozen=True, slots=True)
class Observation:
    reference: str
    witness: ResultRef
    event: int
    consumers: tuple[str, ...]
    quote: Citation

    def summary(self):
        return (self.reference, tuple(self.witness), self.event, self.consumers, self.quote.quote)


@dataclass(frozen=True, repr=False)
class Cue:
    viewpoint: str
    pin: Citation
    locked: tuple
    actual: tuple
    tail: tuple
    holdings: frozenset[int]
    witness: ResultRef | None
    reference: str
    users: tuple[str, ...]
    direct: bool
    event_id: int | None
    brief: tuple = ()
    heard: tuple = ()
    history: tuple = ()
    spellings: tuple[tuple[str, str], ...] = ()

    proved: tuple[Observation, ...] = ()

    def remaining_routes(self, action):
        """Return original route positions even when verified terms disappear."""
        refs = {o.reference for o in self.proved if action.行动.简称 in o.consumers}
        if not refs:
            return tuple(enumerate(action.前提, 1))
        check(action.执行者 == [self.viewpoint], "missing_direct_result")
        groups = []
        for i, group in enumerate(action.前提, 1):
            pending = [p for p in group if p.引用 not in refs or p.条件 != "无"]
            if not pending:
                return ((i, []),)
            if not any(g == pending for _, g in groups):
                groups.append((i, pending))
        return tuple(groups)

    def remaining(self, action):
        groups = [g for _, g in self.remaining_routes(action) if g]
        return action.model_copy(update={"前提": groups})


def attained(cue, slide):
    if not cue or not cue.proved:
        return frozenset()
    check(
        all(
            o.witness.version == slide.previous.graph.version
            and o.witness.book_id == slide.snapshot.book_id
            and o.quote.source.local_id == slide.snapshot.last_chapter
            for o in cue.proved
        ),
        "wrong_direct_origin",
    )
    return frozenset(o.witness for o in cue.proved)


def _observed_transfer(receipt, events, result, person, chain):
    """One locked receipt can share its exact citation with a viewpoint's action."""
    from novel.memory.continuity import _roles
    from novel.planning.actions.evidence import HANDOFF, identified

    receivers = [p for p in receipt.parties if p.role == "接收方"]
    if (
        _roles(receipt, "交出方") != {person}
        or len(receivers) != 1
        or not receivers[0].entity
        or None in _roles(receipt, "对象")
        or len(_roles(receipt, "对象")) != 1
        or [chain.entity(key) for key in result.受众] != [receivers[0].entity]
    ):
        return None
    same = [e for e in events if e.row.citations == receipt.row.citations]
    actions = [e for e in same if e.row.item.种类 == "行动" and e.row.item.附项.动作 in HANDOFF]
    if len(actions) != 1 or sum(e.row.item.种类 == "物件" for e in same) != 1:
        return None
    action = actions[0]
    if (
        identified(action.row.item, result)
        and receivers[0].name in action.row.item.附项.结果
        and _roles(action, "主体") == {person}
        and _roles(action, "对象") == _roles(receipt, "对象")
    ):
        return action
    return None


def read(
    c,
    store,
    snapshot,
    receipt,
    *,
    actions=(),
    chain=None,
    moment=None,
    occasion=None,
    planning=False,
    target=None,
):
    # E13 imports the lock gate. Keep the dependency at the read boundary.
    from novel.memory import continuity, knowledge

    from .history import recall
    from .ledger import results

    if chain is None:
        chain = continuity.read(c, store, snapshot, receipt=receipt)
    f = chain.last
    previous = results(c, f.request.expected)
    scenes = previous.proposal.场次与候选材料编号
    check(
        f.volume == previous.position.volume.index and not f.terminal and scenes,
        "different_scene",
    )
    viewpoint = scenes[-1].视角
    row = c.execute(
        """SELECT manifest FROM candidate_handoffs
        WHERE book_id=? AND parent=? AND writer=?""",
        (snapshot.book_id, previous.task, f.request.payload["writer"]),
    ).fetchone()
    check(row, "missing_assignment")
    manifest = json.loads(row[0])
    check(
        fingerprint(manifest) == f.request.payload["candidate"]
        and manifest["scene"] == 1
        and manifest.get("last_scene", 1) == len(scenes),
        "changed_assignment",
    )
    # E13 has checked the locked paragraph ends against the accepted scene calls.
    # A pending tail must not push the seam back into a different writing unit.
    groups = f.request.payload.get("scene_days", ())
    previous_end = groups[-2][0] if len(groups) > 1 else 0
    # Scene numbers and paragraph numbers diverge after batching or a V04 edit.
    # Use the first paragraph of the final timeline confirmed by E08.
    first = f.request.payload.get("time_start")
    if any(scene.time_cut for scene in scenes[1:]):
        check(first in {end + 1 for end, _ in groups[:-1]}, "wrong_story_time")
    else:
        check(first == (1 if scenes[0].time_cut else None), "wrong_story_time")
    # A dated hearing can outlast the adjacent chapter. The most recent cut
    # remains in force on a later ordinary continuation, including after restart.
    since = next(
        (
            (page.chapter, page.request.payload["time_start"])
            for page in reversed(chain.frames)
            if "time_start" in page.request.payload
        ),
        None,
    )
    # A later V04 can target an earlier unit. Follow the last prose unit, not send order.
    calls = manifest["calls"]
    tail = next(x for x in reversed(calls) if "repair_scene" not in x) if groups else calls[0]
    name = tail["viewpoint"]
    memory = opening.planning(c, snapshot)
    records = memory.records
    known = {r.subject for r in records if r.name == name and r.state == "已核"}
    # The lock binds the previous P07 results to events, independently of where
    # the last scene ends. A short witnessed quotation is optional writer context.
    from novel.planning.actions.evidence import HANDOFF, supports
    from novel.planning.actions.terms import boundary
    from novel.planning.impact.records import _links

    volume = previous.position.volume
    if viewpoint in ("旁观", "全知") or viewpoint.startswith("拟议"):
        check(name == viewpoint.partition(":")[2] or name == viewpoint, "unresolved_viewpoint")
        person = chain.entity(viewpoint)
        if person not in chain._people:
            person = None
    else:
        check(
            len(known) == 1 and None not in known and viewpoint == f"实体{next(iter(known))}",
            "unresolved_viewpoint",
        )
        person = next(iter(known))

    links = _links(c, f, previous)
    uncertain = {e.event for e in chain.projection.unresolved}
    events = {
        e.event: e
        for e in chain.projection.events
        if e.chapter == f.chapter and e.event not in uncertain and e.memory <= f.memory
    }
    indexes = {a.行动.简称: i for i, a in volume.graph.actions.items()}
    candidates = []
    personal_cue = None
    future = [a for u in volume.proposal.近期行动 if u.章号 == f.chapter + 1 for a in u.有序行动]
    wanted = {t.引用 for a in future for g in a.前提 for t in g}
    disputed = {
        s.paragraph
        for _, kind, row in f.rows
        if kind == "doubt"
        for q in row.citations
        for s in q.spans
    }
    changed = tuple(n for n, kind, _ in f.rows if kind == "change")
    pointed = {(i, j): changed[n - 1] for i, j, n in f.request.payload.get("pointed", ())}
    proved = []
    for i, a in previous.graph.actions.items():
        label = a.行动.简称
        index = indexes.get(label)
        if not index or a.执行者 != [viewpoint] or not person:
            continue
        for j, out in enumerate(a.预期结果, 1):
            ref = ResultRef(snapshot.book_id, volume.graph.version, index, j)
            ids = links.get(ref, ())
            if len(ids) != 1 or ids[0] not in events:
                continue
            occurred = events[ids[0]]
            if not supports(occurred.row, out, boundary(a)):
                continue
            event = occurred
            if out.动作 in HANDOFF:
                event = _observed_transfer(occurred, events.values(), out, person, chain)
            if not event or event.row.item.种类 != "行动":
                continue
            item = event.row.item
            if any(s.paragraph in disputed for q in event.row.citations for s in q.spans):
                continue
            subjects = {p.entity for p in event.parties if p.role == "主体"}
            if subjects != {person} or f"上案:{volume.graph.version}:{index}:{j}" not in a.依据:
                continue
            hits = {
                h
                for p in chain.projection.known(person)
                if p.event == event.event
                and p.role == "感知者"
                and p.text not in ("待证", "未说明", "无")
                for q in event.row.citations
                for s in q.spans
                for h in f.version.locate(s.paragraph, p.text, within=q).candidates
            }
            reference = f"结果:{label}:{j}"
            if len(hits) != 1:
                continue
            quote = hits.pop()
            # A locator from V02 cannot widen a quote-only observation. A nonliteral
            # rendering needs the checked change ordinal AND an independently matched result.
            if item.附项.结果 not in quote.quote and pointed.get((i, j)) != event.event:
                continue
            objects = [p for p in event.parties if p.role == "对象"]
            if len(objects) == 1 and objects[0].entity is None and item.附项.结果 in quote.quote:
                # The verified observer still has a name. Keep only a planning locator,
                # never a handover, an object identity, or a grant to quote the scene.
                if quote.spans[0].paragraph > previous_end:
                    personal_cue = quote
                continue
            targets = out.对象 or a.对象
            if (
                len(objects) != 1
                or not objects[0].entity
                or [chain.entity(key) for key in targets] != [objects[0].entity]
            ):
                continue
            # The observation only supplies the seam. Keep the result on the receipt.
            candidates.append((reference, ref, occurred, targets[0], quote))
            if reference not in wanted or any(
                word in out.动作 for word in ("交给", "交付", "交出", "归还", "移交", "接收")
            ):
                continue
            consumers = tuple(
                u.行动.简称
                for u in future
                if u.执行者 == [viewpoint]
                and any(t.引用 == reference and t.条件 == "无" for g in u.前提 for t in g)
            )
            if consumers:
                proved.append(Observation(reference, ref, event.event, consumers, quote))

    required = [x for x in candidates if any(o.witness == x[1] for o in proved)]
    exposed = [x for x in candidates if x[4].spans[0].paragraph > previous_end]
    choice = required or sorted(exposed, key=lambda x: x[2].position, reverse=True)
    # A private planning locator never confers permission to quote it to the writer.
    pin = chain.tail[-1]
    witness = None
    reference = ""
    users = []
    spellings = []
    event_id = None
    direct = False
    if choice:
        reference, witness, event, object_key, quote = choice[0]
        event_id = event.event
        direct = quote.spans[0].paragraph > previous_end
        if direct:
            pin = quote
            spellings.append((viewpoint, name))
        objects = [p for p in event.parties if p.role == "对象"]
        known_object = (
            len(objects) == 1
            and objects[0].entity is not None
            and chain.entity(object_key) == objects[0].entity
        )
        if direct and known_object and previous.graph.entities.get(object_key) == "物件":
            spellings.append((object_key, objects[0].name))
        users = next((o.consumers for o in proved if o.witness == witness), ())
    elif personal_cue:
        pin = personal_cue
        spellings.append((viewpoint, name))
    # If no event proves a requested handover, N09 must resolve it independently.
    # Do not remove a dependency by borrowing a nearby, unrelated observation.
    proof = f.request.payload["proof"]
    check(
        proof["counter"] == "正文1"
        and proof["plan"] == previous.position.volume.book.graph.version,
        "history_needs_recheck",
    )
    refs = set()
    independent = set()
    for a in actions:
        options = {p.引用 for g in a.前提 for p in g}
        independent.update(set(a.依据) - options)
        refs.update(options)
    refs.update(independent)
    holdings = set()
    for r in records:
        if (
            f"记录{r.id}" in refs
            and r.action in ("持有", "所有")
            and r.state == "已核"
            and r.negative == "否"
            and r.subject
            and r.target
        ):
            try:
                current = chain.holding(r.target, r.subject, right=r.action)
            except MaterialError as exc:
                if str(exc) != "unconfirmed_holding" or f"记录{r.id}" in independent:
                    raise
                continue
            if current == r:
                holdings.add(r.id)
            else:
                check(f"记录{r.id}" not in independent, "changed_holder")
    trace = knowledge.Trace(chain.projection, {page.chapter: page.version for page in chain.frames})
    recipient = target or viewpoint
    actor = chain.entity(recipient)
    focus = tuple(a.行动.描述 for a in actions) + tuple(
        out.场合 for a in actions for out in a.预期结果
    )
    heard = (
        trace.public(
            actor,
            day=moment or None,
            occasion=occasion,
            focus=focus,
            undated_chapter=f.chapter if moment == 0 else None,
            since=since,
        )
        if moment is not None and actor in chain._people
        else ()
    )
    return Cue(
        viewpoint,
        pin,
        proof["words"][: f.chapter],
        proof["actual"],
        chain.tail,
        frozenset(holdings),
        witness,
        reference,
        tuple(users),
        direct,
        event_id,
        trace.planning(focus=focus, person=person) if planning else (),
        heard,
        recall(snapshot, chain, actions, person) if planning else (),
        tuple(spellings),
        tuple(proved),
    )
