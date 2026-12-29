"""Project the whole-book graph onto one approved window without equating preparation with fulfilment."""

from dataclasses import dataclass

from novel.core.material.model import check
from novel.planning import actions, bounds
from novel.planning.actions.evidence import same_result
from novel.planning.actions.routes import choose, refines
from novel.planning.actions.terms import (
    bound_result,
    check_scope,
    compatible_method,
    occasion_allowed,
)
from novel.planning.book.protocol import _require
from novel.planning.joint import bridge

from .protocol import bindings


@dataclass(frozen=True)
class Projection:
    proposal: object
    要求落实表: tuple
    未决项: tuple = ()

    def actions(self):
        return self.proposal.actions()


def review_plan(inputs, p):
    destinations = {}
    matches = bindings(p, inputs.required, inputs.window)
    for d in inputs.required.values():
        _, label = matches[d.id]
        for n in d.requirements:
            if n not in destinations or d.kind == "承接":
                destinations[n] = label or f"责任{d.id}"
    checks = tuple(
        x.model_copy(update={"行动": destinations.get(x.要求号, "无")}) for x in inputs.rows
    )
    return Projection(p, checks)


def build(c, inputs, p, version):
    start = p.真实起点
    if t := inputs.transition:
        check(start.来源 == "交接" and start.收据 == t.receipt, "wrong_start")
    else:
        check(start.来源 == "开篇" and start.收据 == inputs.opening.plan.receipt, "wrong_start")
    ids = start.依据记录
    check(
        len(ids) == len(start.依据原句) == len(set(ids)) and set(ids) <= inputs.start.keys(),
        "bad_start_record",
    )
    check(ids or not inputs.start, "missing_start")
    for n, q in zip(ids, start.依据原句, strict=True):
        check(q in inputs.start[n], "false_start")
    seq = p.actions()
    g = actions.build(
        c,
        inputs.snapshot,
        version,
        seq,
        parents=(inputs.book.graph.version,),
        near=range(1, len(seq) + 1),
    )
    if t:
        t.check_first(inputs, p, g)
    choices = p.本卷问题与各方选择.各方
    check(
        choices and all(a.主体 in g.entities or a.主体 == "待证" for a in choices), "unknown_party"
    )
    return g


def _honor(parent, i, local, rows, memory):
    prior = parent.actions[i]
    original = prior.可改范围
    check_scope(original, local.可改范围)
    check(compatible_method(local.可改范围.保留边界, local.行动.描述), "conflicting_method")
    if not original.执行者:
        check(prior.执行者 == local.执行者, "wrong_actor")
    if not original.对象:
        check(prior.对象 == local.对象, "wrong_target")
    if not original.办法:
        check(prior.行动.描述 == local.行动.描述, "wrong_method")
    check(len(prior.预期结果) == len(local.预期结果), "partial_action")
    for j, (before, after) in enumerate(zip(prior.预期结果, local.预期结果, strict=True), 1):
        check(f"上案:{parent.version}:{i}:{j}" in local.依据, "missing_parent_item")
        check(same_result(before.完成标准, after.完成标准), "lowered_result")
        check(occasion_allowed(before.场合, after.场合), "changed_occasion")
        check(
            before.动作 == after.动作
            and before.受众 == after.受众
            and (
                original.对象 or bound_result(prior, before).对象 == bound_result(local, after).对象
            ),
            "wrong_result",
        )
    for row in rows:
        if row.行动 == prior.行动.简称:
            _require(memory[row.要求号], row, local)


def _sequence(g, where, *, scene_records=None):
    """A fixed chapter and action order must itself witness the local prerequisites."""

    def known(link, i):
        if link.condition != "无":
            return False
        src = link.source
        if isinstance(src, int):
            return src not in g.requirements and any(
                r.id == src and r.state == "已核" for r in g.memory.records
            )
        return src.version == g.version and where[src.action] < where[i]

    coupled = []
    for i, routes in g.routes.items():
        if i in g.deadlines:
            check(where[i][0] <= g.deadlines[i], "late_action")
        if i in g.before:
            check(where[i] < where[g.before[i]], "late_action")
        if len(routes) > 1:
            # On fixed local coordinates one complete, proved branch suffices.
            # Never combine partial evidence across alternatives.
            feasible = [route for route in routes if all(known(link, i) for link in route)]
            if feasible and scene_records is not None:
                # D13 only receives the records offered in this action's scene.
                present = scene_records[i]
                check(
                    choose(
                        feasible,
                        lambda d, ids=present: not isinstance(d.source, int) or d.source in ids,
                    ),
                    "missing_scene_proof",
                )
            if not feasible:
                coupled.append(f"卷内替代路线{i}")
            continue
        for route in routes:
            for link in route:
                src = link.source
                if link.condition != "无":
                    coupled.append(f"卷内使用条件{i}")
                elif type(src) is int:
                    if src in g.requirements:
                        coupled.append(f"卷内前置要求{src}")
                elif src.version != g.version:
                    coupled.append(f"上案结果待证{i}")
                else:
                    check(where[src.action] < where[i], "reversed_actions")
    return coupled


def inherit(parent, g, carried, where, actual, first):
    # Translate parent outcomes by duty and result number, never by a possibly
    # renamed action. A missing member makes its whole alternative unavailable.
    for i, j in carried.items():
        alternatives = []
        for group in parent.routes[i]:
            route = []
            for dep in group:
                link = dep.source
                if isinstance(link, int):
                    route.append(dep)
                elif link.version != parent.version:
                    break
                elif link.action in carried:
                    source = carried[link.action]
                    if where[source] >= where[j]:
                        break
                    route.append(
                        actions.Dependency(
                            actions.ResultRef(link.book_id, g.version, source, link.item),
                            dep.condition,
                        )
                    )
                elif dep.condition != "无" or not 0 < actual.get(link.action, 0) < first:
                    break
            else:
                alternatives.append(route)
        check(not parent.routes[i] or alternatives, "missing_precursor")
        check(refines(alternatives, g.routes[j]), "lost_precondition")
        if parent.before.get(i) in carried:
            check(where[j] < where[carried[parent.before[i]]], "reversed_actions")


def trial(inputs, p, g, *, prepare=False):
    parent = inputs.book.graph
    assigned = bindings(p, inputs.required, inputs.window)
    names = {a.行动.简称: i for i, a in g.actions.items()}
    where = {
        names[a.行动.简称]: (ch.章号, j) for ch in p.近期行动 for j, a in enumerate(ch.有序行动)
    }
    coupled = _sequence(g, where)
    spans = [
        bounds.Span(i, 0, v.low, v.high, "上案可行区间")
        for i, v in inputs.base.schedule.windows.items()
    ]
    carried = {}
    for n, d in inputs.required.items():
        chapter, label = assigned[n]
        if d.kind == "准备":
            if label:
                a = g.actions[names[label]]
                check(
                    all(f"要求{r}" not in a.依据 for r in d.requirements)
                    and not any(x.startswith(f"上案:{parent.version}:{d.action}:") for x in a.依据),
                    "prep_as_delivery",
                )
            continue
        if label:
            index = names[label]
            _honor(parent, d.action, g.actions[index], inputs.rows, inputs.opening.records)
            carried[d.action] = index
        spans.append(
            bounds.Span(
                d.action, 0, chapter if label else inputs.window[-1] + 1, chapter, "本卷安排"
            )
        )
    inherit(parent, g, carried, where, dict(inputs.base.problem.actual), inputs.window[0])
    for j, a in g.actions.items():
        for proof in a.依据:
            if proof.startswith("上案:"):
                check(carried.get(int(proof.split(":")[2])) == j, "unassigned_parent_item")
    compute = bounds.prepare if prepare else bridge.solve
    return compute(
        parent,
        inputs.book.layout,
        snapshot=inputs.snapshot,
        scope=f"第{inputs.index}卷",
        spans=spans,
        placements=inputs.base.problem.placements,
        locked=inputs.base.problem.locked,
        actual=inputs.base.problem.actual,
        absent=inputs.base.problem.absent,
        last_receipt=inputs.base.problem.last_receipt,
        coupled=coupled,
    )
