"""N11. Project accepted edits onto a P01 or P03 without rewriting its identity."""

from hashlib import sha256

from novel.core.material.model import check
from novel.planning.actions import Graph, ResultRef
from novel.planning.book.protocol import Proposal as Book
from novel.planning.volume.protocol import Proposal as Volume


def _rebuild(g, edits):
    # A deleted P03 slot has no outcome, deadline or parties. Keep its ordinal in the
    # digest payload so the next surviving action cannot inherit its old references.
    actions = list(g.data.actions)
    removed = set(range(1, len(actions) + 1)) - g.actions.keys()
    for i, new in edits.items():
        if new is None:
            removed.add(i)
            new = g.actions[i].model_copy(
                update=dict(
                    前提=[], 执行者=[], 对象=[], 预期结果=[], 最迟核对处="未定", 依据=["拟议"]
                )
            )
        actions[i - 1] = new
    data = g.data.model_copy(
        update=dict(actions=actions, near=[n for n in g.data.near if n not in removed])
    )
    # A local edit never grants access to a previously unbound upper plan.
    parents = {
        r
        for r in g.by_record.keys() | g.reverse.keys()
        if isinstance(r, ResultRef) and r.version != g.version
    }
    new = Graph(g.snapshot, g.version, g.memory, data, parents)
    check(not removed.intersection(new.before.values()), "cancelled_deadline")
    for i in removed:
        del new.actions[i], new.routes[i]
    new.pending = tuple(i for i in new.pending if i not in removed)
    new.order = tuple(i for i in new.order if i not in removed)
    new.digest = sha256(data.model_dump_json().encode()).hexdigest()
    return new


def apply(proposal, g, changes):
    """N10 authorizes edits. Recompute the graph and update only matched proposal slots."""
    edits = {i: value for (v, i), value in changes.items() if v == g.version}
    if not edits:
        return proposal, g
    local = isinstance(proposal, Volume)
    check(local or isinstance(proposal, Book), "wrong_switch_scope")
    if local:
        groups, slot = "近期行动", "有序行动"
    else:
        groups, slot = "分卷草案", "关键行动"
    # A volume may already have moved past an intact prefix of its graph.
    ids = {a.行动.简称: i for i, a in g.actions.items()}
    used = set()
    parts = []
    for part in getattr(proposal, groups):
        batch = []
        for old in getattr(part, slot):
            name = old.行动.简称
            i = ids.get(name)
            check(i and g.actions[i] == old and i not in used, "changed_switch_item")
            used.add(i)
            new = edits.get(i, old)
            if new is None:
                check(
                    local
                    and old.可改范围.可变处 == "可撤销"
                    and not any(link.行动 == name for link in part.承接)
                    and not any(r.startswith(("要求", "上案:")) for r in old.依据),
                    "required_switch_item",
                )
                continue
            check(new.行动.简称 == name, "changed_action_label")
            batch.append(new)
        check(not local or batch, "empty_chapter")
        parts.append(part.model_copy(update={slot: batch}))
    check(edits.keys() <= used and (local or used == g.actions.keys()), "outside_switch_scope")
    return proposal.model_copy(update={groups: parts}), _rebuild(g, edits)


def propagate(index, changes):
    """Return affected consumers, not a verdict. N09 rechecks each route as a whole."""
    revisit = set()
    for key, new in changes.items():
        v, i = key
        g = index.graphs[v]
        old = g.actions[i]
        timing = new is None or old.最迟核对处 != new.最迟核对处
        if timing:
            revisit.update(index.before.get(key, ()))
            if i in g.before:
                revisit.add((v, g.before[i]))
            if new and new.最迟核对处.startswith("先于:"):
                revisit.add((v, g._action(new.最迟核对处[3:])))
        for j, result in enumerate(old.预期结果, 1):
            source = ResultRef(g.snapshot.book_id, v, i, j)
            changed = (
                timing
                or old.执行者 != new.执行者
                or old.对象 != new.对象
                or j > len(new.预期结果)
                or result != new.预期结果[j - 1]
            )
            for point in index.users.get(source, ()):
                condition = index.dependencies[point].condition
                if changed or (old != new and condition not in ("无", "不限", "无额外条件")):
                    revisit.add(point[:2])
    return tuple(
        sorted(revisit - changes.keys(), key=lambda k: (index.due.get(k, float("inf")), k))
    )
