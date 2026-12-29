"""Resolve a sealed F02 at the unchanged memory revision and continue the same book graph."""

from dataclasses import asdict, dataclass

from novel.core.material.model import check
from novel.memory import continuity
from novel.planning import impact
from novel.planning.book.protocol import project
from novel.planning.handoff import ledger


@dataclass(frozen=True, repr=False)
class Transition:
    parent: int
    receipt: str
    index: int
    tail: str
    status: dict
    chain: object
    report: impact.Report

    @property
    def start(self):
        return dict(
            来源="交接", 收据=self.receipt, 依据记录=[self.chain.last.chapter], 依据原句=[self.tail]
        )

    def check_first(self, inputs, p, g):
        """A new proposal cannot revive a superseded position or possession."""
        check(p.近期行动 and p.近期行动[0].章号 == inputs.window[0], "wrong_window")
        for m in p.近期行动[0].承接:
            check(m.责任号 in inputs.required, "unknown_duty")
            d = inputs.required[m.责任号]
            if d.kind == "承接":
                self.report.require(inputs.book.graph, d.action)
        first = {a.行动.简称 for a in p.近期行动[0].有序行动}
        for k, targets in g.by_record.items():
            if type(k) is not int or not any(g.actions[i].行动.简称 in first for i in targets):
                continue
            r = inputs.opening.records[k]
            if r.kind in ("要求", "禁令", "承诺"):
                continue
            check(r.state == "已核" and not r.replaced_by, "unverified_record")
            if r.action == "持有":
                check(
                    r.target and r.subject and self.chain.holding(r.target, r.subject) == r,
                    "changed_holder",
                )
            elif r.action == "位于":
                actor = f"实体{r.subject}"
                place = self.chain.view.positions.get(actor)
                check(
                    r.subject
                    and actor not in self.chain.view.travel
                    and (not place or place.target == f"实体{r.target}"),
                    "changed_location",
                )


def remaining(proposal, g, spec, s, proof, receipt):
    check(
        proof["counter"] == "正文1" and proof["plan"] == g.version,
        "history_needs_recheck",
    )
    actual = tuple(map(tuple, proof["actual"]))
    done = dict(actual)
    base = project(
        proposal,
        g,
        spec,
        prepare=False,
        snapshot=s,
        locked=proof["words"][: s.last_chapter],
        actual=actual,
        absent=tuple(i for i in g.actions if i not in done),
        last_receipt=receipt,
    )
    check(base.status == "可行", "global_replan_required")
    return base


def resume(c, store, s, upper, archive, receipt):
    state = ledger.state(c, store, s)
    req = ledger.request(state)
    row = c.execute(
        """SELECT t.task_id,r.input_sha256 FROM receipts r JOIN successors z USING(book_id,receipt_id)
        JOIN tasks t ON t.book_id=z.book_id AND t.task_id=z.task_id
        WHERE r.book_id=? AND r.operation='handoff' AND r.task_id=? AND r.actual=?
         AND CAST(r.receipt_id AS TEXT)=? AND t.chapter=? AND t.acceptance='P03'""",
        (s.book_id, state.doc.root, s.snapshot_id, receipt, s.last_chapter + 1),
    ).fetchone()
    check(row and row[1] == req.fingerprint, "wrong_handoff")
    chain = continuity.read(c, store, s, receipt=state.doc.frames[-1].receipt)
    report = impact.read(c, store, s, chain.receipt, chain=chain)
    check(not report.stopped and not report.overdue, "locked_deadline_missed")
    check(not report.referrals and not report.warnings, "evidence_review_required")
    check(not report.failed, "replan_required")
    view = chain.view
    status = dict(
        已核交接=state.final.answer.model_dump(),
        已核要求=state.doc.goals["已核事项"],
        持续权属=[asdict(x) for x in view.periods if x.valid(chain.day)],
        位置={p: asdict(x) for p, x in view.positions.items()},
        在途={p: asdict(x) for p, x in view.travel.items()},
        未完行动=[(e.chapter, e.event, e.row.source.quote) for e in chain.pending],
        后续前提=[
            (i, v.status)
            for (version, i), v in report.actions.items()
            if version == upper.graph.version
        ],
        范围="开篇仅供回看。未证结果、私有安排和人物猜测不可当作事实。以交接收据和末场原句为本卷起点，章号沿用全书。",
    )
    base = remaining(
        upper.proposal,
        upper.graph,
        archive.spec,
        s,
        chain.last.request.payload["proof"],
        chain.receipt,
    )
    return Transition(
        row[0], receipt, state.doc.volume + 1, state.final.quotes[0].quote, status, chain, report
    ), base
