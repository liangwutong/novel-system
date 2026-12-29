"""D11. Only the chapter adoption transaction may mint a terminal permit."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.material.model import digest as check_digest
from novel.planning import bounds, scale, volume
from novel.planning.approval import PlanningSession
from novel.planning.book.materials import digest, read
from novel.planning.book.protocol import Review
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .evidence import fulfilled as fulfilled
from .evidence import position_of
from .protocol import BY_LABEL, CASES, Inputs, Plan, assess, basis, duties, review, trial


@dataclass(frozen=True)
class Turn:
    scope: dict
    ref: str
    value: object
    decision: dict


def history(c, s, p):
    turns = []
    for row in c.execute(
        """SELECT s.*, t.state,t.result_ref AS chosen, r.status
        FROM closing_steps s JOIN tasks t USING(book_id,parent,task_id)
        LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
        WHERE s.book_id=? AND s.parent=? AND s.result_ref IS NOT NULL ORDER BY step""",
        (s.book_id, p.task),
    ):
        scope = json.loads(row["scope"])
        check(
            row["step"] == len(turns) + 1
            and row["state"] == "done"
            and row["result_ref"] == row["chosen"]
            and row["status"] == "accepted"
            and scope["basis"] == basis(s, p),
            "stale_closing",
        )
        raw = json.loads(row["response"])
        result = json.loads(row["decision"])
        model = Review if turns else BY_LABEL.get(raw.get("决定"))
        check(model, "invalid_closing")
        check(digest(raw) == result["digest"], "changed_closing")
        turns.append(Turn(scope, row["result_ref"], model.model_validate(raw), result))
    return turns


def save(c, current, req, step, ref, value, result, _):
    changed = c.execute(
        """UPDATE closing_steps SET attempt=(
          SELECT attempt FROM dispatch_replies WHERE book_id=? AND task_id=? AND result_ref=? AND status='accepted'),
          result_ref=?,response=?,decision=? WHERE book_id=? AND task_id=? AND step=? AND result_ref IS NULL""",
        (
            req.book_id,
            req.task_id,
            ref,
            ref,
            canonical(value.model_dump()),
            canonical(result),
            req.book_id,
            req.task_id,
            step,
        ),
    )
    check(changed.rowcount == 1, "closing_step")
    return Change(current, (RecordRef(req.book_id, "收束轮", step, req.parent),))


def blocks(x, turns):
    p = x.position
    v = p.volume
    book = v.book
    s = x.snapshot
    a = x.archive
    source = RecordRef(s.book_id, "分卷计划", v.index, v.graph.version)

    def data(slot, obj):
        return Block(slot, canonical(obj), source, scope="private")

    rows = [r.model_dump() for r in book.proposal.要求落实表]
    for r in book.proposal.要求落实表:
        for quote in a.proof[r.要求号]:
            yield Block("委托" if turns else "结局要求", quote.quote, quote, scope="private")
    for quotes in x.fulfilled.values():
        for q in quotes:
            yield Block("前态" if turns else "现状", q.quote, q, scope="private")
    scene = v.proposal.真实起点.model_dump()
    facts = dict(
        依据=[dict(记录=asdict(r), 原句=[q.quote for q in a.proof[r.id]]) for r in a.plan.records],
        已知=[asdict(k) for k in a.plan.knowledge],
        待兑现要求=[
            r.要求号
            for r in book.proposal.要求落实表
            if r.行动 != "无" and r.要求号 not in x.fulfilled
        ],
        可选=v.proposal.本卷问题与各方选择.model_dump(),
    )
    if x.chain:
        chain = x.chain
        facts["开篇资料范围"] = "仅作历史依据。当前权属与位置按最新已核事件判断。"
        facts["上章锁据"] = chain.receipt
        facts["末场原句"] = [q.quote for q in chain.tail]
        facts["有效权属"] = [asdict(h) for h in chain.view.periods if h.valid(chain.day)]
        facts["位置"] = {k: asdict(v) for k, v in chain.view.positions.items()}
        facts["在途"] = {k: asdict(v) for k, v in chain.view.travel.items()}
        facts["实收要求"] = [
            dict(
                要求号=n,
                位置=position_of(qs[-1]),
                原句=qs[-1].quote,
                其他依据=[q.quote for q in qs[:-1]],
            )
            for n, qs in x.fulfilled.items()
        ]
        facts["已作约定"] = [(e.chapter, e.row.source.quote) for e in chain.agreements]
        facts["待续行动"] = [(e.chapter, e.row.source.quote) for e in chain.pending]
    facts["规模复核"] = scale.guidance(a.narrative, stage="终局核验", layout=book.layout)
    actions = [a.model_dump() for a in book.proposal.actions()]
    if turns:
        first = turns[0]
        yield data("范围", "收束")
        yield data("委托", rows)
        yield data(
            "意图",
            dict(
                方向=book.proposal.全书方向, 意图=[i.note.model_dump() for i in a.plan.intent.items]
            ),
        )
        yield data("前态", dict(起点=scene, 现状=facts, 章号=p.chapter))
        ref = RecordRef(s.book_id, "收束轮", 1, p.task)
        yield Block("候选", canonical(first.value.model_dump()), ref, scope="proposal")
        yield data(
            "修改边界",
            dict(
                按全书行动从一编号逐项核验=actions,
                按号核要求=rows,
                核验="同章前提必须可行，指明读者能见的选择与后果。对照委托和实收原句，拒绝将必要结果改述成留白。",
            ),
        )
        yield Block("依赖试算", canonical(first.decision["trial"]), ref, scope="proposal")
        return
    yield data(
        "结局要求",
        dict(
            方向=book.proposal.全书方向,
            落实表=rows,
            委托版=s.commission,
            限定="按号逐一回填，禁令行动填无。已有位置及已有原句须照录实收要求中的位置和原句，未实收均填无。已兑现处勿重演。",
        ),
    )
    yield data(
        "期限", dict(责任=[asdict(d) for d in v.duties], 已锁至=s.last_chapter, 全书行动=actions)
    )
    yield data(
        "承诺",
        dict(
            尚待证实=v.proposal.预期卷末.model_dump(),
            准备终章时逐结果原序照录=duties(p.actions),
            前提要求="终章须逐项列全本章有序行动的前提。引用结果时用卷内行动简称注明前置行动。核对当事人各自已知、约定与尚欠的选择。约定本身不能证明履行。",
        ),
    )
    yield data("现状", facts)
    yield data("末场", dict(已证起点=scene, 仍待写=[t.model_dump() for t in v.proposal.近期行动]))
    yield data(
        "余量",
        dict(
            本章=p.chapter,
            末章=book.layout.ends[-1],
            章位依据="委托指定总章数。不得擅自改变。"
            if a.spec.get("chapters")
            else "末章是计划位置，可以建议重排未锁段。",
            收束依据="先看必要结果、前提、人物去向及约定留白。不能以接近目标要求结局，也不可因尚短另开情节。",
            全书目标=book.layout.target,
        ),
    )
    yield data("披露", [x.model_dump() for x in v.proposal.私有披露安排])


@dataclass(frozen=True)
class Rearrangement:
    snapshot: object
    receipt: str
    start: int
    planned_end: int
    direction: str
    fixed: bool


def rearrangement(snapshot, position, turns, spec):
    """Only a saved decision may request a shift. It cannot grant a terminal permit."""
    if not turns or turns[-1].decision["next"] != "replan":
        return None
    return Rearrangement(
        snapshot,
        position.start_receipt,
        position.chapter,
        position.volume.book.layout.ends[-1],
        turns[-1].decision.get("shift", "调整前提"),
        bool(spec.get("chapters")),
    )


class Closing(PlanningSession):
    card, level, label = "F03", "closing", "收束"

    def _load(self):
        def load(c):
            s = graph.head(c, self.book)
            p = volume.next_chapter(c, s, s.last_chapter + 1)
            check(p.ending, "outside_closing")
            archive = read(c, self.book, self.store)
            chain = None
            if s.last_chapter:
                from novel.memory import continuity

                chain = continuity.read(c, self.store, s, receipt=p.start_receipt)
                check(
                    chain.last.chapter == s.last_chapter and not chain.last.terminal, "wrong_parent"
                )
            else:
                check(p.start_receipt == archive.plan.receipt, "locked_evidence_required")
            prior = fulfilled(c, self.store, s, p, chain=chain)
            return Inputs(s, p, archive, basis(s, p), chain, prior), history(c, s, p)

        return self.db.read(load)

    def status(self):
        _, turns = self._load()
        return turns[-1].decision["next"] if turns else "main"

    def rearrangement(self):
        x, turns = self._load()
        return rearrangement(x.snapshot, x.position, turns, x.archive.spec)

    def _job(self, task, scope, x, turns):
        return self._round(task, scope, x, turns, blocks(x, turns), Review if turns else CASES)

    def schedule(self):
        x, turns = self._load()
        if turns and turns[-1].decision["next"] != "review":
            return ()
        step = len(turns) + 1
        if self._lookup(step, required=False):
            return (step,)
        role = "P02" if turns else self.card
        task = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )
        scope = dict(
            basis=x.basis,
            mode="closing" if turns else "main",
            provider=self.receivers[role].provider,
        )
        if turns:
            scope.update(source=1, proposal=turns[0].ref)
        packet = self.gateway.prepare(self._job(task, scope, x, turns)).frozen.fingerprint

        def enqueue(c, current):
            graph.add(
                c,
                self.book,
                "planning",
                (graph.Task(task, "plan", current.snapshot_id, "收束", role, parent=x.parent),),
            )
            c.execute(
                "INSERT INTO closing_steps(book_id,parent,step,task_id,scope,packet) VALUES(?,?,?,?,?,?)",
                (self.book, x.parent, step, task, canonical(scope), packet),
            )
            return Change(
                current, (RecordRef(self.book, "收束轮", step, x.parent),), successors=(task,)
            )

        req = Request(
            self.book,
            "planning",
            x.parent,
            f"收束{x.parent}_{step}",
            x.snapshot,
            dict(packet=packet),
        )
        self.gateway.committer.apply(
            "closing_schedule",
            req,
            guard=self.service.guard(self._claim(x.parent), req),
            write=enqueue,
        )
        return (step,)

    def _lookup(self, step, *, required=True):
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.* FROM closing_steps s JOIN tasks t
          ON t.book_id=s.book_id AND t.task_id=s.parent JOIN book_head h ON h.book_id=t.book_id
          AND h.snapshot_id=t.snapshot_id WHERE s.book_id=? AND s.step=?""",
                (self.book, step),
            ).fetchone()
        )
        check(row or not required, "unknown_closing_step")
        return row

    def _prepare(self, row):
        x, turns = self._load()
        scope = json.loads(row["scope"])
        check(
            x.parent == row["parent"]
            and row["step"] == len(turns) + 1
            and x.basis == scope["basis"],
            "stale_closing",
        )
        return self._job(row["task_id"], scope, x, turns), scope, x, turns

    def execute(self, step):
        return self._execute(step, assess, save)


@dataclass(frozen=True)
class Approval:
    decision: str
    digest: str
    requirements: tuple[int, ...]
    duties: tuple[str, ...]
    chapter: int


def _approved(c, current, position):
    p = volume.next_chapter(c, current, position.chapter)
    check(
        p.ending and p.length == position.length and basis(current, p) == basis(current, position),
        "stale_closing",
    )
    turns = history(c, current, p)
    check(len(turns) == 2, "closing_review_required")
    plan, judge = turns
    check(
        isinstance(plan.value, Plan)
        and plan.decision["next"] == "review"
        and judge.scope["proposal"] == plan.ref
        and judge.decision["next"] == "P07"
        and review(p, judge.value) == "comparison",
        "closing_review_required",
    )
    problem = trial(current, p, plan.value, prepare=True, connection=c)
    check(plan.decision["trial"]["摘要"] == problem.fingerprint, "stale_trial")
    key = digest([basis(current, p), plan.ref, judge.ref, plan.decision, judge.decision])
    return p, Approval(plan.value.决定, key, p.requirements, duties(p.actions), p.chapter)


def approval(c, current, position):
    return _approved(c, current, position)[1]


@dataclass(frozen=True)
class Chapter:
    digest: str
    review: str
    trial: str
    requirements: tuple[int, ...]
    duties: tuple[str, ...]
    words: bounds.Interval


@dataclass(frozen=True)
class Permit:
    digest: str
    chapter: int
    volume: int
    version: int
    closing: str
    start_receipt: str
    requirements: tuple[int, ...]
    duties: tuple[str, ...]


def _permit(key, b):
    return Permit(
        key,
        b["chapter"],
        b["volume"],
        b["version"],
        b["closing"],
        b["start_receipt"],
        tuple(b["plan"]["requirements"]),
        tuple(b["plan"]["duties"]),
    )


def issue(c, current, after, position, version, confirmed):
    p, result = _approved(c, current, position)
    check(
        result.decision == "准备终章"
        and after == replace(current, snapshot_id=f"chapter{version}", plan=current.plan + 1),
        "not_terminal",
    )
    plan = confirmed(c, current, after, version)
    check(
        isinstance(plan, Chapter)
        and plan.requirements == result.requirements
        and plan.duties == result.duties,
        "unapproved_chapter",
    )
    for item in (plan.digest, plan.review, plan.trial):
        check_digest(item)
    # D12 may revise the forecast. Its signed plan must not rewrite the original estimate.
    check(isinstance(plan.words, bounds.Interval), "invalid_forecast")
    binding = dict(
        snapshot=asdict(after),
        parent=asdict(current),
        chapter=p.chapter,
        start_receipt=p.start_receipt,
        volume=p.volume.graph.version,
        version=version,
        closing=result.digest,
        plan=asdict(plan),
    )
    if plan.words != p.length:
        binding["original_forecast"] = asdict(p.length)
    key = digest(binding)
    row = c.execute(
        "SELECT digest,state FROM terminal_permits WHERE book_id=? AND (snapshot_id=? OR state='active')",
        (current.book_id, after.snapshot_id),
    ).fetchone()
    if row:
        check(row["digest"] == key and row["state"] == "active", "different_permit")
    else:
        c.execute(
            "INSERT INTO terminal_permits VALUES(?,?,?,?,?,'active')",
            (current.book_id, key, p.chapter, after.snapshot_id, canonical(binding)),
        )
    return _permit(key, binding)


def active(c, snapshot, key):
    row = c.execute(
        "SELECT binding FROM terminal_permits WHERE book_id=? AND digest=? AND snapshot_id=? AND state='active'",
        (snapshot.book_id, key, snapshot.snapshot_id),
    ).fetchone()
    check(row and graph.head(c, snapshot.book_id) == snapshot, "inactive_permit")
    b = json.loads(row[0])
    check(digest(b) == key and b["snapshot"] == asdict(snapshot), "stale_permit")
    return _permit(key, b)


def revoke(c, snapshot, key):
    permit = active(c, snapshot, key)
    # Invalidate pending work at the source, including leases acquired before this change.
    # Never touch earlier chapters, completed tasks or the accounting journal.
    c.execute(
        """UPDATE tasks SET state='stale',reason='terminal_revoked'
        WHERE book_id=? AND snapshot_id=? AND chapter=?
        AND acceptance IN ('P08','W01','W03','W04','V04','V01','V02','C08','F04') AND state NOT IN ('done','stale')""",
        (snapshot.book_id, snapshot.snapshot_id, permit.chapter),
    )
    c.execute(
        "UPDATE terminal_permits SET state='revoked' WHERE book_id=? AND digest=?",
        (snapshot.book_id, key),
    )
