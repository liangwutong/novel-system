"""Receipt-bound fill-only P03 request. The merge is private pending fresh approval."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import Domain, RecordRef, Source, Versions
from novel.core.material.model import check
from novel.planning import actions
from novel.planning.actions.terms import INHERITANCE
from novel.planning.book.materials import digest
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.sqlite.sources import load
from novel.workflow import graph

from .constraints import _honor, _sequence
from .ledger import Adopted, results
from .protocol import Proposal, bindings, window


@dataclass(frozen=True)
class Slide:
    snapshot: Versions
    previous: Adopted
    receipt: str
    source: Source
    parent: int | None
    window: tuple
    keep: tuple
    missing: tuple
    required: dict
    basis: str
    last: object = None
    settled: tuple = ()
    pace: dict | None = None
    appeared: tuple = ()

    def identities(self):
        if not self.appeared:
            return {}
        return dict(
            已登场身份=self.appeared,
            身份说明="沿用原规划键。只核对所列事件的实际角色，不由身份推定持有、知情或其他行动已完成。",
        )

    def merge(self, answer):
        old = self.previous.proposal
        check(tuple(x.章号 for x in answer.近期行动) == self.missing, "not_a_gap")
        check(
            answer.本卷问题与各方选择 == old.本卷问题与各方选择
            and answer.私有披露安排 == old.私有披露安排
            and answer.预期卷末 == old.预期卷末,
            "changed_fixed_plan",
        )
        start = answer.真实起点
        check(
            start.来源 == "末场"
            and start.收据 == self.receipt
            and start.依据记录 == [self.snapshot.last_chapter]
            and self.last is not None
            and start.依据原句 == [self.last.quote],
            "wrong_start",
        )
        untouched = [r for r in old.远期条件 if r.最迟核对章 > self.window[-1]]
        check(answer.远期条件 == untouched, "changed_reservation")
        parts = sorted([*self.keep, *answer.近期行动], key=lambda x: x.章号)
        return answer.model_copy(update={"近期行动": parts})


@dataclass(frozen=True)
class Filled:
    proposal: Proposal
    receipt: str
    basis: str
    ref: str
    parent: int
    pending: tuple


def roll(c, snapshot, receipt, *, invalidated=()):
    b = snapshot.book_id
    n = snapshot.last_chapter
    row = c.execute(
        """SELECT ch.*,s.last_chapter,s.plan FROM chapters ch
       JOIN receipts r USING(book_id,receipt_id)
       JOIN book_snapshots s ON s.book_id=ch.book_id AND s.snapshot_id=r.actual
       WHERE ch.book_id=? AND ch.chapter_no=? AND r.operation='lock'""",
        (b, n),
    ).fetchone()
    check(
        n
        and graph.head(c, b) == snapshot
        and row
        and row["last_chapter"] == n
        and str(row["receipt_id"]) == receipt,
        "wrong_lock",
    )
    old = results(c, snapshot)
    v = old.book.proposal.分卷草案[old.index - 1]
    check(n < v.末章, "actual_handoff_required")
    check(n in old.window and old.graph.snapshot.plan < row["plan"], "stale_volume")
    slots = window(v.首章, v.末章, n)
    check(
        all(type(i) is int and i in slots and i in old.window for i in invalidated),
        "bad_invalidation",
    )
    keep = tuple(
        ch for ch in old.proposal.近期行动 if ch.章号 in slots and ch.章号 not in invalidated
    )
    missing = tuple(i for i in slots if i not in {x.章号 for x in keep})
    earlier = {m.责任号 for x in old.proposal.近期行动 if x.章号 <= n for m in x.承接}
    required = {d.id: d for d in old.duties if d.id not in earlier}
    roots = c.execute(
        """SELECT t.task_id FROM tasks t JOIN successors s USING(book_id,task_id)
         WHERE t.book_id=? AND (s.receipt_id=? OR EXISTS (
           SELECT 1 FROM chapter_impacts i JOIN receipts r USING(book_id,operation,request_id)
           WHERE i.book_id=t.book_id AND i.root=t.task_id AND r.receipt_id=s.receipt_id
           AND r.actual=t.snapshot_id AND i.version=? AND i.role='P03.rolling'
         )) AND t.snapshot_id=? AND t.run_id='planning'
         AND t.kind='plan' AND t.acceptance='P03.rolling' AND t.chapter=?""",
        (b, row["receipt_id"], old.graph.version, snapshot.snapshot_id, n + 1),
    ).fetchall()
    check(len(roots) <= 1, "ambiguous_roll")
    source = Source(Domain.FINAL, b, row["local_id"], row["revision"])
    basis = digest(
        [asdict(snapshot), receipt, old.receipt, old.graph.digest, slots, missing, sorted(earlier)]
    )
    return Slide(
        snapshot,
        old,
        receipt,
        source,
        roots[0][0] if roots else None,
        slots,
        keep,
        missing,
        required,
        basis,
    )


def _carry(cue, action):
    pending = cue.remaining(action)
    if pending.前提 or not action.前提:
        return pending
    # A fully witnessed branch has discharged all alternatives. Citations
    # exclusive to an unused branch must not become unconditional requirements.
    optional = {
        term.引用 for group in action.前提 for term in group if term.引用.startswith("记录")
    }
    basis = [ref for ref in action.依据 if ref not in optional]
    return pending.model_copy(update={"依据": basis or ["拟议"]})


def load_slide(c, snapshot, receipt, store, invalidated):
    state = roll(c, snapshot, receipt, invalidated=invalidated)
    if not state.missing:
        return state
    check(
        state.parent and graph.valid(c, graph.current(c, snapshot.book_id, state.parent)),
        "missing_roll_root",
    )
    version = load(c, store, state.source)
    tail = next((p for p in reversed(version.paragraphs) if p.end > p.start), None)
    check(tail, "empty_last_scene")
    quote = version.excerpt(tail.number, 0, tail.number, tail.end - tail.start)
    prior = c.execute(
        "SELECT start FROM chapter_impacts WHERE book_id=? AND root=? AND role='P03.rolling'",
        (snapshot.book_id, state.parent),
    ).fetchone()
    recorded = json.loads(prior[0]) if prior else {}
    if pace := recorded.get("pace"):
        state = replace(state, pace=pace, basis=digest([state.basis, pace]))
    if appeared := recorded.get("appeared"):
        state = replace(state, appeared=tuple(appeared), basis=digest([state.basis, appeared]))
    if (
        state.keep
        and any(
            t.引用.startswith("结果:")
            for a in state.keep[0].有序行动
            for route in a.前提
            for t in route
        )
        and prior
    ):
        from novel.planning.chapter import continuation

        cue = continuation.read(c, store, snapshot, receipt)
        if continuation.attained(cue, state):
            first = state.keep[0]
            check(first.章号 == snapshot.last_chapter + 1, "wrong_direct_origin")
            updated = first.model_copy(
                update={"有序行动": [_carry(cue, a) for a in first.有序行动]}
            )
            settled = (receipt, tuple(o.summary() for o in cue.proved))
            state = replace(
                state,
                keep=(updated, *state.keep[1:]),
                settled=settled,
                basis=digest([state.basis, settled]),
            )
    return replace(state, last=quote, basis=digest([state.basis, quote.sha256]))


ROLLING_NOTE = "仍交分卷六栏。仅“近期行动”按“仅补”章序交缺位行动及承接，勿重交保留章。真实起点来源填末场，照录收据、依据记录与所给定稿末段。三项固定栏原样返回。远期条件只保留最迟核对章晚于本窗口末章者，保持原序原值。进入窗口的责任逐项核已有承接，只补缺项，准备不算兑现。"


def blocks(inputs):
    old = inputs.previous
    fixed = old.proposal.model_dump(exclude={"真实起点", "近期行动", "远期条件"})
    ref = RecordRef(inputs.snapshot.book_id, "分卷计划", old.index, old.graph.version)

    def data(key, text):
        return Block(key, canonical(text), ref, scope="private")

    yield data(
        "范围",
        dict(
            模式="滚动补位",
            卷=old.index,
            窗口=inputs.window,
            仅补=inputs.missing,
            限制=ROLLING_NOTE + INHERITANCE,
        ),
    )
    yield data(
        "全书计划",
        dict(
            方向=old.book.proposal.全书方向,
            全书版本=old.book.graph.version,
            相关行动={
                str(d.action): old.book.graph.actions[d.action].model_dump()
                for d in inputs.required.values()
            },
        ),
    )
    yield data(
        "开篇或交接",
        dict(
            来源="末场",
            收据=inputs.receipt,
            依据记录=[inputs.snapshot.last_chapter],
            依据原句="只回引下列定稿末段，未见的进展不可推断。",
        ),
    )
    yield Block("开篇或交接", inputs.last.quote, inputs.last, scope="private")
    yield data(
        "关系与所知", dict(记忆修订=inputs.snapshot.memory, 固定栏=fixed, **inputs.identities())
    )
    yield data(
        "期限",
        dict(
            待安排=[asdict(x) for x in inputs.required.values()],
            远期条件=[x.model_dump() for x in old.proposal.远期条件],
        ),
    )
    if inputs.pace:
        yield data("篇幅", dict(进度=inputs.pace, 范围="按内容需要调整缺位的详略，不改已核安排。"))
    yield data(
        "篇幅",
        dict(
            全篇预计=old.book.layout.target,
            本卷经历=old.book.proposal.分卷草案[old.index - 1].经历,
            提示="观察本卷人物选择和实际后果，按发展需要组织后续。",
        ),
    )
    yield data(
        "保留项",
        dict(
            不可重写=[x.model_dump() for x in inputs.keep],
            上章实证前提=inputs.settled,
            边界="前章实收只以上述引句为准，不把规划中的结果视为完成。",
        ),
    )


def assess(c, inputs, scope, value, store):
    from novel.planning.book.ledger import summary

    from .constraints import trial
    from .materials import recent

    merged = inputs.merge(value)
    upper = inputs.previous.book
    actions_in_window = merged.actions()
    g = actions.build(
        c,
        inputs.snapshot,
        scope["version"],
        actions_in_window,
        parents=(upper.graph.version,),
        near=range(1, len(actions_in_window) + 1),
    )
    decision = dict(digest=digest(value.model_dump()), merged=digest(merged.model_dump()))
    if c.execute(
        "SELECT 1 FROM chapter_impacts WHERE book_id=? AND root=?",
        (inputs.snapshot.book_id, inputs.parent),
    ).fetchone():
        outcome = trial(recent(c, inputs, store), merged, g)
        action = {"可行": "review", "无解": "infeasible", "待算": "pending"}[outcome.status]
        return dict(
            decision,
            proposal=merged.model_dump(),
            trial=summary(outcome),
            next=action,
            coupled=outcome.problem.coupled,
        ), g
    # Standalone gap inspection has no verified impact or adoption authority.
    assigned = bindings(merged, inputs.required, inputs.window)
    names = {a.行动.简称: i for i, a in g.actions.items()}
    where = {
        names[a.行动.简称]: (ch.章号, j)
        for ch in merged.近期行动
        for j, a in enumerate(ch.有序行动)
    }
    needs = _sequence(g, where)
    records = {r.id: r for r in upper.graph.memory.records}
    carried = {}
    for n, (_, label) in assigned.items():
        d = inputs.required[n]
        if label:
            local = g.actions[names[label]]
            if d.kind == "准备":
                check(all(f"要求{r}" not in local.依据 for r in d.requirements), "prep_as_delivery")
            else:
                _honor(upper.graph, d.action, local, upper.proposal.要求落实表, records)
                carried[d.action] = names[label]
    for i, a in g.actions.items():
        for proof in a.依据:
            if proof.startswith("上案:"):
                check(carried.get(int(proof.split(":")[2])) == i, "unassigned_parent_item")
    return dict(decision, next="review", coupled=needs), None
