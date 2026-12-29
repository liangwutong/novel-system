"""Read the selected F04 response and bind it to one immutable terminal proposal."""

from dataclasses import dataclass, replace
from sqlite3 import Row

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.planning import chapter
from novel.prompts import RoundKey
from novel.verify import review, titles
from novel.writing.draft.handoff import Candidate

from . import judgment, materials, protocol


@dataclass(frozen=True, repr=False)
class Verdict:
    receipt: int
    digest: str
    status: str
    candidate: Candidate
    ordinary: str
    overlap: str
    title: str
    permit: str
    decision: protocol.Report
    responsibilities: tuple[int, ...] = ()
    hard_targets: tuple[str, ...] = ()

    @property
    def passed(self):
        return self.status == "passed"


@dataclass(frozen=True, repr=False)
class Inspection:
    packet: materials.Packet
    basis: str
    ordinary: str
    overlap: str
    title: str
    row: Row | None = None
    verdict: Verdict | None = None
    repeated: bool = False

    @property
    def candidate(self):
        return self.packet.aggregate.candidate

    def seal(self, snapshot):
        return _seal(
            snapshot,
            self.row["seal"],
            self.verdict.digest,
            self.verdict.status,
            self.candidate.branch,
        )

    def select(self, c, snapshot):
        r = self.row
        if not r or r["state"] != "done":
            check(not r or (r["state"] != "stale" and not r["decision"]), "stale_terminal")
            return self
        value, digest = _answer(c, snapshot, r)
        status = judgment.assess(self.packet, value)
        detail = judgment.correction(self.packet, value) if status == "revision" else ((), ())
        result = Verdict(
            0,
            digest,
            status,
            self.candidate,
            self.ordinary,
            self.overlap,
            self.title,
            self.packet.permit.digest,
            value,
            *detail,
        )
        stage = replace(self, verdict=result)
        if not r["decision"]:
            check(r["sealed"] != "done", "missing_terminal")
            return stage
        req = stage.seal(snapshot)
        receipt = c.execute(
            """SELECT receipt_id,input_sha256 FROM receipts
                  WHERE book_id=? AND operation='terminal_review' AND request_id=? AND task_id=?
                  AND expected=? AND actual=?""",
            (
                snapshot.book_id,
                req.request_id,
                req.task_id,
                snapshot.snapshot_id,
                snapshot.snapshot_id,
            ),
        ).fetchone()
        check(
            receipt
            and receipt["input_sha256"] == req.fingerprint
            and r["sealed"] == "done"
            and r["result"] == r["digest"] == digest
            and r["decision"] == status,
            "changed_terminal",
        )
        return replace(stage, verdict=replace(result, receipt=receipt["receipt_id"]))


def inspect(c, run):
    s, b, draft = run.snapshot, run.book, run.report.candidate
    item = review.results(c, run.store, s, draft.parent)
    check(
        item.passed
        and item.aggregate.candidate == draft
        and item.aggregate.digest == run.report.extract,
        "ordinary_not_passed",
    )
    check(run.comparison.fence(c, run.report), "stale_comparison")
    head = run.title
    check(
        titles.confirm(c, s, head)
        and head.kind == "chapter"
        and head.number == draft.chapter
        and head.candidate == draft.version.text.sha256,
        "changed_terminal_title",
    )
    plan = chapter.results(c, s)
    check(plan.task == draft.parent and plan.permit, "wrong_terminal_plan")
    if plan.pending:
        from novel.writing.resolution import require_decided

        require_decided(
            c, s, plan, draft.manifest["original"], draft.manifest["calls"][0]["packet"]
        )
    packet = materials.prepare(c, run.store, s, plan, None, item.aggregate)
    permit = packet.permit
    basis = fingerprint(
        [
            s.snapshot_id,
            plan.receipt,
            permit.digest,
            draft.manifest,
            item.receipt,
            item.digest,
            run.report.digest,
            head.digest,
        ]
    )
    if s.last_chapter:
        basis = fingerprint(
            [
                basis,
                [
                    (n, old.receipt, [packet.origins[k].sha256 for k in old.labels])
                    for n, r in packet.requirements.items()
                    if (old := r.prior)
                ],
            ]
        )
    state = Inspection(packet, basis, item.digest, run.report.digest, head.digest)
    rows = c.execute(
        """SELECT r.*,t.state,t.result_ref,t.resume_when,
                             v.task_id AS seal,v.state AS sealed,v.result_ref AS result
             FROM terminal_reviews r JOIN tasks t USING(book_id,task_id)
             JOIN dependencies a ON a.book_id=t.book_id AND a.prerequisite=t.task_id
             JOIN tasks v ON v.book_id=a.book_id AND v.task_id=a.task_id AND v.acceptance='F04'
             WHERE r.book_id=? AND r.writer=? AND r.permit=? ORDER BY r.task_id""",
        (b, draft.writer, permit.digest),
    )
    for index, row in enumerate(rows):
        if index:
            previous = state.verdict
            check(
                index == 1 and previous and previous.receipt and previous.status == "evidence",
                "unexpected_terminal",
            )
            state = focused(state)
        check(row["basis"] == state.basis, "changed_terminal_basis")
        state = replace(state, row=row).select(c, s)
    return state


def focused(state):
    verdict = state.verdict
    numbers = verdict.decision.待核范围
    packet = materials.focused(state.packet, numbers)
    return replace(
        state,
        packet=packet,
        repeated=True,
        basis=fingerprint([state.basis, verdict.digest, numbers]),
        row=None,
        verdict=None,
    )


def _answer(c, snapshot, row):
    content = journal.selected(
        c, snapshot.book_id, row["task_id"], row["result_ref"], RoundKey("F04")
    )
    value = protocol.parse(content)
    return value, fingerprint([row["basis"], row["packet"], row["result_ref"], value.model_dump()])


def _seal(snapshot, task, digest, status, branch):
    return Request(
        snapshot.book_id,
        "planning",
        task,
        f"终审{task}",
        snapshot,
        dict(digest=digest, decision=status),
        branch=branch,
    )


def withdrawal(c, run):
    """Return only the missing prerequisite. A revoked permit cannot authorize a lock."""
    s = run.snapshot
    draft = run.report.candidate
    row = c.execute(
        """SELECT r.*,t.result_ref,v.task_id AS seal,u.input_sha256
                  FROM terminal_reviews r JOIN terminal_permits p
                    ON p.book_id=r.book_id AND p.digest=r.permit
                  JOIN tasks t ON t.book_id=r.book_id AND t.task_id=r.task_id
                  JOIN dependencies v ON v.book_id=r.book_id AND v.prerequisite=r.task_id
                  JOIN receipts u ON u.book_id=v.book_id AND u.task_id=v.task_id
                    AND u.operation='terminal_review' AND u.expected=p.snapshot_id
                  WHERE r.book_id=? AND r.writer=? AND p.snapshot_id=? AND r.decision='replan'
                    AND p.state='revoked'""",
        (s.book_id, draft.writer, s.snapshot_id),
    ).fetchone()
    if not row:
        return None
    answer, digest = _answer(c, s, row)
    req = _seal(s, row["seal"], digest, "replan", draft.branch)
    check(
        isinstance(answer, protocol.Replan)
        and digest == row["digest"]
        and req.fingerprint == row["input_sha256"],
        "changed_withdrawal",
    )
    return answer
