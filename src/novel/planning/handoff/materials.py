"""Freeze chapter positions and their original evidence at the current post-lock boundary."""

from dataclasses import asdict, dataclass

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import continuity, opening
from novel.memory.correction.ledger import post_lock
from novel.planning import volume
from novel.planning.replan import Case
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from . import protocol


@dataclass(frozen=True, repr=False)
class Document:
    snapshot: object
    root: int
    volume: int
    frames: tuple
    pages: tuple
    events: tuple
    uncertain: frozenset
    pending: frozenset
    known: frozenset
    goals: dict
    required: dict
    private: tuple

    @property
    def first(self):
        return self.frames[0].chapter

    @property
    def last(self):
        return self.frames[-1].chapter

    def basis(self, ends, look):
        return fingerprint(
            [
                asdict(self.snapshot),
                self.root,
                self.volume,
                ends,
                look,
                [(f.chapter, f.receipt, f.version.text.sha256) for f in self.frames],
                self.goals,
                self.required,
                self.private,
            ]
        )


def read(c, store, s):
    b = s.book_id
    check(s == graph.head(c, b), "stale_handoff")
    root, basis = post_lock(c, s)
    rows = c.execute(
        """SELECT t.* FROM receipts r JOIN successors z USING(book_id,receipt_id)
        JOIN tasks t ON t.book_id=z.book_id AND t.task_id=z.task_id
        WHERE r.book_id=? AND r.operation='impact' AND r.task_id=? AND r.actual=?""",
        (b, root, basis),
    ).fetchall()
    check(
        len(rows) == 1
        and rows[0]["acceptance"] == "F02"
        and basis == rows[0]["snapshot_id"] == s.snapshot_id
        and rows[0]["chapter"] == s.last_chapter
        and graph.valid(c, rows[0]),
        "missing_handoff_task",
    )
    chain = continuity.read(c, store, s)
    plan = volume.results(c, s)
    i = plan.index
    book = plan.book.proposal
    v = book.分卷草案[i - 1]
    check(
        not chain.last.terminal
        and i < len(plan.book.layout.ends)
        and v.末章 == s.last_chapter
        and not chain.projection.disputes,
        "not_volume_end",
    )
    frames = chain.frames[v.首章 - 1 :]
    check(frames and all(f.volume == i for f in frames), "wrong_volume_range")
    proj = chain.projection
    pages = tuple(q for q in proj.reader if q.source.local_id >= v.首章)
    events = {
        e.event: e for e in (*proj.events, *proj.pending, *proj.unresolved) if e.chapter >= v.首章
    }
    knowledge = set()
    for person, entries in proj.observations.items():
        for k in entries:
            if k.event in events:
                path = "亲历" if k.role == "感知者" else "猜测" if k.stance == "存疑" else "转听"
                knowledge.add((k.event, person, path))
    fulfilled = {d.requirement for d in chain.duties if d.status == "fulfilled"}
    required = {}
    sources = {}
    for rule in book.要求落实表:
        n = rule.要求号
        if n in fulfilled or rule.止章 <= s.last_chapter:
            continue
        proof = opening.evidence(c, store, s, n, versions=sources)
        check(any(q.quote == rule.原句 for q in proof), "changed_requirement")
        required[n] = rule.model_dump()
    goals = dict(
        本卷问题=plan.proposal.本卷问题与各方选择.model_dump(),
        卷目标=v.交接,
        预期=plan.proposal.预期卷末.model_dump(),
        卷案=plan.graph.version,
        全书案=plan.book.graph.version,
        已核事项=[
            (d.chapter, d.requirement, d.status) for d in chain.duties if d.chapter >= v.首章
        ],
    )
    private = tuple([r.内容 for r in book.私有安排] + [r.命题 for r in plan.proposal.私有披露安排])
    return Document(
        s,
        rows[0]["task_id"],
        i,
        frames,
        pages,
        tuple(sorted(events.values(), key=lambda e: e.position)),
        frozenset(e.event for e in proj.unresolved),
        frozenset(e.event for e in proj.pending),
        frozenset(knowledge),
        goals,
        required,
        private,
    )


@dataclass(frozen=True, repr=False)
class Unit:
    doc: Document
    frames: tuple
    pages: tuple
    events: tuple
    revision: int
    seams: tuple
    groups: tuple = ()
    extra: tuple = ()

    @property
    def tail(self):
        return self.pages[-1]

    @property
    def mode(self):
        if self.groups:
            return "merge"
        return "main" if len(self.frames) == len(self.doc.frames) else "batch"


def part(doc, start, end, groups=(), extra=()):
    frames = doc.frames[start - doc.first : end - doc.first + 1]
    pages = tuple(q for q in doc.pages if start <= q.source.local_id <= end)
    check(pages and frames[0].chapter == start and frames[-1].chapter == end, "wrong_handoff_range")
    events = tuple(e for e in doc.events if start <= e.chapter <= end)
    rev = (
        doc.snapshot.memory
        if len(frames) == len(doc.frames)
        else max([frames[-1].memory, *[e.memory for e in events]])
    )
    seams = tuple(
        q
        for q in (
            next((q for q in reversed(doc.pages) if q.source.local_id == start - 1), None),
            next((q for q in doc.pages if q.source.local_id == end + 1), None),
        )
        if q
    )
    return Unit(doc, frames, pages, events, rev, seams, groups, extra)


def query(doc, look):
    subject, question = look
    return Case(
        doc.snapshot,
        doc.frames[-1].receipt,
        doc.root,
        (),
        (),
        doc.pages[-1:],
        doc.pages[:-1],
        subject,
        question,
        doc.frames[-1].moment or 0,
    )


def _quote(q):
    return dict(章号=q.source.local_id, 段号=q.spans[0].paragraph, 原句=q.quote)


def blocks(unit):
    d = unit.doc
    ref = RecordRef(d.snapshot.book_id, "卷末材料", d.volume, unit.revision)

    def material(slot, data):
        return Block(slot, canonical(data), ref, "private", cutoff=d.last)

    allowed = {n for g in unit.groups for n in g.ids}
    evidence = []
    ids = {e.event for e in unit.events}
    for e in unit.events:
        if unit.groups and e.event not in allowed:
            continue
        evidence.append(
            dict(
                事件号=e.event,
                核实状态="待辨"
                if e.event in d.uncertain
                else "未完"
                if e.event in d.pending
                else "已核",
                改订=e.memory,
                时点=e.moment,
                事项=e.row.item.model_dump(exclude={"引句"}),
                身份=[asdict(p) for p in e.parties],
                依据=[_quote(q) for q in e.row.citations],
            )
        )
    scope = protocol.coverage(unit)
    output = [
        material(
            "卷范围",
            dict(
                卷=d.volume,
                首章=d.first,
                末章=d.last,
                本组=scope.model_dump(),
                约束="全书章号逐章回填。本组责任外接缝只供参照。目标对照按预期阶段结果从1逐项交，尚未写明则依据为空。末场承接照录末段。各判断用已核事件号与同条依据原句，未完另列。按编号顺序保留用户待兑现项，私有设想照抄或留空。逐一列本组承诺，无据不销账。",
            ),
        ),
        material("章序", [(f.chapter, f.title, f.receipt) for f in unit.frames]),
        material("定稿", [_quote(q) for q in (unit.extra if unit.groups else unit.pages)]),
        material(
            "修订",
            dict(
                记忆=unit.revision,
                定稿=[(f.chapter, f.version.text.source.revision) for f in unit.frames],
            ),
        ),
        material("目标", d.goals),
        material(
            "证据",
            dict(
                事件=evidence,
                所知依据=sorted(k for k in d.known if k[0] in ids),
            ),
        ),
        material("末场", dict(末段=_quote(unit.tail), 相邻参考=[_quote(q) for q in unit.seams])),
        material("剩余责任", dict(待兑现=list(d.required.values()), 私有安排=d.private)),
    ]
    if unit.groups:
        output.append(material("分组证据", [g.answer.model_dump() for g in unit.groups]))
    return tuple(output)
