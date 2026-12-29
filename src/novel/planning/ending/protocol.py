"""F03's five disjoint outputs and the check against the actual adopted window."""

from dataclasses import asdict, dataclass, field
from typing import Literal, get_args

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.planning import bounds
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.planning.book.protocol import check_review
from novel.planning.joint import bridge

from .evidence import anchors, marker, position_of


class Result(StrictModel):
    要求号: Number
    原句: Text
    行动: Text
    结果项: int = Field(ge=0)
    最早章: int = Field(ge=0, description="无更窄限制时沿用原区间，0 表示开放。")
    最晚章: int = Field(ge=0)
    已有位置: Text
    已有原句: Text


class Premise(StrictModel):
    行动: Text
    前置行动: Text = Field(description="按卷内简称。同章须可按先后完成。已证用无。")
    依据记录: int = Field(ge=0, description="已证的现状用记录号，待写用0。")
    原句: Text
    能同章: bool


class Plan(StrictModel):
    必要结果: list[Result]
    依据: Text
    终章责任: list[Text]
    必要前提: list[Premise]
    可留白处: list[Text]


class Continue(Plan):
    决定: Literal["继续普通章"]


class Close(Plan):
    决定: Literal["进入收束"]


class Terminal(Plan):
    决定: Literal["准备终章"]


class Breach(Plan):
    决定: Literal["硬期限已无法兑现"]
    违约原话: Text
    锁定章位: Number


class Missing(StrictModel):
    决定: Literal["缺材料"]
    未知项: list[Text]
    待核范围: list[Number]


CASES = (Continue, Close, Terminal, Breach, Missing)
BY_LABEL = {get_args(m.model_fields["决定"].annotation)[0]: m for m in CASES}


@dataclass(frozen=True)
class Inputs:
    snapshot: object
    position: object
    archive: object
    basis: str
    chain: object | None = None
    fulfilled: dict = field(default_factory=dict)

    @property
    def parent(self):
        return self.position.task


def basis(s, p):
    v = p.volume
    return digest(
        [
            asdict(s),
            p.task,
            p.start_receipt,
            v.receipt,
            v.book.digest,
            v.graph.digest,
            v.book.graph.digest,
            v.proposal.model_dump(),
            asdict(v.book.layout),
            [asdict(d) for d in v.duties],
        ]
    )


def duties(actions):
    return tuple(a.行动.简称 + "｜" + r.完成标准 for a in actions for r in a.预期结果)


def ordered(p, needs, archive, chain=None):
    sequence = {
        a.行动.简称: (x.章号, n)
        for x in p.volume.proposal.近期行动
        for n, a in enumerate(x.有序行动)
    }
    for item in needs:
        check(item.行动 in sequence, "unknown_destination")
        if item.依据记录:
            r = archive.records.get(item.依据记录)
            check(
                r
                and r.state == "已核"
                and r.kind not in ("要求", "禁令", "说法", "认知", "承诺")
                and r.chapter in (None, 0, p.chapter)
                and (r.story in ("未说明", "开篇前", "开篇", "开场") or r.day in (0, 1))
                and item.前置行动 == "无"
                and item.原句 in {q.quote for q in archive.proof[r.id]},
                "unproved_premise",
            )
            if chain and r.action in ("持有", "所有"):
                check(
                    r.subject
                    and r.target
                    and chain.holding(r.target, r.subject, right=r.action) == r,
                    "changed_holder",
                )
            if chain and r.action == "位于":
                actor = f"实体{r.subject}"
                loc = chain.view.positions.get(actor)
                check(
                    r.subject
                    and actor not in chain.view.travel
                    and (not loc or loc.target == f"实体{r.target}"),
                    "changed_location",
                )
        else:
            before = sequence.get(item.前置行动)
            after = sequence[item.行动]
            check(
                item.原句 == "无"
                and before
                and before < after
                and (item.能同章 or before[0] < after[0]),
                "missing_precursor",
            )


def prerequisites(p, needs):
    from novel.planning.actions.routes import choose

    g = p.volume.graph
    links = {(x.行动, x.依据记录 or x.前置行动) for x in needs}
    current = {a.行动.简称 for a in p.actions}
    for i, a in g.actions.items():
        if a.行动.简称 not in current:
            continue
        routes = g.routes[i]
        if not routes:
            continue

        def listed(link, a=a):
            src = link.source
            if type(src) is not int:
                if src.version != g.version:
                    return False
                src = g.actions[src.action].行动.简称
            return link.condition == "无" and (a.行动.简称, src) in links

        check(choose(routes, listed), "missing_precursor")


def _results(book, proposal):
    rows = {r.要求号: r for r in book.proposal.要求落实表}
    items = {r.要求号: r for r in proposal.必要结果}
    check(items.keys() == rows.keys() and len(items) == len(proposal.必要结果), "missing_result")
    for n, r in rows.items():
        x = items[n]
        check((x.原句, x.行动, x.结果项) == (r.原句, r.行动, r.结果项), "changed_result")
        lo, hi = x.最早章 or r.起章, x.最晚章 or r.止章
        check(r.起章 <= lo <= hi <= r.止章, "wrong_window")
        yield x, lo, hi


def trial(s, p, proposal, *, prepare=False, connection=None):
    if isinstance(proposal, Terminal):
        prerequisites(p, proposal.必要前提)
    v = p.volume
    upper = v.book
    g = upper.graph
    locked = actual = absent = ()
    if s.last_chapter:
        from novel.commit.preflight import locked_prefix

        check(connection is not None, "locked_evidence_required")
        locked, actual = locked_prefix(connection, s, upper, p.start_receipt)
        absent = tuple(i for i in g.actions if i not in dict(actual))
    history = anchors(connection, s)
    spans = [
        bounds.Span(d.action, 0, d.low, d.high, "已核卷案") for d in v.duties if d.kind == "承接"
    ]
    numbers = {a.行动.简称: i for i, a in g.actions.items()}
    placements = []
    done = dict(actual)
    remaining = set()
    for x, lo, hi in _results(upper, proposal):
        if x.行动 == "无":
            continue
        i = numbers[x.行动]
        if i not in done:
            remaining.add(x.要求号)
        else:
            check(lo <= done[i] <= hi, "wrong_delivery_window")
            check(marker(x, g.version, i, done[i]) in history, "changed_delivery_links")
        spans.append(bounds.Span(i, 0, lo, hi, "收束落实", x.要求号))
        placements.append((x.要求号, i))
    if isinstance(proposal, Terminal):
        check(
            p.chapter == upper.layout.ends[-1]
            and not v.proposal.远期条件
            and set(p.requirements) == remaining
            and tuple(proposal.终章责任) == duties(p.actions)
            and proposal.终章责任,
            "unfinished_book",
        )
    else:
        check(p.chapter < upper.layout.ends[-1], "no_ordinary_slot")
    compute = bounds.prepare if prepare else bridge.solve
    return compute(
        g,
        upper.layout,
        snapshot=s,
        scope="收束",
        placements=placements,
        spans=spans,
        last_receipt=p.start_receipt,
        locked=locked,
        actual=actual,
        absent=absent,
    )


@dataclass(frozen=True)
class ReviewPlan:
    upper: object
    未决项: tuple = ()

    @property
    def 要求落实表(self):
        return self.upper.要求落实表

    def actions(self):
        return self.upper.actions()


def review(p, value):
    check(value.处理范围.适用范围 == "收束", "wrong_review_scope")
    records = {r.id: r for r in p.volume.book.graph.memory.records}
    return check_review(ReviewPlan(p.volume.book.proposal), value, records)


def claims(inputs, value):
    book = inputs.position.volume.book
    names = {a.行动.简称: i for i, a in book.graph.actions.items()}
    actual = dict(inputs.chain.last.request.payload["proof"]["actual"]) if inputs.chain else {}
    for item, _, _ in _results(book, value):
        quotes = inputs.fulfilled.get(item.要求号)
        expected = (position_of(quotes[-1]), quotes[-1].quote) if quotes else ("无", "无")
        check((item.已有位置, item.已有原句) == expected, "invented_delivery")
        hard = {item.原句.strip("。！？")}
        if item.行动 != "无":
            index = names[item.行动]
            check((index in actual) == bool(quotes), "missing_delivery_proof")
            hard.add(book.graph.actions[index].预期结果[item.结果项 - 1].完成标准.strip("。！？"))
        # Semantic paraphrases still require the independent P02 review.
        check(not any(gap.strip("。！？") in hard for gap in value.可留白处), "waived_result")


def assess(c, inputs, turns, scope, value):
    p = inputs.position
    result = dict(digest=digest(value.model_dump()))
    if scope["mode"] == "closing":
        check(turns[0].ref == scope["proposal"], "changed_closing")
        action = review(p, value)
        action = "P07" if action == "comparison" else action
    elif isinstance(value, Missing):
        check(
            value.未知项
            and value.待核范围
            and set(value.待核范围) <= inputs.archive.records.keys(),
            "invalid_reread",
        )
        action = "read"
    elif isinstance(value, Breach):
        from novel.planning.impact import search

        due = [
            x
            for x in p.volume.book.proposal.要求落实表
            if x.要求号 not in inputs.fulfilled
            and x.行动 != "无"
            and x.原句 == value.违约原话
            and x.止章 == value.锁定章位 <= inputs.snapshot.last_chapter
        ]
        check(len(due) == 1 and inputs.chain, "no_locked_deadline")
        item = due[0]
        proof = next((q for q in inputs.archive.proof[item.要求号] if q.quote == item.原句), None)
        check(proof, "no_locked_deadline")
        # A proposal's latest slot alone cannot establish nonperformance.
        report = search.scan(
            c,
            inputs.snapshot,
            inputs.chain,
            p.start_receipt,
            first=item.起章,
            last=item.止章,
            requirement=proof,
            allowed=search.ranges(inputs.chain, item.起章, item.止章),
        )
        action = "conflict" if report.status == "未写明" else "read"
    else:
        claims(inputs, value)
        ordered(p, value.必要前提, inputs.archive, inputs.chain)
        last = p.volume.book.layout.ends[-1]
        if (
            isinstance(value, Terminal)
            and p.chapter < last
            and not inputs.archive.spec.get("chapters")
        ):
            return dict(result, next="replan", shift="提前"), None
        if not isinstance(value, Terminal) and p.chapter == last:
            return dict(result, next="replan", shift="推迟"), None
        outcome = trial(inputs.snapshot, p, value, connection=c)
        result["trial"] = summary(outcome)
        action = {"可行": "review", "待算": "pending", "无解": "replan"}[outcome.status]
    return dict(result, next=action), None
