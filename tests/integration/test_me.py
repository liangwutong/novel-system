"""ME. Separate books for the final delivery and the rolling chapter chain."""

import json
from hashlib import sha256

import pytest

from novel.bootstrap import intake
from novel.commit.preflight import Preflight
from novel.commit.publish import Publisher
from novel.core.runtime import Phase
from novel.memory.replay import Replay
from novel.planning import ending
from novel.planning.comparison import Comparison
from novel.verify import extract, overlap, review, revise
from tests import test_delivery_flow as delivery
from tests import test_export as export
from tests import test_review_flow as flow
from tests import test_revise_flow as repair
from tests import test_terminal_flow as terminal
from tests.continuation_fixtures import line
from tests.test_continue_chain import complete
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import next_plan as next_plan
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import planned as serial_plan  # noqa: F401
from tests.test_continue_chain import second_checked as second_checked
from tests.test_continue_chain import second_draft as second_draft
from tests.test_library_checks import sample_checks
from tests.test_preflight import gate
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as local_comparison  # noqa: F401
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import planned as closing_plan  # noqa: F401
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("released")]


@pytest.fixture
def five_editions(tmp_path, ready):
    _, (cfg, svc, store, _), gw, _ = ready
    (tmp_path / "profile.toml").write_bytes((tmp_path / "run.toml").read_bytes())
    with sample_checks(tmp_path, lambda _: (gw,), range(5)) as env:
        assert len({s.prepared.edition.catalog.work_id for s in env.sources}) == 3
        assert len({s.ref.version for s in env.sources}) == 5

        def build(materials, book, subject):
            assert (materials, book, subject) == (store, svc.book, cfg.subject)
            return Comparison(store, env.checks, env.sources, background=env.background)

        yield build


@pytest.fixture
def comparison_for(request):
    return request.getfixturevalue(request.param)


@pytest.fixture
def planned(request):
    return request.getfixturevalue(request.param)


def check_intake(path, case):
    cfg, svc, _, _ = case

    def submit(outline):
        return intake.submit(
            cfg, "申请", outline, path / "list.json", path / "out", chapters=1, runtime=svc.runtime
        )

    outline = path / "outline.txt"
    duplicate = submit(outline)
    assert duplicate["book_id"] == svc.book
    changed = path / "other" / outline.name
    changed.parent.mkdir()
    changed.write_bytes(outline.read_bytes().replace("沈禾".encode(), "沈河".encode(), 1))
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        submit(changed)

    def read(c):
        (receipt,) = c.execute("SELECT receipt_id FROM receipts WHERE operation='accept'")
        assert str(receipt[0]) == duplicate["receipt_id"]
        calls = c.execute("""SELECT json_extract(metadata,'$.key.card'),
                 json_extract(metadata,'$.key.mode') FROM dispatch_replies
                 WHERE status='accepted' ORDER BY task_id""").fetchall()
        assert {"I01", "I02", "I03", "I04", "P01", "P03", "F03", "P07", "P08", "W01"} <= {
            key for key, _ in calls
        }
        assert [mode for key, mode in calls if key == "P02"] == [
            "book",
            "volume",
            "closing",
            "chapter",
        ]

    svc.db.read(read)


def corrected(approved, port):
    _, case, snapshot, plan = approved
    _, svc, store, _ = case

    def compare():
        return overlap.Overlap(
            svc,
            store,
            snapshot,
            plan.task,
            port.checks,
            port.sources,
            background=port.background,
            effective=review.assessed,
        )

    intent = flow.setup_review(approved, flow.INTENT, [])
    assert not intent.changes
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    rejection = flow.audit(approved).result()
    assert rejection.status == "revision" and rejection.hard_targets
    first = compare()
    original = first.run()
    assert original.passed and original.candidate == intent.candidate
    assert original.candidate.text == flow.INTENT
    with pytest.raises(ValueError, match="ordinary_not_passed"):
        Preflight(flow.pickup.prepare(approved), first, original, None).prepare("意向稿")
    assert svc.db.read(lambda c: ending.active(c, snapshot, plan.permit))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())

    pair = first, original
    assert repair.amend(approved, pair).schedule() == "W01"
    packet = repair.approve(approved, pair)
    repair.send_text(approved, pair, packet, flow.DONE)
    current = repair.amend(approved, pair).execute()
    assert current.text == flow.DONE and current.revision == 2
    assert current.writer != original.candidate.writer and not first.confirm(original)
    probe = compare()
    review_again = revise.Recheck(flow.pickup.agent(extract, approved), flow.audit(approved), probe)
    assert review_again.next() == ("V01", 1)
    flow.pickup.send(extract, approved, 1, flow.pickup.answer(flow.item(flow.DONE)))
    assert review_again.next() == ("V02", 1)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    assert review_again.next() == ("C08", 1)
    report = review_again.execute()
    assert report.passed and report.candidate == current
    title = terminal.named(case, snapshot, current.version.text.sha256)
    checks = flow.audit(approved).result(), probe, report, title
    terminal.send(approved, checks)
    run = gate(approved, checks)
    req = run.prepare("交付本章").request
    assert {x[0] for x in req.payload["sources"]} == {x.ref.version for x in port.sources}
    return run, req


def unique_delivery(c):
    assert dict(
        c.execute("""SELECT operation,count(*) FROM receipts
        WHERE operation IN ('lock','freeze','export') GROUP BY operation""")
    ) == {"lock": 1, "freeze": 1, "export": 1}
    (permit,) = c.execute("""SELECT p.state FROM chapter_locks l JOIN terminal_permits p
        ON p.book_id=l.book_id AND p.digest=l.permit""")
    assert permit[0] == "consumed"
    (event,) = c.execute("""SELECT d.requirement,d.status,e.category,s.domain
       FROM chapter_duties d JOIN chapter_duty_events USING(book_id,chapter,requirement)
       JOIN chapter_events e USING(book_id,chapter,event_id)
       JOIN chapter_event_spans s USING(book_id,chapter,event_id) WHERE s.role='quote'""")
    assert tuple(event) == (3, "fulfilled", "change", "final")
    assert (
        c.execute("""SELECT count(*) FROM dispatch_replies
        WHERE status='accepted' AND json_extract(metadata,'$.key.card')='F05'""").fetchone()[0]
        == 1
    )


@pytest.mark.parametrize(
    "planned,comparison_for", [("closing_plan", "five_editions")], indirect=True
)
def test_case_ME_revision_lock_replay_and_collection(approved, opened, tmp_path):
    cfg, svc, store, clock = approved[1]
    check_intake(tmp_path, approved[1])
    run, req = corrected(approved, opened[2])

    def disconnect(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise RuntimeError("lost_ack")

    original = clock.pause
    clock.pause = disconnect
    try:
        with pytest.raises(RuntimeError, match="lost_ack"):
            Publisher(run).submit(req)
    finally:
        clock.pause = original
    replay = Replay(svc, store)
    state = replay.resume()
    assert state.stage == "F05" and state.receipt == replay.lookup(req) == Publisher(run).submit(
        req
    )
    assert state.receipt.successors == (state.task,)
    (frame,) = state.frames
    ((_, category, record),) = frame.rows
    assert category == "change" and record.item.后态 == "已接收"
    assert record.source.source == frame.version.text.source and record.source.quote == flow.DONE
    locked = run, state.receipt
    delivery.send(locked, approved)
    edition = delivery.checker(locked).freeze()
    publication = export.publisher(locked).publish()
    received = intake.collect(cfg, svc.book)
    assert received["receipt_id"] == publication.receipt
    assert (
        intake.collect(cfg, svc.book) == received
        and export.publisher(locked).publish() == publication
    )
    files = export.files(publication.directory)
    assert set(files) == {"正文.txt", "目录.txt", "版本清单.json"}
    assert files["正文.txt"] == ("第1卷\n\n第1章\n\n" + flow.DONE + "\n").encode()
    assert flow.INTENT.encode() not in b"".join(files.values())
    assert json.loads(files["版本清单.json"])["version"] == edition.candidate.digest
    for item in publication.files:
        assert item["sha256"] == sha256(files[item["name"]]).hexdigest()
    svc.db.read(unique_delivery)


@pytest.mark.parametrize(
    "opened,planned,comparison_for", [("later", "serial_plan", "local_comparison")], indirect=True
)
def test_case_ME_third_lock_and_scoped_stop(opened, second_draft, second_checked, library):
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    frames = complete(opened, second_draft, second_checked, library)
    assert len({f.successor for f in frames}) == 3
    for n, frame in enumerate(frames, 1):
        assert frame.chapter == n and not frame.terminal
        assert store.read(frame.version.text).decode() == line(n)
        (entry,) = [item for _, kind, item in frame.rows if kind == "change"]
        assert entry.source.source == frame.version.text.source and entry.source.quote == line(n)
        if n > 1:
            assert frame.request.payload["parent_receipt"] == frames[n - 2].receipt

    def trace(c):
        (first, second, third) = c.execute("""SELECT content FROM dispatch_replies
            WHERE json_extract(metadata,'$.key.card')='P07' AND status='accepted' ORDER BY task_id""")
        for n, row in enumerate((second, third), 1):
            (origin,) = json.loads(row[0])["起点原句"]
            assert origin == {"材料号": "Z1", "原句": f"查清{n}号船"}
            assert frames[n - 1].version.locate(1, origin["原句"]).unique().quote == origin["原句"]
        transitions = c.execute("""SELECT l.chapter,t.state,t.reason FROM chapter_locks l
            JOIN tasks t ON t.book_id=l.book_id AND t.task_id=l.successor ORDER BY l.chapter""").fetchall()
        assert [r[1] for r in transitions] == ["done", "done", "blocked"]
        assert transitions[-1][2] == "volume_boundary"
        assert not c.execute("SELECT 1 FROM tasks WHERE chapter>3 OR acceptance='F05'").fetchone()

    svc.db.read(trace)
