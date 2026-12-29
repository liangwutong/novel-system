"""E02. Replay locked evidence, optionally with a single selected candidate suffix."""

from collections import defaultdict
from dataclasses import replace

from novel.core.material import Domain
from novel.core.material.model import check
from novel.memory import opening

from .view import Asset, Basis, Chapter, Credit, Duty, Interest, View, first_holding

UNPROVED_PERMISSION = "新增权限缺少已核依据"

__all__ = [
    "UNPROVED_PERMISSION",
    "Asset",
    "Basis",
    "Chapter",
    "Credit",
    "Duty",
    "Interest",
    "View",
    "project",
    "candidate",
    "initial",
    "trial",
    "check_disputes",
]


def _apply(view, frame, n, branch=None, *, days=None):
    src = frame.version.text.source
    check(frame.number == n and src.owner_id == view.basis.book, "wrong_sequence")
    if branch is not None:
        check(src.domain is Domain.CANDIDATE and src.branch == branch, "wrong_branch")
    else:
        check(src.domain is Domain.FINAL and src.local_id == n, "not_final")

    # Order flashbacks only when every day is known. The result paragraph owns
    # the event, even if its first supporting quote is in an earlier scene.
    dated = days and all(days.values())

    def position(row):
        point = row.source.spans[-1]
        return (days[point.paragraph] if dated else 0), point.paragraph, point.end, row.key

    for row in sorted(frame.changes, key=position):
        for q in (*row.citations, *row.requirements, *row.mentions):
            frame.version.verify(q)
        day = days[row.source.spans[-1].paragraph] if days else frame.moment
        view.apply((n, *row.key), row, day, version=frame.version)


def project(
    basis: Basis, locked=(), *, provisional: Chapter | None = None, branch=None, days=None
) -> View:
    """Callers supply only confirmed chapters in order. Discard this view on a branch change."""
    view = View(basis)
    check((provisional is None) == (branch is None), "branch_required")

    for i, page in enumerate(locked, 1):
        _apply(view, page, i)
    if provisional:
        _apply(view, provisional, len(locked) + 1, branch, days=days)
    return view


def initial(c, snapshot, plan=None, *, day=None):
    """Seed from active D06 evidence. Plans provide duties and proposed names only."""
    records = opening.happened(c, snapshot, day=day)
    names = defaultdict(set)
    versions = defaultdict(set)
    starting = set()
    assets = set()
    for r in records:
        if r.negative != "否":
            continue
        if r.subject:
            actor = f"实体{r.subject}"
            names[r.name].add(actor)
            if r.action == "为" and r.content in ("原件", "副本"):
                versions[actor].add(r.content)
        if r.target:
            key = f"实体{r.target}"
            names[r.content].add(key)
            if r.subject and r.action in ("持有", "所有"):
                assets.add(key)
                starting.add(Interest(key, r.action, actor))
    catalog = {
        k: Asset(k, next(iter(versions[k])) if len(versions[k]) == 1 else "待证")
        for k in sorted(assets)
    }
    # Local aliases are hypotheses for this branch only. Once issued they must
    # resolve through active occurrences in the locked replay (including V03).
    aliases = {}
    origins = []
    if plan:
        issued = defaultdict(set)
        if snapshot.last_chapter:
            for key, n in c.execute(
                """SELECT proposal,entity_id FROM chapter_entities
                WHERE book_id=? AND chapter<=? AND proposal IS NOT NULL""",
                (snapshot.book_id, snapshot.last_chapter),
            ):
                issued[key].add(f"实体{n}")
        for key, kind in plan.graph.entities.items():
            if not key.startswith(f"拟议{kind}:"):
                continue
            if key in issued:
                if len(issued[key]) == 1:
                    aliases[key] = next(iter(issued[key]))
                continue
            names[key.partition(":")[2]].add(key)
            if kind == "物件":
                origins.append((key, plan.chapter))
    obligations = defaultdict(list)
    for action in plan.position.actions if plan else ():
        if len(action.执行者) != 1:
            continue
        for result in action.预期结果:
            targets = result.对象 or action.对象
            if (
                result.动作 not in ("交给", "交付", "交出", "归还")
                or len(targets) != 1
                or len(result.受众) != 1
            ):
                continue
            key, recipient = targets[0], result.受众[0]
            recipient = aliases.get(recipient, recipient)
            key = aliases.get(key, key)
            actor = aliases.get(action.执行者[0], action.执行者[0])
            if key not in catalog or catalog[key].edition == "待证":
                continue
            for n in plan.position.requirements:
                if f"要求{n}" in action.依据:
                    obligations[n].append(
                        Duty(
                            n,
                            key,
                            catalog[key].edition,
                            actor,
                            recipient,
                            due=plan.chapter,
                        )
                    )
    return Basis(
        snapshot.book_id,
        {k: tuple(sorted(v)) for k, v in names.items()},
        tuple(catalog.values()),
        tuple(sorted(starting, key=lambda r: (r.asset, r.right, r.party))),
        tuple(v[0] for v in obligations.values() if len(v) == 1),
        tuple(n for n in plan.position.requirements if len(obligations[n]) != 1) if plan else (),
        tuple(origins),
    )


def candidate(c, store, snapshot, parent, *, branch):
    from novel.planning import chapter
    from novel.verify import extract

    aggregate = extract.results(c, store, snapshot, parent)
    draft = aggregate.candidate
    plan = chapter.results(c, snapshot)
    check(plan.task == parent and plan.branch == branch == draft.branch, "wrong_branch")
    view = trial(c, store, snapshot, plan, aggregate)
    view.digest = aggregate.digest
    return view


def check_disputes(projection, asset, *, right=None, candidate_days=None):
    """Do not apply an unresolved transfer to unrelated, independently proven assets."""
    if not projection.unresolved:
        return
    view = projection.view
    failed = {point for point, _ in view.unresolved}
    ambiguous = []
    for event in projection.unresolved:
        item = event.row.item
        if getattr(item, "种类", None) == "物件":
            if right and item.附项.事项 != right:
                continue
        elif not (getattr(item, "种类", None) == "行动" and first_holding(item)):
            continue
        point = (event.chapter, *event.row.key)
        if point in view.events and point not in failed:
            # An observer may be unknown even though E02 proved the entire exchange.
            continue
        ids = {p.entity for p in event.parties if p.role == "对象"}
        check(asset and all(asset != f"实体{n}" for n in ids), "unconfirmed_holding")
        if not ids or None in ids:
            ambiguous.append(event)
    if not ambiguous:
        return

    # An unbound mention stays unbound. Prove separation using a different opening
    # object, or a physical object first created after the contested transaction.
    from novel.book.resolve.protocol import normalized

    names = {normalized(n) for n, keys in view.basis.aliases.items() if asset in keys}
    names.update(
        normalized(p.name)
        for e in projection.events
        for p in e.parties
        if p.entity and asset == f"实体{p.entity}"
    )
    opening = {a.asset for a in view.basis.opening}
    start = next((p.start for p in view.periods if p.asset == asset and p.right == "持有"), None)
    made = view.events.get(start)
    moment = (candidate_days or {}).get(start)
    if made and not moment:
        moment = next(
            (e.moment for e in projection.events if (e.chapter, *e.row.key) == start), None
        )
    for event in ambiguous:
        label = event.row.item.对象
        term = normalized(label)
        check(
            names and not any(term in name or name in term for name in names),
            "unconfirmed_holding",
        )
        known = set(view.basis.aliases.get(label, ()))
        if known and known <= opening and asset in opening:
            continue
        check(
            made
            and first_holding(made.item)
            and made.item.前态 == "新制"
            and start[0] > event.chapter
            and (
                moment > event.moment
                if moment and event.moment
                else all(r.item.时点 in ("本场当时", "当时", "此时") for r in (made, event.row))
            ),
            "unconfirmed_holding",
        )


def trial(c, store, snapshot, plan, aggregate, *, groups=()):
    """Apply one provisional suffix to a fresh, identity-bound occurrence replay."""
    doc = aggregate.candidate
    check(doc.chapter == plan.chapter == snapshot.last_chapter + 1, "wrong_sequence")
    if "segments" in doc.manifest and not groups:
        from novel.verify import coverage

        groups = coverage.groups(c, store, snapshot, doc)
    days = {n: g.moment or None for g in groups for n in range(g.first, g.last + 1)}
    day = (min(g.moment for g in groups) if groups else doc.manifest["calls"][0]["moment"]) or None
    basis = initial(c, snapshot, plan, day=day)
    page = Chapter(doc.chapter, doc.version, aggregate.changes, day)
    from novel.memory.authority import review

    if not snapshot.last_chapter:
        view = project(basis, provisional=page, branch=doc.branch, days=days)
        review(c, store, snapshot, plan, aggregate, view, groups=groups)
        return view

    from novel.memory.continuity import read

    history = read(c, store, snapshot, receipt=plan.start_receipt, day=day)
    # This fresh view is private to this one trial. Never reopen old events under
    # the candidates' naming scope or credit their deliveries against a new duty.
    view = history.view
    names = defaultdict(set)
    for e in history.projection.events:
        for party in e.parties:
            if party.entity:
                names[party.name].add(f"实体{party.entity}")
    for name, ids in basis.aliases.items():
        names[name].update(ids)
    view.basis = replace(
        basis,
        aliases={name: tuple(sorted(ids)) for name, ids in names.items()},
        origins=(*view.basis.origins, *basis.origins),
    )
    view.obligations = {d.key: d for d in basis.obligations}
    _apply(view, page, doc.chapter, doc.branch, days=days)
    if history.projection.unresolved:
        dates = {
            (doc.chapter, *row.key): days.get(row.source.spans[-1].paragraph, day)
            for row in aggregate.changes
            if first_holding(row.item)
        }
        for key in {
            view.basis.identify(row.item.对象)
            for row in aggregate.changes
            if row.item.种类 == "物件" or first_holding(row.item)
        }:
            check_disputes(history.projection, key, candidate_days=dates)
    review(c, store, snapshot, plan, aggregate, view, groups=groups)
    return view
