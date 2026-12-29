"""S05 and S06 private projections. The writer has a separate, evidence-only path."""

from dataclasses import asdict, dataclass

from novel.core.material import Citation, Domain, Status
from novel.core.material.model import check
from novel.gateway.tools.protocol import fingerprint
from novel.memory import voice
from novel.memory.continuity import _inside
from novel.memory.inquiry import Topic
from novel.memory.search import Query, Search
from novel.planning.bounds import Interval
from novel.planning.design import Fact, State, Trial
from novel.planning.split import Brief
from novel.planning.split.items import digest
from novel.workflow import graph

from .join import Line, converge
from .path import Mark, Proposition, Relay, age, trace

__all__ = [
    "Line",
    "Years",
    "converge",
    "Mark",
    "Proposition",
    "Relay",
    "age",
    "trace",
    "topic",
    "visible",
    "Materials",
]


def topic(search, parent, number, pin, token):
    """Only a literal, already disclosed anchor can seed an H02 investigation."""
    ch = pin.source.local_id
    p = pin.spans[-1]

    def recheck(c):
        v = search.view(c, parent)
        check(
            v
            and v.role in ("P07", "P03")
            and token.strip()
            and token in pin.quote
            and pin.source.domain == Domain.FINAL
            and len(pin.spans) == 1
            and search.reopen(c, v, (ch, p.paragraph)) == pin,
            "outside_anchor",
        )

    search.db.read(recheck)
    query = Query(token, last=ch)
    result = search.ask(parent, query)
    check(result.status in (Status.OK, Status.EMPTY), "unavailable_history")
    known = tuple(h for h in result.hits if h.position <= (ch, p.paragraph))[:3]
    return Topic(
        number,
        "当时谁能感知到哪一步？",
        "只据实际观察与传播原句，分清同源转述。",
        query,
        known=known,
        anchors=(token,),
    )


def visible(search, task, scene, pins, *, seam=(), news=()):
    """Select existing H03 P08 blocks. No inferred label, version ID or private query."""
    passage = voice.for_task(search, task, scene, seam=seam, news=news)
    check(isinstance(passage, voice.Passage), "not_public_scene")
    return tuple(b for b in passage.blocks() if b.source in pins)


@dataclass(frozen=True, repr=False)
class Years:
    actor: int
    source: Citation
    born: Interval
    current: Interval
    birthday: bool | None = None
    aligned: bool = True


@dataclass(frozen=True, repr=False)
class Materials:
    search: Search
    parent: int
    brief: Brief
    scene: voice.Scene
    day: int
    records: tuple[Proposition | Relay, ...]
    schedule: Trial | None = None
    needed: tuple[tuple[str, int, str], ...] = ()

    years: tuple[Years, ...] = ()
    lines: tuple[Line, ...] = ()
    action: int = 0

    def _history(self):
        stop = max(
            (
                Mark(0, p).position()
                for p in self.brief.materials
                if p.source.domain == Domain.FINAL
            ),
            default=(0, 0, 0),
        )
        return trace(self.records, self.day, stop)

    def read(self, c, node):
        card = node.data.get("卡号")
        if card not in ("S05", "S06"):
            check(node.role != "P05", "wrong_specialty")
            return State("合并", resource_bound=node.role == "P06" and self.schedule is not None)
        row = graph.current(c, self.search.book, node.task)
        v = self.search.authority(c, row)
        check(
            v
            and v.role == node.role == "P05"
            and row["parent"] == self.parent
            and v.task == node.task
            and v.snapshot == graph.head(c, self.search.book)
            and v.allowed is None
            and v.viewpoint is None
            and v.cutoff == v.snapshot.last_chapter,
            "wrong_private_view",
        )
        refs = {
            f"M{i}": q
            for i, q in enumerate(self.brief.materials, 1)
            if f"M{i}" in node.data["输入"]
        }
        check(
            [digest(refs[n]) for n in node.data["输入"] if n in refs] == node.data["许可段"],
            "wrong_materials",
        )
        idx = voice.read(c, self.search.store, v.snapshot, day=self.day)

        def label(pin):
            return next((k for k, q in refs.items() if _inside(pin, (q,))), None)

        facts = []
        notes = ["区分人物获知和读者所见。未证实的因果、责任和拟议行动均不得视为事实。"]
        history = self._history()
        projection = idx.chain.projection
        for k, version in sorted(history.versions.items()):
            for stage, m in version.stages.items():
                ref = label(m.pin)
                check(ref, "missing_version_evidence")
                idx.chain.frames[m.pin.source.local_id - 1].version.verify(m.pin)
                if not version.actor and version.layer == "观察":
                    check(version.text in m.pin.quote, "unproved_observation")
                if version.actor and (
                    stage in ("读到", "采信") or version.layer == "观察" and stage == "形成"
                ):
                    role = "感知者" if stage == "形成" else "知情者"
                    check(
                        any(
                            known.role == role
                            and known.text == version.text
                            and known.moment == m.day
                            and (stage != "采信" or known.stance == "认定")
                            and known.event in idx.order
                            and _inside(
                                projection.events[idx.order[known.event]].row.source, (m.pin,)
                            )
                            for known in projection.known(version.actor)
                        ),
                        "unproved_observation",
                    )
                if card == "S06" and stage == "形成" and version.layer != "观察":
                    continue
                kind = "未决" if stage == "可能抵达" or version.layer != "观察" else "已发生"
                layer = version.layer if stage == "形成" else version.layer + "的转述"
                facts.append(
                    Fact(
                        f"实体{version.actor}"
                        if version.actor
                        else ("读者原文" if layer == "观察" else "规划私有"),
                        k,
                        f"{layer}·{version.text}·{version.path}·{stage}",
                        str(m.day),
                        "仅规划",
                        kind,
                        ref,
                    )
                )
        if card == "S06":
            for y in self.years:
                check(y.source in refs.values() and y.actor > 0, "missing_age_evidence")
                a = age(y.born, y.current, birthday=y.birthday, aligned=y.aligned)
                span = (
                    f"{a.low}至{a.high if a.high is not None else '上界待核'}" if a else "历法待核"
                )
                facts.append(
                    Fact(
                        f"实体{y.actor}",
                        "年龄",
                        span,
                        str(self.day),
                        "仅规划",
                        "已发生" if a else "未决",
                        label(y.source),
                    )
                )
            for line in self.lines:
                last = next(
                    (
                        e
                        for e in reversed(idx.by_person.get(line.actor, ()))
                        if e.row.item.种类 == "行动"
                        and any(p.role == "主体" and p.entity == line.actor for p in e.parties)
                    ),
                    None,
                )
                ref = label(line.last.pin)
                check(
                    ref
                    and last
                    and last.moment == line.last.day
                    and last.row.source == line.last.pin
                    and last.row.item.附项.地点 == line.road.origin,
                    "wrong_last_position",
                )
                facts.append(
                    Fact(
                        f"实体{line.actor}",
                        line.road.destination,
                        f"拟从{line.road.origin}启程，旅时{line.road.duration.low}至{line.road.duration.high if line.road.duration.high is not None else '待核'}",
                        str(line.last.day),
                        "仅规划",
                        "未决",
                        ref,
                    )
                )
            reunion = idx.plan(self.scene)
            for person, side in (
                (self.scene.speaker, reunion.speaker),
                (self.scene.listener, reunion.listener),
            ):
                last = next(
                    (e for e in reversed(side.experiences) if e.row.item.种类 in ("行动", "物件")),
                    reunion.exchange,
                )
                if not last:
                    notes.append(f"实体{person}的最后行动未明，不据此认定在场。")
                    continue
                for e in (last, *side.agreements):
                    ref = label(e.row.source)
                    check(ref, "missing_line_evidence")
                    item = e.row.item
                    facts.append(
                        Fact(
                            f"实体{person}",
                            item.对象,
                            f"{item.种类}·{getattr(item.附项, '动作', '')}·{item.后态}",
                            item.时点,
                            "仅规划",
                            "已发生",
                            ref,
                        )
                    )
        return State(
            fingerprint([self.day, asdict(self.scene), self.needed]),
            tuple(facts),
            tuple(notes),
            resource_bound=card == "S06",
        )

    def trial(self, node, value):
        if node.role != "P06" and node.data.get("卡号") != "S06":
            return None
        if self.schedule:
            check(self.schedule.actions.snapshot.book_id == self.search.book, "wrong_schedule")
        if self.needed:
            history = self._history()
            if not all(history.knows(*key) for key in self.needed):
                return None
        if self.lines and self.schedule:
            return converge(self.schedule, self.action, self.lines, self._history())
        return self.schedule
