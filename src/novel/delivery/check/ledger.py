"""Bind F05's exact selected reply and C08's disposition to one frozen edition."""

import json
from dataclasses import dataclass

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.gateway.schema import _parse
from novel.prompts import RoundKey
from novel.storage.commit import Receipt
from novel.workflow import graph

from .manifest import Candidate
from .protocol import Report, assess


@dataclass(frozen=True, repr=False)
class Decision:
    turn: int
    task: int
    packet: str
    answer: Report | None = None
    status: str = "F05"
    digest: str = ""


@dataclass(frozen=True, repr=False)
class Edition:
    candidate: Candidate
    receipt: Receipt


def latest(c, doc, *, through=2):
    b = doc.snapshot.book_id
    rows = c.execute(
        """SELECT d.*,t.state,t.result_ref,t.snapshot_id FROM delivery_reads d
        JOIN tasks t USING(book_id,task_id) WHERE d.book_id=? AND d.basis=? AND turn<=? ORDER BY turn""",
        (b, doc.basis, through),
    ).fetchall()
    previous = None
    for i, row in enumerate(rows, 1):
        check(
            row["turn"] == i
            and row["manifest"] == doc.manifest
            and row["snapshot_id"] == doc.snapshot.snapshot_id
            and (not previous or previous.status == "evidence"),
            "changed_catalog",
        )
        task, pin = row["task_id"], row["packet"]
        if row["state"] != "done":
            check(row["state"] != "stale", "stale_review")
            previous = Decision(i, task, pin)
            continue
        ref = row["result_ref"]
        raw = journal.selected(c, b, task, ref, RoundKey("F05"))
        answer = Report.model_validate(_parse(raw))
        previous = Decision(
            i,
            task,
            pin,
            answer,
            assess(doc, answer),
            fingerprint([doc.basis, i, pin, ref, answer.model_dump()]),
        )
    return previous


def approval(doc, decision, summary):
    root = doc.root
    check(
        decision and decision.status == "satisfied" and summary["catalog"] == doc.digest,
        "not_approved",
    )
    return Request(
        doc.snapshot.book_id,
        "planning",
        root,
        f"冻结{root}",
        doc.snapshot,
        dict(
            manifest=doc.digest,
            basis=doc.basis,
            review=decision.digest,
            comparison=fingerprint(summary),
        ),
    )


def frozen(c, committer, doc):
    b = doc.snapshot.book_id
    row = c.execute("SELECT * FROM delivery_freezes WHERE book_id=?", (b,)).fetchone()
    if not row:
        return None
    selected = latest(c, doc)
    req = approval(doc, selected, json.loads(row["comparison"]))
    receipt = committer._lookup(c, "freeze", req)
    job = graph.current(c, b, row["successor"])
    check(
        receipt
        and row["approval"] == req.fingerprint
        and row["basis"] == doc.basis
        and row["request_id"] == req.request_id
        and row["turn"] == selected.turn
        and receipt.actual == doc.snapshot
        and receipt.successors == (row["successor"],)
        and job["acceptance"] == "export"
        and job["snapshot_id"] == doc.snapshot.snapshot_id,
        "changed_freeze",
    )
    return Edition(doc, receipt)
