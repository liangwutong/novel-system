"""MD. One book, one clock, real local publication, search and comparison. Replay only model I/O."""

import json
from dataclasses import replace

import pytest

from novel.gateway.dispatch import DispatchError
from novel.memory.opening import evidence, planning
from novel.planning import ending
from novel.planning.comparison import Comparison
from novel.workflow import graph
from novel.writing.release import Release
from tests.test_draft import PROSE, start, write
from tests.test_library_checks import sample_checks
from tests.test_planning_book import ACT, QUOTE
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_release import PASS, TASK, prepare, send
from tests.test_release_projection import released as released
from tests.test_titles import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def comparison_for(tmp_path, ready):
    _, (cfg, svc, store, _), gw, _ = ready
    (tmp_path / "profile.toml").write_bytes((tmp_path / "run.toml").read_bytes())
    with sample_checks(tmp_path, lambda _: (gw,), (3,)) as env:

        def build(materials, book, subject):
            assert (materials, book, subject) == (store, svc.book, cfg.subject)
            return Comparison(store, env.checks, env.sources, background=env.background)

        yield build


def approvals(c, stamp):
    modes = c.execute("""SELECT json_extract(metadata,'$.key.mode') FROM dispatch_replies
        WHERE json_extract(metadata,'$.key.card')='P02' AND status='accepted' ORDER BY task_id""")
    assert [x[0] for x in modes] == ["book", "volume", "closing", "chapter"]
    keys = set()
    for table in ("book_plan_adoptions", "volume_adoptions", "chapter_plan_adoptions"):
        (row,) = c.execute(f"SELECT comparison FROM {table}")
        record = json.loads(row[0])
        assert [item["stamp"] for item in record["checked"]] == [stamp]
        keys.add(record["approval"]["key"])
    assert len(keys) == 3


def test_case_MD_commission_to_unlocked_candidate(released, planned, end):
    worker, (chapter, case, _, port, head, _, _) = planned
    _, svc, store, _ = case
    read = svc.db.read
    before = read(lambda c: planning(c, head))
    owner = before.records[0]
    assert (owner.name, owner.action, owner.content) == ("沈禾", "持有", "原账册")
    assert read(lambda c: evidence(c, store, head, 3))[0].quote == QUOTE
    assert end[-1].requirements == (3,) and end[-1].actions[0].行动.描述 == ACT
    # F03 and its review are done. No approved chapter yet.
    assert not read(lambda c: c.execute("SELECT 1 FROM terminal_permits").fetchone())
    snapshot = worker.adopt().actual
    read(lambda c: approvals(c, port.sources[0].ref.stamp))
    approved = read(lambda c: chapter.results(c, snapshot))
    assigned = Release, case, snapshot, approved
    pending = send(assigned, "P08", TASK)
    with pytest.raises((ValueError, DispatchError)):
        pending.draft()
    ((target, packet),) = pending.job().review_items
    send(assigned, "W01", PASS)
    writer = prepare(assigned)
    assert writer.draft().fingerprint == packet.frozen.fingerprint
    altered = replace(
        target,
        blocks=tuple(
            replace(b, text=b.text.replace("沈禾", "某人")) if b.slot == "任务" else b
            for b in target.blocks
        ),
    )
    with pytest.raises(DispatchError):
        writer.gateway.approval.require(altered, writer.gateway.prepare(altered))

    write(assigned, PROSE)
    draft = start(assigned).result()
    assert "准备把原账册交给许川" in draft.text and start(assigned).execute() == draft
    assert read(lambda c: graph.head(c, svc.book)) == snapshot
    assert read(lambda c: planning(c, snapshot)) == before
    assert not read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert read(lambda c: ending.active(c, snapshot, approved.permit)).requirements == (3,)
    for child, role in ((draft.extract_task, "V01"), (draft.comparison_task, "C08")):
        row = read(lambda c, t=child: graph.current(c, svc.book, t))
        assert (row["acceptance"], row["state"]) == (role, "ready")
