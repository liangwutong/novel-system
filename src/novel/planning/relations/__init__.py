"""H11. Private character choices and directional evidence within a P04 grant."""

from dataclasses import asdict, dataclass, replace

from novel.core.material import Domain
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import opening, voice
from novel.memory.continuity import _inside
from novel.memory.inquiry import Topic
from novel.memory.search import Query, Search
from novel.planning.design import Fact, State
from novel.planning.split import Brief
from novel.planning.split.items import digest
from novel.workflow import graph


@dataclass(frozen=True)
class Goal:
    person: int
    source: str
    aim: str
    cost: str = ""
    concession: str = ""


@dataclass(frozen=True)
class Question:
    card: str
    scene: voice.Scene
    goals: tuple[Goal, ...] = ()
    impact: str = "普通"

    @property
    def people(self):
        check(self.card in ("S01", "S02"), "wrong_specialty")
        if self.card == "S01":
            return (self.scene.speaker,)
        check(self.scene.speaker != self.scene.listener, "same_person")
        return self.scene.speaker, self.scene.listener


def _counters(v):
    return {
        n.position
        for n in v.notes
        if n.counter
        and n.recorded <= v.cutoff
        and n.revision <= v.snapshot.memory
        and (v.day is None or n.day is None or n.day <= v.day)
    }


def _occurrences(index, q, counters):
    """The pair may share a scene, but never infer one person's knowledge from the other."""
    reunion = index.plan(q.scene)
    pair = set(q.people)
    last = index.order[reunion.exchange.event] if reunion.exchange else -1
    observed = {p: {k.event: k for k in index.chain.projection.known(p)} for p in pair}
    for who in q.people:
        side = reunion.speaker if who == q.scene.speaker else reunion.listener
        other = next(iter(pair - {who}), None)
        knowledge = observed[who]
        allowed = {e.event for _, e in side.qualifications}
        resources = {e.event for _, (_, e) in side.resources}
        for e in index.by_person.get(who, ()):
            item = e.row.item
            roles = {p.role for p in e.parties if p.entity == who}
            subject = "主体" in roles
            receiver = "接收方" in roles
            knows = knowledge.get(e.event)
            direct = pair <= index.dialogue[e.event]
            counter = any((e.chapter, p.paragraph) in counters for p in e.row.source.spans)
            after = last >= 0 and index.order[e.event] > last
            if item.种类 == "称谓" and q.card == "S02" and not direct:
                continue
            if not (subject or receiver or knows or "交出方" in roles or "听者" in roles):
                continue
            label = item.种类
            kind = "已发生"
            perception = knows and not (subject or receiver)
            if perception:
                label = f"{knows.role}·{knows.path}·{knows.text}·{knows.stance}"
                kind = "未决" if knows.stance in ("存疑", "听闻", "否认") else "已发生"
            elif not subject and "听者" in roles:
                label, kind = "列作听者，未证知悉或采信", "未决"
            elif item.种类 == "言语":
                hears = "、".join(item.附项.听者) or "无明示听者"
                label = f"{item.附项.来源}·自述或说法·听者{hears}·{item.附项.命题}"
                kind = "未决"
            elif item.种类 == "称谓":
                label = f"称谓用例·{item.附项.场合}·{item.附项.新称}，不据此判断亲疏"
            elif item.种类 == "关系":
                label = f"关系·{item.附项.方向}·{item.附项.场合}·{item.附项.表现}"
            elif item.种类 in ("任职", "权限"):
                kind = "授权" if e.event in allowed else "未决"
                label += "·当前有效" if kind == "授权" else "·不得据旧记录主张现权"
            elif item.种类 == "资源" and e.event not in resources:
                label += "·历史变化，余额未据此确认"
                kind = "未决"
            elif item.种类 == "行动":
                label = f"{item.附项.地点}·{item.附项.动作}·{item.附项.结果}"
                kind = "意愿" if item.附项.动作 in ("形成意图", "调整意图", "放弃意图") else "行动"
            shared = other and e.event in observed[other]
            audience = (
                "本方经历" if not other else ("另方有获知记录" if shared else "另一方未证传达")
            )
            if after:
                audience = "上次交流后·" + audience
            if e == reunion.exchange:
                audience = "最后交流·" + audience
            if e == reunion.contact:
                audience = "最后同场·" + audience
            matter = (
                label
                if perception or (not subject and "听者" in roles)
                else f"{label}·{item.前态}→{item.后态}"
            )
            if counter:
                matter = "反例·" + matter
            priority = 3
            if counter:
                priority = 0
            elif e in (reunion.exchange, reunion.contact):
                priority = 1
            elif e == reunion.similar or kind == "授权":
                priority = 2
            yield e, who, matter, audience, kind, priority


def topic(search, parent, question, text):
    """Select concrete paragraphs before the P04 scope exists. Keep the H02 known-hit limit."""

    def collect(c):
        v = search.view(c, parent)
        check(
            v
            and v.role in ("P03", "P07")
            and v.allowed is None
            and v.viewpoint is None
            and v.cutoff == v.snapshot.last_chapter,
            "private_scope",
        )
        if not v.cutoff:
            return v, ()
        idx = voice.read(c, search.store, v.snapshot, day=v.day)
        order = {}
        for e, _, _, _, _, rank in _occurrences(idx, question, _counters(v)):
            for span in e.row.source.spans:
                key = e.chapter, span.paragraph
                order[key] = min(order.get(key, (9, 0)), (rank, -idx.order[e.event]))
        return v, sorted(sorted(order, key=order.get)[:3])

    v, positions = search.db.read(collect)
    hits = tuple(search.cover(parent, ch, p, p)[0] for ch, p in positions)
    check(search.db.read(lambda c: search.view(c, parent)) == v, "changed_permission")
    return Topic(1, text, "核当时处境、实际获知与反例", Query(text), known=hits)


def _label(materials, quote):
    return next((name for name, q in materials.items() if _inside(quote, (q,))), None)


def project(index, question, materials, *, counters=(), initial=()):
    """Construct H10 state from selected evidence. No published state is modified."""
    facts = list(initial)
    people = question.people
    notes = [
        f"场合{question.scene.occasion}，关系阶段{question.scene.stage or '待辨'}。按人分开核已证经历、说法和推测。"
    ]
    if index:
        rows = sorted(_occurrences(index, question, counters), key=lambda row: row[0].position)
        for e, who, matter, audience, kind, rank in rows:
            alias = _label(materials, e.row.source)
            if not alias:
                check(rank != 0, "missing_counter")
                check(rank != 1, "missing_contact")
                continue
            item = e.row.item
            facts.append(
                Fact(
                    f"实体{who}",
                    item.对象,
                    matter,
                    f"第{e.chapter}章·{item.时点}",
                    audience,
                    kind,
                    alias,
                )
            )
    for person in people:
        if not any(f.actor == f"实体{person}" for f in facts):
            notes.append(f"实体{person}未见核实经历，保持留白，不推定对方已知。")
    for g in question.goals:
        check(
            g.person in people
            and g.aim.strip()
            and any(f.source == g.source and f.actor == f"实体{g.person}" for f in facts),
            "unsupported_goal",
        )
        facts.append(
            Fact(
                f"实体{g.person}",
                "本次选择",
                f"拟议目标{g.aim}，代价{g.cost or '未知'}，让步条件{g.concession or '未知'}",
                "本次计划",
                "规划私有假设",
                "未决",
                g.source,
            )
        )
    check(facts, "missing_relation_evidence")
    notes.append(
        "逐项说明不同场合下的依据和成立条件。反例不得省略。未证动机与让步只作拟议，消息送出不等于收悉。"
    )
    version = fingerprint([asdict(question), [(k, digest(q)) for k, q in materials.items()]])
    return State(version, tuple(facts), tuple(notes), impact=question.impact)


@dataclass(frozen=True)
class Materials:
    search: Search
    parent: int
    brief: Brief
    questions: dict[int, Question]

    def read(self, c, node):
        if node.role != "P05":
            return State(self.brief.objective)
        q = self.questions.get(node.number)
        check(q and node.data["卡号"] == q.card, "wrong_specialty")
        row = graph.current(c, self.search.book, node.task)
        v = self.search.authority(c, row)
        check(
            row["parent"] == self.parent
            and v
            and v.role == "P05"
            and v.task == node.task
            and v.allowed is None
            and v.viewpoint is None
            and v.cutoff == v.snapshot.last_chapter
            and v.snapshot == graph.head(c, self.search.book),
            "private_scope",
        )
        chosen = {
            f"M{i}": r
            for i, r in enumerate(self.brief.materials, 1)
            if f"M{i}" in node.data["输入"]
        }
        check(
            [digest(chosen[k]) for k in node.data["输入"] if k in chosen] == node.data["许可段"],
            "wrong_materials",
        )
        store = self.search.store
        idx = voice.read(c, store, v.snapshot, day=v.day) if v.cutoff else None
        initial = []
        if any(m.source.domain == Domain.COMMISSION for m in chosen.values()):
            happened = {r.id for r in opening.happened(c, v.snapshot, day=v.day)}
            versions = {}
            for r in opening.planning(c, v.snapshot).records:
                who = r.speaker if r.kind == "说法" else r.subject
                if who not in q.people or r.state == "待证":
                    continue
                proof = opening.evidence(c, store, v.snapshot, r.id, versions=versions)
                if source := next((k for k, m in chosen.items() if m in proof), None):
                    label = f"开篇依据·{r.kind}·{r.name}·{r.action}·{r.content}"
                    initial.append(
                        Fact(
                            f"实体{who}",
                            r.content,
                            label,
                            r.story,
                            "按原条件核，非当前证明",
                            "已发生" if r.id in happened else "未决",
                            source,
                        )
                    )
        state = project(idx, q, chosen, counters=_counters(v), initial=initial)
        return replace(state, mutable=bool(self.brief.editable))
