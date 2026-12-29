"""Shared checks at the F02 boundary of a signed lock chain."""

import pytest

from novel.planning import volume
from novel.workflow import graph
from novel.workflow.continue_book import advance

CHAPTER = ["P07", "P02", "P08", "W01", "W04", "V01", "V02"]


def boundary(run, state, lines, *, replacements):
    from novel.memory.replay import Replay

    service = run.service
    b = service.book
    n = len(lines)
    assert state.stage == "F02" and state.snapshot.last_chapter == n
    assert len({f.receipt for f in state.frames}) == n
    for i, (page, line) in enumerate(zip(state.frames, lines, strict=True), 1):
        assert page.volume == 1 and page.chapter == i and not page.terminal
        assert page.request.expected.last_chapter == i - 1
        assert page.snapshot.last_chapter == i and page.snapshot.book_id == b
        assert page.version.locate(1, line).unique().quote == line
        assert page.version.text.sha256 == page.request.payload["final"][2]
        receipt = run.replay.lookup(page.request)
        assert receipt.receipt_id == page.receipt and receipt.successors == (page.successor,)
    assert advance(run.gateway, run.store, state.receipt.receipt_id, boundary=True).successors == (
        state.task,
    )
    replay = Replay(service, run.store).resume()
    assert (replay.stage, replay.task, replay.snapshot) == ("F02", state.task, state.snapshot)
    assert run.run(through=n + 1, boundary=True).task == state.task

    def inspect(c):
        chains = list(c.execute("SELECT chapter_no,receipt_id FROM chapters ORDER BY chapter_no"))
        assert [(i, str(r)) for i, r in chains] == [(f.chapter, f.receipt) for f in state.frames]
        assert c.execute("SELECT count(*) FROM plan_switches").fetchone()[0] == replacements
        assert c.execute("SELECT count(*) FROM chapter_impacts").fetchone()[0] == n - 1
        assert not c.execute(
            "SELECT 1 FROM tasks WHERE chapter>? OR acceptance='F05'", (n,)
        ).fetchone()
        tasks = [
            tuple(row)
            for row in c.execute(
                "SELECT task_id,chapter,snapshot_id,state FROM tasks WHERE acceptance='F02'"
            )
        ]
        assert tasks == [(state.task, n, state.snapshot.snapshot_id, "ready")]
        assert graph.valid(c, graph.current(c, b, state.task))
        with pytest.raises(ValueError):
            volume.next_chapter(c, state.snapshot, n + 1)
        calls = [
            tuple(r)
            for r in c.execute(
                """SELECT json_extract(metadata,'$.key.card'),json_extract(metadata,'$.key.mode')
            FROM dispatch_replies WHERE status='accepted'"""
            )
        ]
        assert calls.count(("P03", "main")) == 1
        assert calls.count(("P03", "rolling")) == n - 3
        assert calls.count(("P02", "replacement")) == replacements
        assert [k for k, m in calls].count("F01") == replacements
        assert [k for k, m in calls].count("V03") == replacements
        assert all(k not in ("F02", "F03", "F05") for k, _ in calls)
        for card in CHAPTER:
            assert calls.count((card, {"V02": "compare", "P02": "chapter"}.get(card, "main"))) == n

    service.db.read(inspect)
