"""Structural checks precede J06's per-branch feasibility and disclosure review."""

import re
from collections import defaultdict

from novel.core.material.model import check
from novel.planning.actions.terms import check_scope, compatible_method, same_outcome

from .protocol import Reference


def stop_scene(scenes, stop):
    """A chapter ending remains the default. A shorter boundary must be unique."""
    if scenes and scenes[-1].停点 == stop:
        return len(scenes)
    hits = [n for n, s in enumerate(scenes, 1) if s.停点 == stop]
    check(len(hits) == 1, "trial_stop")
    return hits[0]


def inspect(t, c, old, reverse=None):
    materials = dict(c.material)
    scenes = list(t.scenes.values())
    last = stop_scene(scenes, c.stop)
    check(t.actions, "trial_stop")
    if c.base and c.request.payload.get("prefix") == c.stop:
        original = list(old.scenes.values())
        end = stop_scene(original, c.stop)
        tail = [(s.停点, s.视角) for s in original[end:]]
        check(tail and tail == [(s.停点, s.视角) for s in scenes[last:]], "trial_stop")
    else:
        check(last == len(scenes), "trial_stop")
    refs = {}
    dependencies = defaultdict(list)
    order = {k: i for i, k in enumerate(t.actions)}
    placements = {}

    def add(k, field, targets):
        if targets:
            refs[k, field] = list(targets)

    for key, a in t.actions.items():
        check(
            a.执行者 and set(a.执行者) <= set(c.actors) and len(set(a.执行者)) == len(a.执行者),
            "trial_actors",
        )
        check(
            a.依据
            and len(set(a.依据)) == len(a.依据)
            and "Z1" not in a.依据
            and all(v in materials or v in old.actions or v == "拟议" for v in a.依据),
            "trial_basis",
        )
        add(key, "结果", t.results[key])
        add(key, "依据", a.依据)
        for n, group in enumerate(a.前提, 1):
            targets = [t.target(link.引用) for link in group]
            check(targets and len(targets) == len(set(targets)), "empty_or_repeated_alternative")
            for ref in targets:
                if ref in materials and ref.startswith("M"):
                    continue
                check(
                    ref in t.outcomes and order[t.owners[ref]] < order[key],
                    f"invalid_dependency:{key}:{ref}",
                )
                dependencies[key].append(t.owners[ref])
            add(key, f"前提{n}", targets)
        deadline = a.最迟核对处
        if deadline.startswith("先于:"):
            target = t.names.get(deadline[3:])
            check(target in order and order[key] < order[target], "invalid_deadline")
            dependencies[target].append(key)
            add(key, "先于", [target])
        else:
            match = re.fullmatch(r"第([1-9][0-9]*)章", deadline)
            check(match and int(match[1]) >= c.chapter, "invalid_deadline")

    for i, (key, s) in enumerate(t.scenes.items(), 1):
        labels = s.候选材料号
        listed = set(labels)
        check(
            (i > last or s.视角 == c.viewpoint)
            and labels
            and len(listed) == len(labels)
            and listed <= materials.keys() | t.actions.keys() | t.options.keys(),
            "invalid_scene",
        )
        if reverse is not None:
            sources = reverse[key] or old.scenes.keys()
            check(
                all(listed & materials.keys() <= set(old.scenes[x].候选材料号) for x in sources),
                "unapproved_material",
            )
        add(key, "材料", labels)
        executed = []
        for name in labels:
            if name in t.actions:
                check(name not in placements, "duplicate_execution")
                placements[name] = i
                executed.extend(t.results[name])
        add(key, "执行结果", executed)
        for n, msg in enumerate(s.新消息, 1):
            alias = msg.来源
            check(alias in listed and msg.听者, "unplaced_message")
            listeners = set(msg.听者) - {"读者"}
            if alias in t.actions:
                check(
                    any(
                        msg.可说范围 == r.完成标准 and listeners <= set(r.受众)
                        for r in t.actions[alias].预期结果
                    ),
                    "message_scope",
                )
            else:
                check(
                    alias in materials
                    and alias.startswith("M")
                    and materials[alias] == msg.可说范围
                    and listeners <= set(c.actors),
                    "message_scope",
                )
            if reverse is not None:
                # A cited fact is not permission to disclose it, even to an otherwise valid actor.
                sources = reverse[key] or old.scenes.keys()
                previous = reverse.get(alias, {alias})
                for anchor in sources:
                    allowed = old.scenes[anchor].新消息
                    check(
                        any(
                            u.来源 in previous
                            and u.可说范围 == msg.可说范围
                            and set(msg.听者) <= set(u.听者)
                            for u in allowed
                        ),
                        "message_scope",
                    )
            add(key, f"消息{n}", [alias])
        for n, q in enumerate(s.执笔待决项, 1):
            alias = q.关联号
            check(alias in listed and alias != "Z1", "question_scope")
            if q.类别 == "写法选择":
                check(
                    alias in t.options or (alias in t.actions and t.actions[alias].可改范围.办法),
                    "fixed_choice",
                )
            if q.类别 == "前情疑点":
                check(alias in materials and alias.startswith("M"), "unproved_question")
            add(f"{key}:{n}", "关联号", [alias])
    check(placements.keys() == t.actions.keys(), "unassigned_action")
    for k, parents in dependencies.items():
        check(all(placements[v] <= placements[k] for v in parents), "reversed_scene")
    return refs


def _inherit(old, new, forward, origin, key):
    before, after = old.actions[origin], new.actions[key]
    deadline = before.最迟核对处
    current = after.最迟核对处
    if deadline.startswith("先于:"):
        check(
            current.startswith("先于:")
            and new.names[current[3:]] in forward[old.names[deadline[3:]]],
            "lost_deadline",
        )
    else:
        check(
            current.startswith("第") and int(current[1:-1]) <= int(deadline[1:-1]), "lost_deadline"
        )
    if not before.前提:
        return

    def covers(group, route):
        for term in group:
            source = old.target(term.引用)
            targets = forward.get(source, {source})
            if not any(new.target(y.引用) in targets and y.条件 == term.条件 for y in route):
                return False
        return True

    # Every old alternative has a successor. Each new route has to honour at least one.
    matches = {
        (i, j) for i, g in enumerate(before.前提) for j, r in enumerate(after.前提) if covers(g, r)
    }
    check(
        len({i for i, _ in matches}) == len(before.前提)
        and len({j for _, j in matches}) == len(after.前提),
        f"lost_premise:{origin}:{key}",
    )


def reconnect(c, old, new, forward, reverse, provided, refs):
    for k, a in old.actions.items():
        copies = [new.actions[x] for x in forward[k]]
        for other in copies:
            before = a.可改范围
            check_scope(before, other.可改范围)
            check(compatible_method(other.可改范围.保留边界, other.行动.描述), "conflicting_method")
            check(
                (before.执行者 or a.执行者 == other.执行者)
                and (before.对象 or a.对象 == other.对象)
                and (before.办法 or a.行动.描述 == other.行动.描述),
                "trial_permission",
            )
        for alias in a.依据:
            if alias.startswith("R"):
                check(any(alias in item.依据 for item in copies), "missing_requirement")
        for owner in {new.owners[v] for r in old.results[k] for v in forward[r]}:
            _inherit(old, new, forward, k, owner)
    for key, out in old.outcomes.items():
        check(any(same_outcome(out, new.outcomes[k]) for k in forward[key]), f"lost_result:{key}")
    for k, a in new.actions.items():
        permitted = {alias for x in reverse[k] for alias in old.actions[x].依据}
        check(
            all(not v.startswith(("A", "R")) or v in permitted for v in a.依据), "added_requirement"
        )
    for k, q in old.queries.items():
        for target in forward[k]:
            check(
                new.queries[target].关联号 in forward.get(q.关联号, {q.关联号}),
                f"lost_reference:{k}",
            )

    if provided is not None:
        actual = {(r.使用者, r.字段位置): r.新目标 for r in provided}
        check(len(actual) == len(provided), "duplicate_reference")
    for key, anchor in c.external:
        check(anchor in forward, "unknown_external")
        targets = actual.get((key, "关联号"), []) if provided is not None else [anchor]
        check(len(targets) == 1 and targets[0] in forward[anchor], "ambiguous_external")
        refs[key, "关联号"] = targets
    if provided is not None:
        check(actual == refs, "incomplete_reference_table")
    return [Reference(使用者=k, 字段位置=field, 新目标=v) for (k, field), v in refs.items()]
