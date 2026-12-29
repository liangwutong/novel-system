"""A closed symbol table for one branch. Base coordinates never move during expansion."""

import re
from copy import deepcopy

from novel.core.material.model import check
from novel.planning.actions.terms import bound_result
from novel.planning.chapter.protocol import Proposal

from .protocol import Origin


def patch(base, delta, *, historical=False):
    values = deepcopy(base)
    tables = {
        "必要行动": values.必要结果及依据,
        "可选行动": values.可选行动,
        "场次": values.场次与候选材料编号,
    }
    seen = set()
    for change in delta.完整替换项:
        key = change.原表, change.原序
        check(key not in seen and key[1] <= len(tables[key[0]]), "bad_original_position")
        seen.add(key)
    for change in delta.完整替换项:
        table = tables[change.原表]
        index = change.原序 - 1
        before = table[index]
        after = getattr(change, change.原表)
        if change.原表 == "必要行动":
            # Same-position lineage pairs results by ordinal. reconnect checks each pair.
            check(
                before.行动.简称 == after.行动.简称
                and len(before.预期结果) == len(after.预期结果)
                and (not historical or before.预期结果 == after.预期结果),
                "needs_rebuild",
            )
        elif change.原表 == "可选行动":
            check(before.选择 == after.选择, "needs_rebuild")
        else:

            def anchors(scene):
                return (
                    scene.视角,
                    scene.停点,
                    [x for x in scene.候选材料号 if x.startswith("A")],
                    len(scene.执笔待决项),
                )

            check(anchors(before) == anchors(after), "needs_rebuild")
        table[index] = deepcopy(after)
    return values


def rebuilt(base, delta):
    return Proposal(
        起点原句=deepcopy(base.起点原句),
        当章作用=base.当章作用,
        必要结果及依据=[x.业务项 for x in delta.必要行动],
        可选行动=[x.业务项 for x in delta.可选行动],
        后续保留事项=deepcopy(base.后续保留事项),
        场次与候选材料编号=[x.业务项 for x in delta.场次],
    )


class Table:
    def __init__(self, p, full=None):
        self.keys = {}
        self.kind = {}
        self.owners = {}
        self.actions = {}
        self.outcomes = {}
        self.scenes = {}
        self.options = {}
        self.results = {}
        self.queries = {}
        self.names = {}
        self.full = full is not None

        def add(key, loc, kind, letter):
            check(
                key not in self.keys and (not full or re.fullmatch(letter + r"[1-9][0-9]*", key)),
                "invalid_local_key",
            )
            self.keys[key] = loc
            self.kind[key] = kind

        for i, a in enumerate(p.actions(), 1):
            loc = f"A{i}"
            k = full.必要行动[i - 1].局部键 if full else loc
            add(k, loc, "必要行动", "a")
            self.actions[k] = a
            check(a.行动.简称 not in self.names and ":" not in a.行动.简称, "duplicate_action")
            self.names[a.行动.简称] = k
            results = (
                full.必要行动[i - 1].结果键
                if full
                else [f"{loc}:{j}" for j in range(1, len(a.预期结果) + 1)]
            )
            check(results and len(results) == len(a.预期结果), "result_count")
            self.results[k] = results
            for j, key in enumerate(results, 1):
                add(key, f"{loc}:{j}", "结果", "r")
                self.owners[key] = k
                self.outcomes[key] = bound_result(a, a.预期结果[j - 1])
        for i, a in enumerate(p.可选行动, 1):
            loc = f"O{i}"
            k = full.可选行动[i - 1].局部键 if full else loc
            check(not full or not full.可选行动[i - 1].结果键, "option_result")
            add(k, loc, "可选行动", "a")
            self.options[k] = a
        for i, s in enumerate(p.场次与候选材料编号, 1):
            loc = f"S{i}"
            k = full.场次[i - 1].局部键 if full else loc
            add(k, loc, "场次", "s")
            self.scenes[k] = s
            for j, q in enumerate(s.执笔待决项, 1):
                key = f"{k}:{j}"
                self.keys[key] = f"{loc}:{j}"
                self.kind[key] = "问题"
                self.owners[key] = k
                self.queries[key] = q

    def target(self, ref):
        if self.full or not ref.startswith("结果:"):
            return ref
        parts = ref.split(":")
        check(len(parts) == 3 and parts[1] in self.names, "unknown_result")
        return self.names[parts[1]] + ":" + parts[2]

    def proposal(self, p):
        # Restore D12 aliases only after every reference has been checked locally.
        if not self.full:
            return p
        values = deepcopy(p)
        for a in values.actions():
            for group in a.前提:
                for j, link in enumerate(group):
                    k = link.引用
                    if k in self.outcomes:
                        name = self.actions[self.owners[k]].行动.简称
                        group[j] = link.model_copy(
                            update={"引用": f"结果:{name}:" + self.keys[k].split(":")[1]}
                        )
        for s in values.场次与候选材料编号:
            s.候选材料号[:] = [self.keys.get(k, k) for k in s.候选材料号]
            for items, field in ((s.新消息, "来源"), (s.执笔待决项, "关联号")):
                for j, item in enumerate(items):
                    k = getattr(item, field)
                    items[j] = item.model_copy(update={field: self.keys.get(k, k)})
        return values


def _edges(group):
    a, b = group.原定位, group.新定位
    if not a or not b:
        check(len(a) + len(b) == 1 and not group.逐边对应, "unbound_edit")
        return []
    if min(len(a), len(b)) == 1:
        check(not group.逐边对应, "unexpected_mapping")
        return [(x, y) for x in a for y in b]
    # A many-to-many group must describe one connected component, not just totals.
    edges = [(e.原定位, e.新定位) for e in group.逐边对应]
    check(len(set(edges)) == len(edges) and all(x in a and y in b for x, y in edges), "bad_mapping")
    reached = {a[0]}
    while True:
        more = {node for x, y in edges if x in reached or y in reached for node in (x, y)}
        if more <= reached:
            break
        reached.update(more)
    check(reached == set(a + b), "disconnected_mapping")
    return edges


def lineage(old, new, groups, editable):
    forward = {k: set() for k in old.keys}
    reverse = {k: set() for k in new.keys}
    if groups is None:
        groups = [Origin(原定位=[k], 新定位=[k], 逐边对应=[]) for k in old.keys]
    for lookup, items in (
        (old, [k for g in groups for k in g.原定位]),
        (new, [k for g in groups for k in g.新定位]),
    ):
        check(
            len(items) == len(lookup.keys) and set(items) == lookup.keys.keys(),
            "incomplete_mapping",
        )
    for g in groups:
        kinds = {old.kind[k] for k in g.原定位} | {new.kind[k] for k in g.新定位}
        check(len(kinds) == 1, "mixed_mapping")
        kind = kinds.pop()
        if not g.原定位 and kind in ("必要行动", "可选行动", "场次"):
            check("+" + kind in editable, "unapproved_addition")
        for a, b in _edges(g):
            forward[a].add(b)
            reverse[b].add(a)

    for key, owner in old.owners.items():
        check(all(new.owners[y] in forward[owner] for y in forward[key]), "wrong_owner")
    return groups, forward, reverse


def check_fixed(old, new, forward, editable, proposal):
    other = Table(proposal) if new.full else new
    for table, normalized in (
        (old.actions, other.actions),
        (old.options, other.options),
        (old.scenes, other.scenes),
    ):
        for k, item in table.items():
            if k not in editable:
                check(
                    len(forward[k]) == 1
                    and all(new.keys[y] == k for y in forward[k])
                    and normalized.get(k) == item,
                    "fixed_position",
                )
