"""The chapter owns the reading allowance. Only a frozen selected answer can advance it."""

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.approval import Verdicts
from novel.gateway.dispatch import journal
from novel.prompts import RoundKey
from novel.verify.overlap import Question
from novel.workflow import graph

from . import protocol as p


def record(c, book, chapter):
    return c.execute(
        "SELECT * FROM reading_checks WHERE book_id=? AND chapter=?", (book, chapter)
    ).fetchone()


def turn(c, row, card):
    return c.execute(
        """SELECT r.*, t.state, t.result_ref, t.outcome, a.decision, a.revoked, a.review_ref
        FROM reading_turns r JOIN tasks t USING(book_id,task_id)
        LEFT JOIN send_reviews a ON a.book_id=t.book_id AND a.target_task=t.task_id
          AND a.request_id='审读'||r.reviewer AND a.packet=r.packet
        WHERE r.book_id=? AND r.chapter=? AND r.card=?""",
        (row["book_id"], row["chapter"], card),
    ).fetchone()


def signature(row, packet, ref, value):
    return fingerprint(
        [
            row["prior"],
            row["review"],
            row["overlap"],
            row["focus"],
            row["swap"],
            packet,
            ref,
            value.model_dump(),
        ]
    )


def selected(c, row, card):
    active = turn(c, row, card)
    check(
        active
        and active["state"] == "done"
        and active["decision"] == "可发送"
        and not active["revoked"],
        "reading_not_approved",
    )
    raw = journal.selected(
        c,
        row["book_id"],
        active["task_id"],
        active["result_ref"],
        p.W06 if card == "W06" else p.W05,
    )
    value = p.parse(card, raw)
    check(
        active["selected"] == signature(row, active["packet"], active["result_ref"], value),
        "changed_reading_reply",
    )
    return value


def _refused(c, t):
    # Only a committed W01 refusal before any physical dispatch can retire the optional target.
    check(
        t
        and not t["revoked"]
        and t["decision"] in ("需改写", "需补证")
        and not t["selected"]
        and not c.execute(
            "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?", (t["book_id"], t["task_id"])
        ).fetchone(),
        "unresolved_reading",
    )
    raw = journal.selected(c, t["book_id"], t["reviewer"], t["review_ref"], RoundKey("W01"))
    items = Verdicts.model_validate_json(raw).条目
    check(
        len(items) == 1 and items[0].范围 == "件1" and items[0].决定 == t["decision"],
        "changed_reading_refusal",
    )


def question(c, store, snapshot, candidate):
    """Attach only the original's verbatim evidence to a reopened V02."""
    row = record(c, snapshot.book_id, candidate.chapter)
    if not row or row["status"] != "recheck" or row["prior"] != candidate.writer:
        return None
    initial = selected(c, row, "W06")
    if isinstance(initial, p.Escalate):
        reason = initial.疑点
    else:
        dispute = selected(c, row, "W05")
        check(
            isinstance(initial, p.Try) and isinstance(dispute, p.Dispute), "wrong_reading_dispute"
        )
        reason = dispute.决定性差别
    q = candidate.version.locate(initial.原句.段号, initial.原句.引句).unique()
    key = fingerprint([row["focus"], q.sha256, reason])
    return Question(key, reason, (q,))


def fence(c, store, snapshot, candidate):
    from novel.verify import review

    row = record(c, snapshot.book_id, candidate.chapter)
    if not row:
        return True
    if row["status"] in ("reviewing", "verify"):
        return False
    check(row["evidence"] == _seal(c, row, row["status"]), "changed_reading_decision")
    if candidate.writer not in (row["prior"], row["trial"]):
        # A subsequent mandatory correction or chapter rebuild is judged on its own evidence.
        return True
    for card in ("W06", "W05"):
        t = turn(c, row, card)
        if not t and card == "W05":
            continue
        if row["status"] == "original" and t and t["outcome"] == "empty":
            _refused(c, t)
        else:
            selected(c, row, card)
    if row["status"] == "recheck":
        q = question(c, store, snapshot, candidate)
        return (
            q is not None
            and dict(review.results(c, store, snapshot, candidate.parent).decisions).get(q.id)
            == "通过"
        )
    return candidate.writer == (row["trial"] if row["status"] == "adopted" else row["prior"])


def _seal(c, row, status, aggregate=None):
    # Strip only the source coordinates. A rewording has no license to change who saw
    # what, the force of a promise, the result of an action, or an unfinished obligation.
    facts = (
        []
        if aggregate is None
        else [
            item.item.model_dump(exclude={"引句": True, "附项": {"必要条件依据": True}})
            for item in (*aggregate.changes, *aggregate.unfinished)
        ]
    )
    marks = tuple(item["selected"] for card in ("W06", "W05") if (item := turn(c, row, card)))
    return fingerprint(
        [row["prior"], row["focus"], row["swap"], row["trial"], status, marks, facts]
    )


def close(c, row, status, aggregate=None):
    check(record(c, row["book_id"], row["chapter"]) == row, "stale_reading")
    if status == "original":
        for card in ("W06", "W05"):
            t = turn(c, row, card)
            if t and not t["selected"]:
                _refused(c, t)
                graph.skip(c, row["book_id"], t["task_id"], "empty")
    stamp = _seal(c, row, status, aggregate)
    c.execute(
        "UPDATE reading_checks SET status=?,evidence=? WHERE book_id=? AND chapter=?",
        (status, stamp, row["book_id"], row["chapter"]),
    )


def settle(release, comparison, report):
    from novel.verify import review

    s = release.snapshot
    check(
        comparison.db is release.db
        and comparison.snapshot == s
        and comparison.effective is review.assessed,
        "wrong_trial_comparison",
    )
    if report.passed:
        check(comparison.confirm(report), "stale_comparison")
    else:
        check(comparison.confirm_revision(report), "unsettled_reading")

    def resolve(c):
        original = record(c, release.book, report.candidate.chapter)
        check(
            original
            and original["trial"] == report.candidate.writer
            and original["status"] == "verify",
            "wrong_reading_trial",
        )
        fresh = review.results(c, release.store, s, report.candidate.parent)
        check(
            fresh.aggregate.candidate == report.candidate
            and fresh.aggregate.digest == report.extract
            and (comparison.fence if report.passed else comparison.fence_revision)(c, report),
            "wrong_trial_comparison",
        )
        from novel.verify.revise.grouped import recover

        recover(c, release, report.candidate)
        selected(c, original, "W06")
        selected(c, original, "W05")
        intact = original["evidence"] == _seal(c, original, "verify", fresh.aggregate)
        status = "adopted" if fresh.passed and report.passed and intact else "retired"
        close(c, original, status)
        return status

    return release.db.write(resolve)


def retire_unresolved(release, parent):
    """A trial with an unresolved V02 does not qualify for release or mandatory repair."""
    from novel.verify import review

    def retire(c):
        s = release.snapshot
        row = record(c, release.book, s.last_chapter + 1)
        current = review.results(c, release.store, s, parent)
        check(
            row
            and row["status"] == "verify"
            and current.aggregate.candidate.writer == row["trial"]
            and current.status in ("evidence", "disputed", "blocked"),
            "wrong_reading_trial",
        )
        from novel.verify.revise.grouped import recover

        recover(c, release, current.aggregate.candidate)
        close(c, row, "retired")

    release.db.write(retire)
