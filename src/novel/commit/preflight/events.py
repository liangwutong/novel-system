"""Bind present-tense evidence to the adopted chapter → volume → book result references."""

from novel.core.material.model import check
from novel.memory import transfer
from novel.planning.actions.evidence import HANDOFF as _HANDOFF
from novel.planning.actions.evidence import supports
from novel.planning.actions.terms import boundary, public, visual
from novel.verify.review.judgment import result_sources


def carried(plan):
    """The current P03 slot assigns responsibility. It does not supply a completion date."""
    volume = plan.position.volume
    book = volume.book.graph
    slots = [x for x in volume.proposal.近期行动 if x.章号 == plan.chapter]
    check(len(slots) == 1, "wrong_action_slot")
    unit = slots[0]
    inherited = {a.行动.简称: i for i, a in volume.graph.actions.items()}
    assignments = {m.责任号: m.行动 for m in unit.承接}
    names = {a.行动.简称: i for i, a in plan.graph.actions.items()}
    assigned = set()
    for d in volume.duties:
        if d.kind != "承接":
            continue
        if d.id not in assignments:
            check(d.high != plan.chapter, "missing_action_link")
            continue
        check(d.low <= plan.chapter <= d.high, "wrong_action_slot")
        i = names.get(assignments[d.id])
        parent = inherited.get(assignments[d.id])
        check(i and parent and d.action in book.actions, "wrong_action_link")
        current = plan.graph.actions[i]
        count = len(book.actions[d.action].预期结果)
        check(
            f"A{i}" in plan.proposal.必要结果及依据[i - 1].依据
            and len(current.预期结果) == count
            and all(
                f"上案:{volume.graph.version}:{parent}:{j}" in current.依据
                and f"上案:{book.version}:{d.action}:{j}" in volume.graph.actions[parent].依据
                for j in range(1, count + 1)
            ),
            "wrong_action_link",
        )
        assigned.update(d.requirements)
        yield i, d
    check(assigned == set(plan.position.requirements), "missing_action_link")


def _sources(chain):
    """Use corrected array positions, not the original extraction ordinal."""
    doc = chain.aggregate.candidate
    changes = chain.aggregate.changes
    for issue in chain.context.issues:
        if not issue.target:
            continue
        verdict = chain.verdict.逐项裁定[issue.id - 1]
        check(verdict.项号 == issue.id and verdict.判定 == "通过", "unproved_action")
        references, support = result_sources(doc, changes, verdict)
        # A cited ordinal is not an implicit license for a different observation.
        check(not references or references <= support, "unproved_action")
        yield issue.target, (support, bool(references))


def _ordinary(wanted, rows, *, explicit):
    """A V02 result can point to a single occurrence by quote, or disambiguate by change ID."""
    if not explicit and len(rows) != 1:
        return False
    for row in rows:
        event = row.item
        if event.后态 in ("待证", "未说明", "尚未完成", "未完成"):
            continue
        if wanted in _HANDOFF:
            if event.种类 == "物件" and event.后态 == "已接收":
                return True
            continue
        if event.种类 == "行动" and event.附项.动作 == wanted and event.后态 != "在途":
            return True
    return False


def _acquired(view, chapter, row):
    """The acquisition must open custody here, even if handed on in the same chapter."""
    point = (chapter, *row.key)
    identify = view.basis.identify
    asset, holder = identify(row.item.对象), identify(row.item.主体)
    return any(
        period.start == point
        and period.right == "持有"
        and period.asset == asset
        and period.party == holder
        for period in view.periods
    )


def _received(view, chapter, row):
    """Prove a receipt by the E02 custody transition even without a numbered user duty."""
    point = (chapter, *row.key)
    item = row.item
    detail = item.附项
    if detail.事项 != "持有" or view.events.get(point) != row:
        return False
    identify = view.basis.identify
    source, destination = identify(detail.交出方), identify(detail.接收方)
    asset = view.assets.get(identify(item.对象))
    if (
        not source
        or not destination
        or source == destination
        or not asset
        or asset.edition not in ("原件", "副本", "单件")
    ):
        return False
    # This exact point must debit the giver AND credit the recipient. An earlier
    # holding, a dispatch, or a later return cannot establish this particular act.
    debit = 0
    received = []
    for period in view.periods:
        if period.asset != asset.key or period.right != "持有":
            continue
        if period.party == source:
            if period.end == point:
                debit += period.quantity
            if period.start == point:  # remaining share after a partial handoff
                debit -= period.quantity
        if period.start == point and period.party == destination:
            received.append(period)
    return (
        len(received) == 1
        and 0 < received[0].quantity == debit <= asset.units
        and received[0].expires == detail.期限
        and received[0].location == detail.存放处
    )


def _closing(plan, chain, terminal):
    if not plan.permit:
        check(terminal is None and not chain.context.terminal, "unexpected_terminal")
        return {}
    check(
        terminal
        and terminal.receipt
        and terminal.passed
        and terminal.candidate == chain.aggregate.candidate
        and terminal.ordinary == chain.basis
        and terminal.permit == plan.permit,
        "wrong_terminal",
    )
    result = {}
    for row in (*terminal.decision.逐项, *terminal.decision.自拟结果):
        for act in row.谁做了什么:
            result.setdefault(act.责任号, set()).update(act.变化序号)
    return result


def observed(
    c,
    snapshot,
    plan,
    chain,
    terminal,
    *,
    evidence=None,
    local_evidence=None,
    pointed=None,
    active=None,
    dispatches=None,
):
    """Consume a sealed Chain and the optional verified F04 verdict in the caller's transaction."""
    agg = chain.aggregate
    doc = agg.candidate
    check(
        chain.snapshot == snapshot
        and chain.status == "passed"
        and chain.receipt
        and plan.task == doc.parent
        and plan.chapter == doc.chapter == snapshot.last_chapter + 1
        and plan.receipt == doc.manifest["plan"]
        and plan.branch == doc.branch,
        "wrong_event_source",
    )
    closing = _closing(plan, chain, terminal)
    sources = dict(_sources(chain))
    view = transfer.trial(c, chain.store, snapshot, plan, agg)
    check(
        not any(reason == transfer.UNPROVED_PERMISSION for _, reason in view.unresolved),
        "unproved_permission",
    )
    uncertain = {p[1:] for p, _ in view.unresolved if p[0] == doc.chapter}
    changes = {n: r for n, r in enumerate(agg.changes, 1) if r.key not in uncertain}
    from .identity import bindings

    if active is not None:
        active.update(view.basis.aliases)
    valid = bindings(c, snapshot, plan, agg, active=view.basis.aliases, verdict=chain.verdict)

    def supported(i, result, n):
        row = changes[n]
        action = plan.graph.actions[i]
        if not supports(row, result, boundary(action)) or not valid(action, result, row):
            return False
        if result.动作 in _HANDOFF:
            if not _received(view, doc.chapter, row):
                return False
            sent = view.dispatches.get((doc.chapter, *row.key))
            if sent and sent.source.source == row.source.source:
                # Bind only the actual E02 pair in this draft. An earlier chapter's
                # dispatch is immutable, and a matching name cannot prove a role.
                if not valid(action, result, sent):
                    return False
                if dispatches is not None:
                    dispatches[n] = agg.changes.index(sent) + 1
            return True
        if result.动作 == "取得" and any(
            plan.graph.entities[key] == "物件" for key in result.对象 or action.对象
        ):
            return _acquired(view, doc.chapter, row)
        return True

    requirements = {x.要求号: x.结果项 for x in plan.position.volume.book.proposal.要求落实表}
    actual = []
    assigned = tuple(carried(plan))
    for i, duty in assigned:
        for j, outcome in enumerate(plan.graph.actions[i].预期结果, 1):
            key = f"行动{i}结果{j}"
            matched, explicit = sources.get(key, (set(), False))
            ids = matched & changes.keys()
            required = [n for n in duty.requirements if requirements[n] == j]
            if required and outcome.动作 in _HANDOFF:
                # Numbered duties have their own E02 identities, balance and receipt below.
                # As before, the final mention link must be unambiguous inside the E09 lock.
                ids = {
                    n for n in ids if supports(changes[n], outcome, boundary(plan.graph.actions[i]))
                }
            else:
                if outcome.动作 not in _HANDOFF:
                    check(explicit or len(matched) == 1, "unproved_action")
                ids = {n for n in ids if supported(i, outcome, n)}
            if terminal:
                refs = closing.get(key)
                check(refs and refs <= ids, "unproved_action")
                ids = refs
            credited = set()
            for n in required:
                support, _ = sources.get(f"委托{n}", (set(), False))
                ids &= support
                if n in view.obligations or outcome.动作 in _HANDOFF:
                    # A promise, a dispatch, and an unclassified object cannot settle a duty.
                    credits = [credit for credit in view.credits if credit.duty == n]
                    check(
                        credits
                        and view.balance(n) == 0
                        and all(
                            any(changes[k] == credit.events[-1] for k in ids) for credit in credits
                        ),
                        "unproved_action",
                    )
                    credited.update(
                        k for k in ids if any(changes[k] == v.events[-1] for v in credits)
                    )
            check(ids, "unproved_action")
            if explicit and pointed is not None and len(ids) == 1 and len(matched) == 1:
                pointed.append((i, j, next(iter(ids))))
            if evidence is not None:
                evidence[duty.action, j] = tuple(sorted(credited or ids))
        actual.append((duty.action, doc.chapter))
    if local_evidence is not None:
        # A local success may supply a later premise but never completes a book duty.
        inherited = {i for i, _ in assigned}
        for i, action in plan.graph.actions.items():
            if i in inherited:
                continue
            for j, outcome in enumerate(action.预期结果, 1):
                matched, explicit = sources.get(f"行动{i}结果{j}", (set(), False))
                protected = public(boundary(action)) or visual(boundary(action))
                if not explicit and len(matched) != 1:
                    check(not protected, "unproved_action")
                    continue
                # Cited context (making an item, offering it) is not a second result.
                proven = [n for n in matched & changes.keys() if supported(i, outcome, n)]
                if len(proven) != 1:
                    check(not (protected or explicit), "unproved_action")
                    continue
                (n,) = proven
                local_evidence[i, j] = (n,)
                if explicit and pointed is not None:
                    pointed.append((i, j, n))
    if local_evidence is not None and evidence is not None:
        _precedence(plan, chain, evidence, local_evidence, changes, view)
    return tuple(sorted(actual))


def _precedence(plan, chain, evidence, local, changes, view):
    """D13 permits a prior action to be written first. Its position is not its receipt."""
    selected = dict(chain.context.routes)
    if not selected:
        return
    from novel.commit.publish.duties import references
    from novel.planning.actions import ResultRef

    parents = {i: d.action for i, d in carried(plan)}
    links = references(plan, evidence, local, parents)
    g = plan.graph

    # Follow E02's chronology. An explicit flashback need not be told first.
    days = {
        n: scene["时点"]
        for scene in chain.context.scenes
        for n in range(scene["起段"], scene["止段"] + 1)
    }
    dated = days and all(days.values())

    def position(row):
        s = row.source.spans[-1]
        return (days[s.paragraph] if dated else 0, s.paragraph, s.end)

    def positions(ref):
        ids = links.get(ref)
        check(ids and all(n in changes for n in ids), "unproved_precursor")
        return [position(changes[n]) for n in ids]

    def first_use(i):
        return min(
            point
            for j in range(1, len(g.actions[i].预期结果) + 1)
            for point in positions(ResultRef(g.snapshot.book_id, g.version, i, j))
        )

    records = {r.id: r for r in g.memory.records}
    for i, k in selected.items():
        for dep in g.routes[i][k - 1]:
            src = dep.source
            if isinstance(src, ResultRef):
                check(max(positions(src)) < first_use(i), "unproved_precursor")
                continue
            r = records[src]
            if r.action not in ("持有", "所有") or r.negative != "否":
                continue
            # A receipt may close its own opening interest. A later use cannot
            # cite that old interest even after a new transfer back to its owner.
            key = f"实体{r.target}", r.action, f"实体{r.subject}"
            original = next(
                (
                    p
                    for p in view.periods
                    if (p.asset, p.right, p.party) == key and p.start == (0, 0, 0)
                ),
                None,
            )
            check(original, "unconfirmed_holding")
            if end := original.end:
                check(
                    end[0] == plan.chapter and position(view.events[end]) >= first_use(i),
                    "unconfirmed_holding",
                )
            for token, rows in view.in_transit.items():
                if token[:3] == key:
                    check(all(position(row) >= first_use(i) for row in rows), "unconfirmed_holding")
