"""K03. Look back from a real planning or P08 task. A match is never a fact."""

import json
from dataclasses import dataclass, replace

from novel.core.material import Citation, MaterialError, Request, Status, Versions
from novel.core.material.model import check, number
from novel.gateway.dispatch import journal
from novel.memory import ability, authority, knowledge, ledger, voice
from novel.memory.replay.projection import Event
from novel.memory.search import _limits
from novel.prompts import RoundKey
from novel.storage.commit import _snapshot
from novel.workflow import graph

from . import Continuity, read


def _view(search, task):
    view = search.db.read(lambda c: search.view(c, task))
    check(
        view
        and (
            view.role in ("P03", "P07")
            and view.allowed is None
            or view.role == "P08"
            and view.address
            and view.allowed is not None
        ),
        "outside_scope",
    )
    return view


def _passage(search, task, hit):
    # Stop at chapter edges and never skip a missing paragraph.
    for start, end in ((-1, 1), (0, 2), (-2, 0), (-1, 0), (0, 1)):
        if hit.position[1] + start < 1:
            continue
        try:
            return search.expand(task, hit, start, end)
        except MaterialError as exc:
            if str(exc) != "outside_scope":
                raise
    return hit.citation


def recall(search, task, query) -> tuple[Citation, ...]:
    """H01 locates up to three comparable passages, including material with no event tags."""
    view = _view(search, task)
    result = search.ask(task, query)
    check(result.status in (Status.OK, Status.EMPTY), result.reason or "missing_history")
    # Several early and late hits can be adjacent lines of the same encounter.
    # Prefer its direct match, then ask once inside those boundaries for the other recent chapter.
    anchors = {}
    for hit in sorted(result.hits, key=lambda h: "lexical" not in h.routes):
        anchors.setdefault(hit.position[0], hit)
    if not (query.cause or query.holder) and len(anchors) >= 2 and min(anchors) + 1 < max(anchors):
        middle = search.ask(task, replace(query, first=min(anchors) + 1, last=max(anchors) - 1))
        check(middle.status in (Status.OK, Status.EMPTY), middle.reason or "missing_history")
        for hit in sorted(middle.hits, key=lambda h: "lexical" not in h.routes):
            anchors.setdefault(hit.position[0], hit)
    slices = _limits(view)
    chapters = sorted(anchors)
    selected = []
    for n in chapters[:1] + chapters[1:][-2:]:
        hit = anchors[n]
        if view.role == "P08":
            stamp = slices.get(hit.position)
            check(stamp, "changed_permission")
            if not stamp.day <= stamp.learned <= view.day:
                continue
            q = hit.citation
        else:
            q = _passage(search, task, hit)
        if q not in selected:
            selected.append(q)
    check(_view(search, task) == view, "changed_permission")
    return tuple(selected)


@dataclass(frozen=True, repr=False)
class Message:
    received: knowledge.Finding
    truth: knowledge.Finding
    paths: tuple[tuple[int, ...], ...]


def message(trace, words, recipient, *, day):
    """A path shows how someone could repeat words, not whether the words are true."""
    heard = trace.received(recipient, words, day=day)
    spoken = {s.event for s in trace.private(words, day=day)}
    return Message(
        heard,
        trace.fact(words, day=day),
        tuple(trace.chain(e) for e in heard.evidence if e in spoken),
    )


def permissions(projection, needs, *, day):
    rights = authority.Authority(projection, day)
    return {need: rights.decide(need) for need in needs}


@dataclass(frozen=True, repr=False)
class Goal:
    status: str
    evidence: tuple[Event, ...]


@dataclass(frozen=True, repr=False)
class Promise:
    source: Event
    results: tuple[Event, ...]


def _archive(c, snapshot, volume, chain):
    """Verify the original F02 selection without trying to resume its obsolete task."""
    from novel.planning.handoff import protocol
    from novel.planning.handoff.ledger import Turn

    number(volume, 1)
    b = snapshot.book_id
    row = c.execute(
        """SELECT h.*,u.expected,u.input_sha256,u.receipt_id
       FROM handoff_ranges h JOIN receipts u ON u.book_id=h.book_id AND u.task_id=h.root
       JOIN book_snapshots s ON s.book_id=u.book_id AND s.snapshot_id=u.expected
       WHERE h.book_id=? AND h.volume=? AND u.operation='handoff' AND u.actual=u.expected
       AND s.commission=? AND s.last_chapter<=? AND s.plan<=? AND s.memory<=?
       ORDER BY u.receipt_id DESC LIMIT 1""",
        (b, volume, snapshot.commission, snapshot.last_chapter, snapshot.plan, snapshot.memory),
    ).fetchone()
    check(row, "wrong_handoff")
    root = row["root"]
    old = _snapshot(c, b, row["expected"])
    layout = json.loads(row["ends"])
    count = len(layout["ends"])
    final = 1 if count == 1 else count + 1
    order = [*range(1, count + 1)]
    if count > 1:
        if layout["look"]:
            order.append(0)
        order.append(final)
    steps = {
        t["step"]: t
        for t in c.execute(
            """SELECT x.*,t.result_ref FROM handoff_turns x
        JOIN tasks t USING(book_id,task_id) WHERE x.book_id=? AND x.root=?""",
            (b, root),
        )
    }
    check(steps.keys() == set(order), "incomplete_handoff")
    req = Request(
        b,
        "planning",
        root,
        f"交接{root}",
        old,
        dict(basis=row["basis"], selected=tuple(steps[i]["selected"] for i in order)),
    )
    check(req.fingerprint == row["input_sha256"], "wrong_handoff")
    t = steps[final]
    key = RoundKey("F02", "main" if final == 1 else "merge")
    answer = protocol.Answer.model_validate_json(
        journal.selected(c, b, t["task_id"], t["result_ref"], key), strict=True
    )
    signed = Turn(final, None, t["scope"], t["task_id"], t["packet"])
    check(
        signed.stamp(t["result_ref"], answer) == t["selected"]
        and answer.覆盖卷章与版本.卷号 == volume,
        "changed_handoff_reply",
    )
    pages = [f for f in chain.frames if f.volume == volume]
    check(
        [(f.chapter, f.version.text.source.revision, f.receipt) for f in pages]
        == [(p.章号, p.定稿号, p.收据) for p in answer.覆盖卷章与版本.章序],
        "wrong_handoff",
    )
    excluded = {e.event for e in chain.projection.unresolved}
    events = {e.event: e for e in chain.projection.events if e.event not in excluded}

    def resolve(ref):
        e = events.get(ref.事件号)
        check(
            e
            and e.memory <= old.memory
            and e.chapter == ref.章号
            and chain.frames[e.chapter - 1].volume == volume
            and any(
                q.spans[0].paragraph == ref.段号 and q.quote == ref.原句 for q in e.row.citations
            ),
            "changed_event",
        )
        return e

    goals = {x.目标号: Goal(x.判断, tuple(resolve(i) for i in x.依据)) for x in answer.目标对照}
    promises = tuple(
        Promise(resolve(x.承诺), tuple(resolve(i) for i in x.履行))
        for x in answer.四类交接.人物承诺
    )
    return str(row["receipt_id"]), goals, promises


@dataclass(frozen=True, repr=False)
class Planning:
    snapshot: Versions
    passages: tuple[Citation, ...]
    receipt: str | None
    goals: dict[int, Goal]
    promises: tuple[Promise, ...]
    chain: Continuity
    reunion: voice.Reunion | None
    trace: knowledge.Trace
    rights: dict[authority.Need, authority.Decision]
    skills: ability.Index
    balances: dict[ledger.Account, ledger.Balance]

    def ability(self, question):
        check(question.day == self.chain.day, "wrong_day")
        return self.skills.p07(question)

    def journey(self, actor, destination):
        number(actor, 1)
        number(destination, 1)
        check(self.chain.day is not None, "missing_day")
        current = self.chain.view
        key = f"实体{actor}"
        origin = current.positions.get(key)
        moving = current.travel.get(key)
        route = (
            current.routes.get((origin.target, f"实体{destination}"))
            if origin and not moving
            else None
        )
        return origin, moving, route

    def goal(self, index):
        check(index in self.goals, "unknown_goal")
        return self.goals[index]

    @property
    def outstanding(self):
        return tuple(item for item in self.promises if not item.results)

    def by_result(self, event):
        return tuple(p for p in self.promises if any(e.event == event for e in p.results))


@dataclass(frozen=True, repr=False)
class Visible:
    passages: tuple[Citation, ...]
    voice: voice.Passage | None


def for_task(search, task, query, *, day, volume=None, scene=None, needs=(), accounts=()):
    """Rebuild private conditions at a story day or return only the authorized P08 excerpts."""
    if day is not None:
        number(day)
    else:
        check(not (needs or accounts), "missing_day")
    scope = _view(search, task)
    s = scope.snapshot
    check(scope.cutoff == s.last_chapter and scope.cutoff > 0, "outside_scope")
    excerpts = recall(search, task, query)

    def build(c):
        check(search.view(c, task) == scope, "changed_permission")
        chain = read(c, search.store, s, day=day)
        index = voice.Index(s, chain, {}) if scene else None
        if scope.role == "P08":
            check(
                scope.day == day
                and not (needs or accounts or volume is not None)
                and graph.current(c, s.book_id, task)["chapter"] == scope.cutoff + 1,
                "outside_scope",
            )
            # The excerpt-only path has no H03 scene to call E13.visible for it.
            number(scope.viewpoint, 1)
            check(scope.viewpoint in chain._people, "unknown_viewpoint")
            permitted = {q for a in scope.allowed if (q := chain._excerpt(a))}
            check(all(q in permitted for q in excerpts), "outside_scope")
            return Visible(excerpts, index.writer(scene, scope) if index else None)
        receipt, goals, promises = (
            _archive(c, s, volume, chain) if volume is not None else (None, {}, ())
        )
        projection = chain.projection
        versions = {f.chapter: f.version for f in chain.frames}
        trace = knowledge.Trace(projection, versions)
        rights = permissions(projection, needs, day=day) if needs else {}
        skills = ability.Index(s, chain.frames, projection, {})
        balances = {}
        if accounts:
            stock = ledger._replay(
                projection, versions, day, ledger.opening_entries(c, search.store, s)
            )
            balances = {key: stock.balance(key) for key in accounts}
        return Planning(
            s,
            excerpts,
            receipt,
            goals,
            promises,
            chain,
            index.plan(scene) if index else None,
            trace,
            rights,
            skills,
            balances,
        )

    result = search.db.read(build)
    check(_view(search, task) == scope, "changed_permission")
    return result


def revisit(desk, previous, permit, current, lease, task):
    """Only an existing question plus an actual new planning choice may request another read."""
    if not (
        current.parent.book_id == previous.parent.book_id == desk.book
        and current.purpose == previous.purpose == "规划"
        and current.decision == previous.decision
        and current.mutable
        and current.changed
        and current.drafted
        and current.revisit
        and current.triggered_by == "默认"
        and {b.text.strip() for b in current.basis} - {b.text.strip() for b in previous.basis}
    ):
        return None
    fresh = desk._permit(current)
    if not fresh or fresh.token == permit.token:
        return None
    evidence = desk.db.read(
        lambda c: c.execute(
            """SELECT 1 FROM learning_questions q
        JOIN receipts r USING(book_id,task_id)
        WHERE q.book_id=? AND q.scope=? AND q.topic=? AND q.outcome IS NOT NULL AND r.operation='dispatch'""",
            (desk.book, previous.scope(permit), previous.scope()),
        ).fetchone()
    )
    if not evidence:
        return None
    return desk.open(current, lease, task)
