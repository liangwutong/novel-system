"""Verify the immutable chapter chain without consulting an index or any remote service."""

import json
from dataclasses import dataclass
from itertools import pairwise

from novel.commit.preflight import _restore
from novel.commit.publish import evidence
from novel.core.material import Domain, Request, Source, TextVersion, Versions
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import opening
from novel.storage.commit import _snapshot
from novel.storage.sqlite import sources
from novel.verify.titles import ledger as titles


@dataclass(frozen=True, repr=False)
class Frame:
    chapter: int
    memory: int
    moment: int | None
    version: TextVersion
    rows: tuple
    request: Request
    receipt: str
    snapshot: Versions
    successor: int
    terminal: bool
    volume: int
    title: str
    volume_title: str

    def day_at(self, paragraph):
        for last, day in self.request.payload.get("scene_days", ()):
            if paragraph <= last:
                return day or None
        return self.moment


def _title(c, book, pin, kind, n, sha=None):
    row = c.execute(
        "SELECT * FROM title_approvals WHERE book_id=? AND digest=? AND published=1", (book, pin)
    ).fetchone()
    check(
        row
        and row["kind"] == kind
        and row["number"] == n
        and row["candidate"] == sha
        and titles._proof(row) == pin,
        "changed_heading",
    )
    return row["title"]


def _frame(c, store, snapshot, n, row, parent):
    b = snapshot.book_id
    req = _restore(c, b, row["request_id"])
    check(
        req
        and req.fingerprint == row["input_sha256"]
        and req.task_id == row["task_id"]
        and req.expected.snapshot_id == row["expected"] == row["previous"]
        and req.expected.last_chapter == n - 1
        and req.payload["parent_receipt"] == parent,
        "broken_receipt_chain",
    )
    after = _snapshot(c, b, row["snapshot_id"])
    data = req.payload
    local, revision, sha = data["final"]
    check(
        row["chapter"] == n == local == row["local_id"] == after.last_chapter
        and row["revision"] == revision
        and row["actual"] == after.snapshot_id
        and req.expected.memory + 1 == after.memory <= snapshot.memory
        and row["chars"] == data["proof"]["words"][n - 1]
        and data["title"] == row["heading"]
        and data["volume"] == row["volume_title"],
        "wrong_locked_version",
    )
    terminal = data["terminal"]
    check(
        row["permit"] == (terminal["permit"] if terminal else None)
        and (not terminal or (row["permit_state"] == "consumed" and n == snapshot.last_chapter)),
        "wrong_terminal_lock",
    )
    manifest = json.loads(row["manifest"])
    check(
        fingerprint(manifest) == data["candidate"]
        and evidence.chapter_day(manifest) == row["moment"],
        "wrong_story_time",
    )
    version = sources.load(c, store, Source(Domain.FINAL, b, local, revision), final_evidence=True)
    check(version.text.sha256 == sha, "changed_final")
    if "segments" in manifest:
        days = data.get("scene_days", ())
        check(
            len(days) == len(manifest["segments"])
            and days
            and days[-1][0] == len(version.paragraphs)
            and all(left[0] < right[0] for left, right in pairwise(((0, 0), *days)))
            and tuple(day for _, day in days)
            == tuple(
                call["moment"]
                for call in manifest["calls"]
                if call["status"] == "accepted" and "repair_scene" not in call
            ),
            "wrong_story_time",
        )
    return Frame(
        n,
        after.memory,
        row["moment"],
        version,
        evidence.read(c, version),
        req,
        str(row["receipt_id"]),
        after,
        row["successor"],
        bool(terminal),
        row["volume"],
        _title(c, b, row["heading"], "chapter", n, sha),
        _title(c, b, row["volume_title"], "volume", row["volume"]),
    )


def frames(c, store, snapshot, *, through=None):
    """A prefix ends at the requested narrative cut, even if newer chapters exist."""
    b = snapshot.book_id
    end = snapshot.last_chapter if through is None else through
    check(
        type(end) is int
        and 0 <= end <= snapshot.last_chapter
        and _snapshot(c, b, snapshot.snapshot_id) == snapshot,
        "wrong_replay_snapshot",
    )
    if not end:
        return ()
    records = c.execute(
        """SELECT l.*,ch.receipt_id,ch.local_id,ch.revision,r.input_sha256,r.task_id,
           r.expected,r.previous,r.actual,t.state AS permit_state,h.manifest
       FROM chapter_locks l JOIN chapters ch ON ch.book_id=l.book_id AND ch.chapter_no=l.chapter
       JOIN receipts r ON r.book_id=l.book_id AND r.receipt_id=ch.receipt_id
           AND r.operation='lock' AND r.request_id=l.request_id
       JOIN chapter_preflights p ON p.book_id=l.book_id AND p.request_id=l.request_id
       JOIN candidate_handoffs h ON h.book_id=p.book_id AND h.writer=p.writer
       LEFT JOIN terminal_permits t ON t.book_id=l.book_id AND t.digest=l.permit AND t.chapter=l.chapter
       WHERE l.book_id=? AND l.chapter<=? ORDER BY l.chapter""",
        (b, end),
    )
    result = []
    for n, row in enumerate(records, 1):
        parent = (
            result[-1].receipt
            if result
            else opening.planning(c, _snapshot(c, b, row["expected"])).receipt
        )
        result.append(_frame(c, store, snapshot, n, row, parent))
    check(len(result) == end, "missing_locked_chapter")
    return tuple(result)
