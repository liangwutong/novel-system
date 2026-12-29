"""G03. Build question-centred sequences, trace results backwards and check scope."""

from collections import defaultdict
from dataclasses import asdict

from novel.core.material import RecordRef
from novel.core.rights import Action, Selection, Use, Window, authorize
from novel.core.rights.policy import fingerprint, require
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.library.evidence import Event, Name, Scene
from novel.library.evidence.checks import excerpts
from novel.library.verify.work import Work
from novel.prompts import RoundKey
from novel.prompts.compile import Block, External
from novel.prompts.compile.model import canonical

from .index import Index, sample
from .protocol import Path, Result, Sequence, Summary

MAX_SCENES = 20

__all__ = ["Processes", "Result", "Path", "Sequence", "Summary"]


def _visible(record, window):
    return all(window.first <= q.paragraph <= window.last for q in record.quotes)


def _questions(annotations):
    """Map an original action to its question. A continuation cannot create a new start."""
    origin = defaultdict(set)
    for batch, answer in annotations:
        for scene in answer.场景:
            for action in scene.动作:
                if not action.接前号:
                    mark = action.引证
                    n = batch.slices[mark.段号 - 1].first
                    origin[n, mark.扩引 or mark.原句, action.对象, action.选择, action.原称].add(
                        action.问题
                    )
    return origin


def _tracks(group, reviewer, people, origins):
    events = [r for r in group.records if isinstance(r.data, Event)]
    problems = defaultdict(list)
    near = defaultdict(list)
    for record in events:
        event = record.data
        q = record.quotes[0]
        name = reviewer.records["name", event.actor].data.original
        key = q.paragraph, q.text, event.target, event.choice, name
        for question in sorted(origins[key]):
            problems[question].append(record)
        near["target", event.target].append(record)
        near["actor", people.get(event.actor, event.actor)].append(record)
    if not events:
        yield "本段有哪些影响理解的日常往来？", (), group.responsibility
    for question, starts in problems.items():
        # Start at the last known outcome and revisit both parties, even during an absence.
        related = set(starts)
        for r in reversed(starts):
            related.update(near["target", r.data.target])
            related.update(near["actor", people.get(r.data.actor, r.data.actor)])
        lo = min(reviewer.records["scene", r.data.scene].quotes[0].paragraph for r in related)
        hi = max(reviewer.records["scene", r.data.scene].quotes[-1].paragraph for r in related)
        area = group.responsibility
        if lo > area.first and reviewer.lengths[lo - 2]:
            lo -= 1
        if hi < area.last and reviewer.lengths[hi]:
            hi += 1
        yield question, tuple(s.number for s in starts), Window(lo, 0, hi, reviewer.lengths[hi - 1])


def _chunks(group, area, lengths):
    """Split only at scene ends. A scene spanning chapters is indivisible."""
    lo = area.first
    last = None
    count = 0
    size = 0
    for r in group.records:
        if not isinstance(r.data, Scene) or not _visible(r, area):
            continue
        start = r.quotes[0].paragraph
        amount = sum(len(q.text) for q in r.quotes)
        if last and last < start and (size + amount > 4800 or count >= MAX_SCENES):
            yield Window(lo, 0, last, lengths[last - 1])
            lo = start
            count = size = 0
        last = r.quotes[-1].paragraph
        size += amount
        count += 1
    yield Window(lo, 0, area.last, area.end)


class Processes:
    def __init__(self, verifier, receiver, *, gateway=None, profiles=None):
        self.gw = gateway or verifier.gw
        self.review = verifier
        self.reader = verifier.reader
        self.grant = verifier.grant
        require(
            self.gw.service is verifier.gw.service
            and self.gw.authority.reader is self.reader
            and receiver.role == "L02",
            "annotation_scope",
        )
        self.work = Work(self.gw, "L02")
        self.use = Use(self.grant.subject, self.work.book, "summary", Action.ANNOTATE, receiver)
        self.profiles = profiles or {}
        self.origins = _questions(verifier.annotations)

    def _allow(self, window):
        self.reader.authority.require_active((self.grant,))
        authorize(self.grant, self.use, window, self.reader.now())

    def _read(self, windows):
        require(
            all(any(s.covers(w) for s in self.review.prepared.sections) for w in windows),
            "outside_selection",
        )
        selections = tuple(Selection(self.grant, w) for w in windows)
        reading = self.reader.prepare(self.use, selections)
        return {n: part for c in reading.citations for n, part in excerpts(c).items()}

    def _ask(
        self, group, windows, question, pin, step, *, people, focus=None, prior=None, scope=None
    ):
        merge = scope is not None
        key = RoundKey("L02", "merge" if merge else "main")
        profile = self.profiles.get(key)
        schema = ReplySchema(
            key, Summary if merge else Sequence, route=self.gw.route_for(key, profile)
        )
        request = self.work.request(
            pin, key.mode + str(step), {"windows": [asdict(w) for w in windows]}
        )
        blocks = []

        def add(slot, text):
            blocks.append(
                Block(
                    slot,
                    text,
                    RecordRef(self.work.book, "过程", request.task_id, len(blocks) + 1),
                    "anonymous",
                )
            )

        add("问题", question)
        add(
            "版本",
            "同版。按下列原段范围分别从第一段号顺数，空行也计入。原句须能唯一定位，必要时附扩引，其他情形留空。",
        )
        add(
            "读权",
            canonical([(w.first, w.last) for w in windows])
            + "。只凭所示原段，缺段填待补段，勿以披露次序代替故事时间。",
        )
        if merge:
            doc = self.review.prepared.manifest
            add("来源标签", canonical(dict(书名=doc.work_id, 来源=doc.source_id, 范围=scope[:2])))
            add(
                "已核场景",
                canonical([(r.number, [q.paragraph for q in r.quotes]) for r in scope[2]])
                + "。给每个阶段的证据和不合这一概括的原句，不能把一幕的说法推广为常态。",
            )
        else:
            rows = []
            for r in group.records:
                if not _visible(r, windows[0]):
                    continue
                first = r.quotes[0].paragraph
                if isinstance(r.data, Scene):
                    rows.append(("场", r.number, first, r.quotes[-1].paragraph))
                if isinstance(r.data, Event):
                    a = r.data
                    rows.append(("事件", r.number, a.scene, first, a.actor, a.target, a.choice))
                if isinstance(r.data, Name):
                    rows.append(
                        (
                            "称号",
                            r.number,
                            r.data.scene,
                            r.data.original,
                            people.get(r.number, r.number),
                        )
                    )
            add(
                "原段与事件",
                canonical(rows)
                + "。场列场号与首末段，事件列事件号、场号、首段、称号、对象、选择。称号列提及号、场号、原称和已核人物号。"
                "问题原样交回。成员按原文顺序从一计号，联系的从、至填成员号，获知填本场称号。无对应事件、无前次披露时填0。结果逐字抄原段，无结果留空。"
                "联系依据须覆盖两端。从末段结果反查选择与中间变化，断开处列缺口。",
            )
            if prior:
                add(
                    "未决",
                    "已读部分只交前端、接缝与尚未解决的依据。所列成员号沿用，本批从"
                    + str(prior[-1][0] + 1)
                    + "接排。"
                    + canonical(prior),
                )
        job = Job(
            request,
            schema,
            tuple(blocks),
            self.use.receiver,
            "summary",
            "原作标注",
            windows[-1].last,
            0,
            step=step,
            external=External(
                self.reader, self.use, tuple(Selection(self.grant, w) for w in windows)
            ),
            profile=profile,
            focus=focus,
        )
        return self.work.send(job, lambda _: True)

    def _expand(self, pin, window, bounds, missing, spent):
        if spent >= 2 or any(not bounds.first <= n <= bounds.last for n in missing):
            return window, spent, "insufficient"
        return self.work.expand(
            pin,
            self.use.receiver,
            window,
            bounds,
            self.review.lengths,
            missing,
            spent,
            allow=self._allow,
            profile=self.profiles.get(RoundKey("B03", "L02")),
        )

    def _sequence(self, group, question, area, people, focus):
        batches = []
        spent = 0
        prior = []
        for i, window in enumerate(_chunks(group, area, self.review.lengths)):
            carry = prior if len(prior) <= 4 else [prior[0], *prior[-3:]]
            pin = fingerprint(
                [
                    "process",
                    self.review.version,
                    question,
                    asdict(area),
                    focus,
                    i,
                    carry,
                    sorted(people.items()),
                ]
            )
            while True:
                body = self._ask(
                    group,
                    (window,),
                    question,
                    pin,
                    1 + spent,
                    people=people,
                    focus=focus,
                    prior=carry,
                )
                missing = tuple(body.待补段)
                if not missing:
                    break
                new, spent, issue = self._expand(pin, window, group.responsibility, missing, spent)
                if issue:
                    body = body.model_copy(update={"缺口": [*body.缺口, "待补段未获证据"]})
                    break
                window = new
            batches.append((window, body, self._read((window,))))
            for m in body.成员:
                require(m.原段, "missing_member")
                prior.append((len(prior) + 1, m.场号, m.事件号, m.结果, m.原段[-1].model_dump()))
        return batches

    def _describe(self, index, group):
        stages = defaultdict(list)
        for r in group.records:
            if isinstance(r.data, Scene) and ("scene", r.number) in index.proved:
                volume = self.review.catalog.lines[r.quotes[0].paragraph - 1].volume
                if volume is not None and all(
                    self.review.catalog.lines[q.paragraph - 1].volume == volume for q in r.quotes
                ):
                    stages["volume", volume].append(r)
                stages["work", 1].append(r)
        for target, n in sorted(stages):
            rows = stages[target, n]
            if target == "volume" and any(
                group != other
                and any(
                    self.review.catalog.lines[q.paragraph - 1].volume == n
                    for r in other.records
                    if isinstance(r.data, Scene)
                    for q in r.quotes
                )
                for other in self.review.groups
            ):
                # Never issue a volume-wide description from either disconnected section.
                index.pending.append("卷内缺段")
                continue
            if target == "work" and (len(self.review.groups) > 1 or self.review.prepared.gaps):
                index.pending.append("全书缺段")
                continue
            chosen = (
                rows
                if len(rows) <= 6
                else [rows[i] for i in sorted({0, len(rows) // 2, len(rows) - 1})]
            )
            windows = sample([q.paragraph for r in chosen for q in r.quotes], self.review.lengths)
            scope = (target, n, chosen)
            pin = fingerprint(["merge", self.review.version, target, n, [r.number for r in chosen]])
            question = (
                "本卷" if target == "volume" else "全书"
            ) + "的概览、题材和叙述声音分别由哪些阶段支持？"
            spent = 0
            bounds = Window(windows[0].first, 0, windows[-1].last, windows[-1].end)
            while True:
                body = self._ask(group, windows, question, pin, 1 + spent, scope=scope, people={})
                if not body.待补段:
                    break
                missing = tuple(body.待补段)
                start = min(windows, key=lambda w: abs(w.first - missing[0]))
                new, spent, issue = self._expand(pin, start, bounds, missing, spent)
                if issue:
                    break
                lines = [w.first for w in windows]
                lines.extend(range(new.first, new.last + 1))
                windows = sample(lines, self.review.lengths)
            index.summary(target, n, body, chosen, self._read(windows))

    def run(self, *, focus=None, summaries=True):
        for g in self.review.groups:
            self._allow(g.responsibility)
        audit = self.review.run(i for i in self.review.candidates() if i.kind == "身份")
        index = Index(self.review, audit)
        groups = []
        for g in self.review.groups:
            index.start(g, self._read((g.responsibility,)))
            people = index.people
            for question, required, area in _tracks(g, self.review, people, self.origins):
                batches = self._sequence(g, question, area, people, focus)
                index.path(question, batches, required)
            if summaries and self.review.prepared.chapter_range is None:
                self._describe(index, g)
            groups.append(index.finish())
            self._allow(g.responsibility)
        return Result(
            self.review.version,
            self.grant.fingerprint,
            tuple(groups),
            tuple(index.paths),
            tuple(index.descriptions),
            tuple(index.pending),
            audit,
        )
