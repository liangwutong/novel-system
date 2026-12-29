"""Plan-local identities, outcome dependencies, and separate private interpretations."""

import re
from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter
from typing import NamedTuple

from novel.book.resolve.protocol import normalized
from novel.book.verify.lengths import scope
from novel.core.material.model import check
from novel.memory.opening.model import coordinate


class ResultRef(NamedTuple):
    book_id: str
    version: int
    action: int
    item: int


class Dependency(NamedTuple):
    source: ResultRef | int
    condition: str


def _index(pairs):
    entries = defaultdict(dict)
    for key, value in pairs:
        entries[key][value] = None
    return {k: tuple(v) for k, v in entries.items()}


def _topology(preceding):
    try:
        return tuple(TopologicalSorter(preceding).static_order())
    except CycleError as exc:
        raise ValueError("action_cycle:" + ",".join(map(str, exc.args[1]))) from None


def length_rules(memory):
    """Only standalone, active, unconditional prose rules are removed from plot obligations."""
    if not memory.conditions:
        return {}
    counts = Counter(r.owner for r in memory.conditions)
    eligible = {
        r.id
        for r in memory.records
        if (r.kind, r.state) in (("要求", "待办"), ("禁令", "生效"))
        and r.activation in ("未说明", "无", "无条件")
    }
    return {
        r.owner: r
        for r in memory.conditions
        if r.owner in eligible and counts[r.owner] == 1 and scope(r)
    }


class Graph:
    def __init__(self, snapshot, version, memory, data, parents):
        self.snapshot = snapshot
        self.version = version
        self.memory = memory
        self.data = data
        self.actions = dict(enumerate(data.actions, 1))
        self.outcomes = {
            ResultRef(snapshot.book_id, version, i, j): out
            for i, a in self.actions.items()
            for j, out in enumerate(a.预期结果, 1)
        }
        limits = length_rules(memory)
        self._archive = {
            r.id: r
            for r in memory.records
            if r.state not in ("已替代", "待证") and r.id not in limits
        }
        self.requirements = tuple(i for i, r in self._archive.items() if r.kind == "要求")
        self.bans = tuple(i for i, r in self._archive.items() if r.kind == "禁令")
        self._names = {normalized(a.行动.简称): i for i, a in self.actions.items()}
        check(
            len(self._names) == len(self.actions) and not any(":" in s for s in self._names),
            "ambiguous_action",
        )
        self.entities = {"实体" + str(e.id): e.kind for e in memory.entities}
        self._spellings = {normalized(m.spelling) for m in memory.mentions}
        self._link(parents)
        self._intent()

    def _actor(self, value):
        if value in self.entities:
            return self.entities[value]
        group = re.fullmatch(r"拟议(人物|势力|物件|地点|规则):([^:：]+)", value)
        check(group, "unknown_entity")
        label = normalized(group[2])
        check(label and label not in self._spellings, "ambiguous_entity")
        self._spellings.add(label)
        self.entities[value] = group[1]
        return group[1]

    def _action(self, label):
        number = self._names.get(normalized(label))
        check(number, "unknown_action")
        return number

    def _ref(self, value, parents, *, proof=False):
        match = re.fullmatch(r"(记录|要求)([1-9][0-9]{0,17})", value)
        if match:
            key = int(match[2])
            r = self._archive.get(key)
            check(r, "missing_evidence")
            if match[1] == "要求":
                check(
                    r.kind in ("要求", "禁令", "承诺") and (proof or r.kind != "禁令"),
                    "wrong_requirement",
                )
            else:
                check(
                    r.kind not in ("要求", "禁令", "承诺") and (proof or r.state == "已核"),
                    "wrong_record",
                )
            return key
        book = self.snapshot.book_id
        parent = re.fullmatch(
            r"上案:([1-9][0-9]{0,17}):([1-9][0-9]{0,17}):([1-9][0-9]{0,17})", value
        )
        if parent:
            key = ResultRef(book, *map(int, parent.groups()))
            check(key in parents, "inactive_parent_result")
            return key
        local = re.fullmatch(r"结果:([^:：]+):([1-9][0-9]{0,17})", value)
        check(local and not proof, "invalid_result")
        key = ResultRef(book, self.version, self._action(local[1]), int(local[2]))
        check(key in self.outcomes, "missing_result")
        return key

    def _link(self, parents):
        self.before = {}
        self.deadlines = {}
        self.routes = {}
        pending = set()
        links = {i: set() for i in self.actions}
        reverse = []
        origins = []
        for i, a in self.actions.items():
            check(a.依据, "missing_basis")
            for cite in a.依据:
                if cite != "拟议":
                    origins.append((self._ref(cite, parents, proof=True), i))
            if (
                not a.执行者
                or not a.预期结果
                or a.行动.描述 == "待证"
                or any("待证" in (out.动作, out.完成标准, out.场合) for out in a.预期结果)
            ):
                pending.add(i)
            for group in (
                a.执行者,
                a.对象,
                *(g for out in a.预期结果 for g in (out.对象, out.受众)),
            ):
                check(len(set(group)) == len(group), "duplicate_party")
                for person in group:
                    if person == "待证":
                        pending.add(i)
                    else:
                        self._actor(person)
            latest = a.最迟核对处
            if latest.startswith("先于:"):
                later = self._action(latest[3:])
                self.before[i] = later
                links[later].add(i)
            elif latest == "未定":
                pending.add(i)
            else:
                n = coordinate(latest, "章")
                check(n and n > self.snapshot.last_chapter, "invalid_deadline")
                self.deadlines[i] = n
            routes = []
            for j, group in enumerate(a.前提, 1):
                check(group, "empty_route")
                terms = []
                for k, term in enumerate(group, 1):
                    ref = self._ref(term.引用, parents)
                    if isinstance(ref, ResultRef) and ref.version == self.version:
                        links[i].add(ref.action)
                    terms.append(Dependency(ref, term.条件))
                    reverse.append((ref, (i, j, k)))
                routes.append(tuple(terms))
            self.routes[i] = tuple(routes)
        self.order = _topology(links)
        self.reverse = _index(reverse)
        self.by_record = _index(origins)
        self.by_actor = _index((p, i) for i, a in self.actions.items() for p in a.执行者)
        self.by_target = _index((p, i) for i, a in self.actions.items() for p in a.对象)
        self.by_deadline = _index((n, i) for i, n in self.deadlines.items())
        self.pending = tuple(sorted(pending))
        check(
            set(self.data.near) <= self.actions.keys() and not pending.intersection(self.data.near),
            "pending_near",
        )

    def _intent(self):
        self.goals = dict(enumerate(self.data.goals, 1))
        self.issues = dict(enumerate(self.data.issues, 1))
        for goal in self.goals.values():
            check(self._actor(goal.主体) in ("人物", "势力"), "invalid_party")
            check(
                set(goal.依据) <= self._archive.keys() and (goal.性质 == "推测" or goal.依据),
                "missing_goal_evidence",
            )
        self.goals_by_subject = _index(((g.主体, g.时段), i) for i, g in self.goals.items())
        self.goals_by_topic = _index((g.事项, i) for i, g in self.goals.items())
        self.by_motive = _index(
            (i, self._action(a)) for i, g in self.goals.items() for a in g.关联行动
        )
        for issue in self.issues.values():
            for party in (issue.主体, *issue.对象, *issue.受众):
                self._actor(party)
            check(
                set(issue.关联要求) <= set(self.requirements)
                and set(issue.依据) <= self._archive.keys(),
                "missing_issue_evidence",
            )
            check(not issue.关联要求 or issue.阶段 != "保留开放", "mandatory_open")
            check(
                issue.阶段 not in ("推进中", "部分解决") or issue.依据, "missing_progress_evidence"
            )
        self.by_audience = _index(
            ((q.命题, q.未决层次, who, q.预定落点), i)
            for i, q in self.issues.items()
            for who in q.受众
        )

    def satisfied(self, action, attained, *, proved=()):
        """Only actual results and separately checked use-time conditions can admit an action."""
        routes = self.routes[action]
        return action not in self.pending and (
            not routes
            or any(
                all(
                    dep.source in attained and (dep.condition == "无" or (action, j, k) in proved)
                    for k, dep in enumerate(group, 1)
                )
                for j, group in enumerate(routes, 1)
            )
        )

    def blocked(self, unavailable):
        """Loss propagation across alternatives, not a proof of positive feasibility."""
        lost = set(unavailable)
        blocked = set()
        for i in self.order:
            paths = self.routes[i]
            if paths and all(any(d.source in lost for d in row) for row in paths):
                blocked.add(i)
                for j in range(1, len(self.actions[i].预期结果) + 1):
                    lost.add(ResultRef(self.snapshot.book_id, self.version, i, j))
        return tuple(sorted(blocked))

    def progress(self, *, confirmed=None, released=()):
        """Project program-checked receipts, never infer closure from a candidate's wording."""
        status = {
            (r.kind, i): r.state
            for i, r in self._archive.items()
            if r.kind in ("要求", "承诺", "禁令")
        }
        status.update({(q.类别, i): q.阶段 for i, q in self.issues.items()})
        for n in released:
            check(n in self.bans, "unknown_ban")
            status["禁令", n] = "已解除"
        for key, proof in (confirmed or {}).items():
            # Only a previously attested event can resolve a prior promise. D06 has no
            # locked prose yet that could fulfil a future user requirement.
            check(key in status and key[0] not in ("禁令", "要求") and proof, "unconfirmed_outcome")
            check(
                all(n in self._archive and self._archive[n].state == "已核" for n in proof),
                "unconfirmed_outcome",
            )
            if key[0] == "承诺":
                promise = self._archive[key[1]]
                check(
                    promise.subject is not None
                    and any(
                        self._archive[n].subject == promise.subject
                        and self._archive[n].kind in ("事件", "行使", "关系")
                        and self._archive[n].negative == "否"
                        and promise.day is not None
                        and self._archive[n].day is not None
                        and self._archive[n].day >= promise.day
                        for n in proof
                    ),
                    "unconfirmed_outcome",
                )
            status[key] = "已履行" if key[0] == "承诺" else "已解决"
        return status
