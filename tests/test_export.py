"""E12. These publications exist only under the isolated test workspace."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap import intake
from novel.core.runtime import Phase
from tests.test_delivery_check import locked as locked
from tests.test_delivery_flow import frozen_book as frozen_book
from tests.test_delivery_flow import send
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case
from tests.test_review_flow import DONE

pytestmark = pytest.mark.offline


def publisher(locked):
    from novel.delivery.export import Export

    gate, _ = locked
    return Export(gate.service, gate.store)


def files(root):
    return {p.name: p.read_bytes() for p in root.iterdir()}


def test_case_E12_only_frozen_reader_files_and_recovery(frozen_book, approved):
    (gate, receipt), edition = frozen_book
    cfg, svc, _, _ = approved[1]
    out = publisher((gate, receipt))
    assert intake.status(cfg, gate.book)["stage"] == "export"
    with pytest.raises(intake.IntakeError, match="not_published"):
        intake.collect(cfg, gate.book)
    # Private working files live next to the objects, never in an allowlist for export.
    for label in ("退稿内部标记", "审读说明", "运行清单"):
        (gate.store.root / label).write_text(label)
    published = out.publish()
    assert published.book == gate.book and published.receipt != edition.receipt.receipt_id
    assert intake.status(cfg, gate.book)["status"] == "done"
    actual = files(published.directory)
    assert set(actual) == {"正文.txt", "目录.txt", "版本清单.json"}
    assert actual["正文.txt"] == ("第1卷\n\n第1章\n\n" + DONE + "\n").encode()
    assert actual["目录.txt"] == "第1卷\n  第1章\n".encode()
    data = json.loads(actual["版本清单.json"])
    assert data["version"] == edition.candidate.digest
    assert [i["name"] for i in data["files"]] == ["正文.txt", "目录.txt"]
    for item in published.files:
        blob = actual[item["name"]]
        assert item["bytes"] == len(blob) and item["sha256"] == sha256(blob).hexdigest()
    assert len(published.files) == 3
    for forbidden in (
        "退稿内部标记",
        "审读说明",
        "运行清单",
        "齐山",
        "委托",
        "审批",
        "outline.txt",
    ):
        assert forbidden.encode() not in b"".join(actual.values())
    result = intake.collect(cfg, gate.book)
    assert result["receipt_id"] == published.receipt and result["book_id"] == gate.book
    assert DONE not in str(result) and out.publish() == published
    displaced = published.directory.with_name("测试移出")
    published.directory.rename(displaced)
    assert intake.collect(cfg, gate.book) == result
    assert files(published.directory) == actual
    draft = published.directory / "正文.txt"
    draft.write_text("退稿内部标记")
    (published.directory / "审读说明").write_text("运行清单")
    assert out.publish() == published and files(published.directory) == actual
    assert any((p / "审读说明").exists() for p in published.directory.parent.iterdir())
    assert (
        gate.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM receipts WHERE operation='export'"
            ).fetchone()[0]
        )
        == 1
    )
    gate.db.write(lambda c: c.execute("UPDATE delivery_reads SET manifest='{}'").rowcount)
    with pytest.raises(ValueError, match="changed_edition"):
        intake.collect(cfg, gate.book)
    other = replace(cfg, _identity=(cfg.space, cfg._identity[1] + 1))
    for config, b in ((other, gate.book), (cfg, "其他书")):
        with pytest.raises(intake.IntakeError, match="not_found"):
            intake.collect(config, b)


def test_case_E12_cannot_publish_reviewed_but_unfrozen(locked, approved):
    send(locked, approved)
    with pytest.raises(ValueError, match="not_frozen"):
        publisher(locked).publish()


def test_case_E12_rename_survives_lost_ack(frozen_book, approved):
    locked, _ = frozen_book
    cfg, svc, _, clock = approved[1]
    out = publisher(locked)

    def stop(event):
        if event.phase == Phase.BEFORE_COMMIT:
            raise RuntimeError("interrupted")

    clock.pause = stop
    with pytest.raises(RuntimeError, match="interrupted"):
        out.publish()
    with pytest.raises(intake.IntakeError, match="not_published"):
        intake.collect(cfg, svc.book)
    assert not svc.db.read(
        lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='export'").fetchone()
    )
    directory = out.directory()
    before = (directory / "正文.txt").stat().st_ino
    clock.pause = lambda _: None
    clock.seconds += 100
    svc.recover()
    book = publisher(locked).publish()
    assert (book.directory / "正文.txt").stat().st_ino == before
    assert book.receipt == intake.collect(cfg, svc.book)["receipt_id"]


def test_case_E12_rejected_intent_never_enters_delivered_text(approved, library):
    from novel.commit.publish import Publisher
    from novel.memory.replay import Replay
    from novel.verify import extract, overlap, review, revise
    from tests import test_revise_flow as repair
    from tests import test_terminal_flow as terminal
    from tests.test_delivery_flow import checker
    from tests.test_preflight import gate

    flow = repair.flow
    _, case, snapshot, plan = approved
    cfg, service, store, clock = case
    result = repair.judged(approved, library)
    assert result[1].candidate.text == flow.INTENT
    assert not service.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert repair.amend(approved, result).schedule() == "W01"
    packet = repair.approve(approved, result)
    repair.send_text(approved, result, packet, DONE)
    current = repair.amend(approved, result).execute()
    assert current.revision == 2 and current.text == DONE
    comparison = repair.compare.run(overlap, approved, library, effective=review.assessed)
    fresh = revise.Recheck(flow.pickup.agent(extract, approved), flow.audit(approved), comparison)
    assert fresh.next() == ("V01", 1)
    flow.pickup.send(extract, approved, 1, flow.pickup.answer(flow.item(DONE)))
    assert fresh.next() == ("V02", 1)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    assert fresh.next() == ("C08", 1)
    checked = flow.audit(approved).result()
    report = fresh.execute()
    heading = terminal.named(case, snapshot, current.version.text.sha256)
    checks = (checked, comparison, report, heading)
    terminal.send(approved, checks)
    ready = gate(approved, checks)
    req = ready.prepare("仅交定稿").request

    def lost(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise RuntimeError("lost_ack")

    clock.pause = lost
    with pytest.raises(RuntimeError, match="lost_ack"):
        Publisher(ready).submit(req)
    clock.pause = lambda _: None
    replay = Replay(service, store)
    state = replay.resume()
    assert state.receipt == replay.lookup(req) and state.stage == "F05" and len(state.frames) == 1
    pair = ready, state.receipt
    send(pair, approved)
    checker(pair).freeze()
    out = publisher(pair).publish()
    bundles = files(out.directory)
    assert DONE.encode() in bundles["正文.txt"]
    assert flow.INTENT.encode() not in b"".join(bundles.values())
    assert intake.collect(cfg, service.book)["receipt_id"] == out.receipt


@pytest.mark.parametrize(
    ("volumes", "chapters", "prefix", "directory"),
    (
        (False, False, "", ""),
        (False, True, "第1章\n\n", "第1章\n"),
        (True, False, "第1卷\n\n", "第1卷\n"),
    ),
)
def test_case_E12_submission_headings_are_frozen_before_final_review(
    request, monkeypatch, volumes, chapters, prefix, directory
):
    from novel.delivery.check.protocol import Report, assess
    from tests.test_delivery_check import answer, inspect
    from tests.test_delivery_flow import checker

    layout = {"volume_titles": volumes, "chapter_titles": chapters}
    submit = intake.submit

    def submit_book(*args, **kwargs):
        return submit(*args, **kwargs, form="短篇", presentation=layout)

    monkeypatch.setattr(intake, "submit", submit_book)
    locked = request.getfixturevalue("locked")
    approved = request.getfixturevalue("approved")
    cfg = approved[1][0]
    gate, _ = locked
    doc = inspect(*locked)
    assert json.loads(doc.manifest)["presentation"] == layout
    assert (doc.frames[0].volume_title, doc.frames[0].title) == ("第1卷", "第1章")
    run = checker(locked)
    assert run.schedule() == "F05"
    message = next(b.text for b in run.job().blocks if b.slot == "题名")
    for shown, slot, title in ((volumes, "卷名", "第1卷"), (chapters, "章名", "第1章")):
        assert (title in message) == shown
        value = answer(doc)
        value["逐项"][0]["章段和引句"].append(dict(章号=1, 位置=slot, 段号=1, 引句=title))
        if shown:
            assert assess(doc, Report(**value)) == "satisfied"
        else:
            with pytest.raises(ValueError, match="hidden_heading"):
                assess(doc, Report(**value))

    send(locked, approved)
    edition = run.freeze()
    out = publisher(locked)
    published = out.publish()
    parts = files(published.directory)
    assert parts["正文.txt"] == (prefix + DONE + "\n").encode()
    assert parts["目录.txt"] == directory.encode()
    index = json.loads(parts["版本清单.json"])
    assert index["version"] == edition.candidate.digest == published.version
    assert index["presentation"] == layout
    assert index["chapters"][0]["sha256"] == sha256(DONE.encode()).hexdigest()
    for shown, title in ((volumes, "第1卷"), (chapters, "第1章")):
        if not shown:
            assert title.encode() not in b"".join(parts.values())

    # Reconstitute only the frozen presentation. An edited copy must remain recoverable.
    replacement = "另存的版本"
    (published.directory / "正文.txt").write_text(replacement)
    assert intake.collect(cfg, gate.book)["receipt_id"] == published.receipt
    assert files(published.directory) == parts and out.publish() == published
    assert any(
        (p / "正文.txt").read_text() == replacement
        for p in published.directory.parent.glob(f".异常-{gate.book}-*")
    )
