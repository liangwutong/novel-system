"""N11. Integrate real F01, P02, trial, approval, replay and dispatch on one book."""

from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.core.runtime import Phase
from novel.memory.replay import Replay
from novel.planning import volume
from novel.workflow import graph
from novel.workflow.continue_book import advance
from tests.test_commission_verify import transport
from tests.test_replan_flow import approved as approved
from tests.test_replan_flow import assigned as assigned
from tests.test_replan_flow import base as base
from tests.test_replan_flow import comparison_for as comparison_for
from tests.test_replan_flow import first_lock as first_lock
from tests.test_replan_flow import fixture as fixture
from tests.test_replan_flow import library as library
from tests.test_replan_flow import opened as opened
from tests.test_replan_flow import ordinary_first as ordinary_first
from tests.test_replan_flow import planned as planned
from tests.test_replan_flow import provisional as provisional
from tests.test_replan_flow import ready as ready
from tests.test_replan_flow import released as released
from tests.test_replan_flow import replan_case as replan_case
from tests.test_replan_flow import source as source
from tests.test_replan_flow import window_plan as window_plan
from tests.test_switch_review import answer

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def switch(provisional, opened, client=None):
    from novel.planning.switch.service import Switch

    gate, case, draft = provisional
    return Switch(
        client or gate.release.gateway,
        gate.store,
        Receiver("P02", "deepseek", "cn", 0, False, False),
        case,
        draft,
        comparison=opened[2],
    )


def decide(provisional, opened, approved, *, yes=True):
    gate, case, draft = provisional
    svc = switch(provisional, opened)
    assert svc.schedule() == svc.schedule() == "P02"
    job = svc.job()
    packet = svc.gateway.prepare(job)
    assert "许川摊开原账册" in packet.compiled.user and job.schema.key.mode == "replacement"
    assert "叙事规模" in packet.compiled.user and "待展开" in packet.compiled.user
    raw = answer(case, draft)
    if not yes:
        raw["核对项"][-1]["判定"] = "待查"
        raw["结论"] = "待补证"
        raw["处理范围"].update(受影响行动=[1], 待查事项=[1])
    tape, client = transport(approved[1], job.step, packet.frozen, raw)
    assert switch(provisional, opened, client).execute() is yes
    tape.finish()
    assert svc.execute() is yes
    assert svc.schedule() == ("approval" if yes else "rejected")
    assert gate.db.read(lambda c: graph.head(c, gate.book)) == case.snapshot
    return svc


def test_case_N11_publication_is_atomic_idempotent_and_preserves_unrelated_actions(
    provisional, opened, approved
):
    gate, case, draft = provisional
    gw = gate.release.gateway
    first = advance(gw, gate.store, case.lock)
    assert not first.successors
    change = decide(provisional, opened, approved)
    replay = Replay(gate.service, gate.store)
    before = replay.resume()
    clock = approved[1][-1]

    def stop(phase):
        def crash(event):
            if event.phase == phase and event.key.operation == "replan":
                raise RuntimeError("stopped")

        clock.pause = crash
        with pytest.raises(RuntimeError, match="stopped"):
            change.adopt()
        clock.pause = lambda _: None

    stop(Phase.AFTER_WRITE)
    assert replay.resume().snapshot == case.snapshot
    assert not gate.db.read(lambda c: c.execute("SELECT 1 FROM plan_switches").fetchone())
    clock.seconds += 91
    stop(Phase.AFTER_COMMIT)
    receipt = switch(provisional, opened).adopt()
    gate.db.write(lambda c: graph.refresh(c, gate.book, receipt.actual))
    assert receipt == change.adopt()
    s = receipt.actual
    assert replace(s, plan=s.plan - 1, snapshot_id=case.snapshot.snapshot_id) == case.snapshot
    after = replay.resume()
    assert (
        after.stage == "impact" and receipt.successors == (after.task,) and after.task != case.root
    )
    assert after.frames[0].version.text.sha256 == before.frames[0].version.text.sha256

    def verify(c):
        old, new = [volume.results(c, t) for t in (case.snapshot, s)]
        assert old.graph.version == new.graph.version
        assert (
            old.graph.actions[2].前提
            and new.graph.actions[2] == draft.changes[new.graph.version, 2]
        )
        for i in (1, 3):
            assert new.graph.actions[i] == old.graph.actions[i]
        assert not graph.valid(c, graph.current(c, gate.book, case.root))
        row = c.execute("SELECT proof FROM plan_switches").fetchone()
        assert (
            "follow" in row[0]
            and c.execute("SELECT count(*) FROM plan_switches").fetchone()[0] == 1
        )
        slide = volume.roll(c, s, case.lock)
        assert slide.missing == (4,) and slide.keep[0].有序行动[0] == new.graph.actions[2]

    gate.db.read(verify)
    next_step = advance(gw, gate.store, case.lock)
    assert next_step == advance(gw, gate.store, case.lock)
    assert next_step.successors, gate.db.read(
        lambda c: graph.current(c, gate.book, after.task)["reason"]
    )
    assert replay.resume().stage == "P03.rolling"
    gate.db.write(lambda c: c.execute("UPDATE plan_switches SET proof='{}'").rowcount)
    with pytest.raises(ValueError, match="changed_switch"):
        gate.db.read(lambda c: volume.results(c, s))


def test_case_N11_rejection_is_a_valid_answer_without_permission(provisional, opened, approved):
    gate, case, draft = provisional
    svc = decide(provisional, opened, approved, yes=False)
    with pytest.raises(ValueError, match="switch_not_approved"):
        svc.adopt()
    assert gate.db.read(lambda c: graph.head(c, gate.book)) == case.snapshot
    assert not gate.db.read(lambda c: c.execute("SELECT publish FROM switch_reviews").fetchone()[0])


def test_case_N11_stale_source_material_or_replaced_draft_blocks_approval(
    provisional, opened, approved, monkeypatch
):
    gate, case, draft = provisional
    svc = decide(provisional, opened, approved)
    with pytest.raises(ValueError):
        switch((gate, case, replace(draft, basis="1" * 64)), opened).adopt()
    monkeypatch.setattr(type(opened[2]), "confirm", lambda *_: False)
    with pytest.raises(ValueError, match="comparison_unconfirmed"):
        svc.adopt()
    assert gate.db.read(lambda c: graph.head(c, gate.book)) == case.snapshot


def test_case_N11_switch_can_introduce_a_resource_that_the_next_planner_must_keep(
    provisional, opened, approved
):
    from novel.planning.joint import bridge
    from tests.test_joint_bridge_plans import arrival

    gate, case, _ = provisional
    svc = decide(provisional, opened, approved)
    svc.terms = lambda *_: arrival("D10", 4)
    receipt = svc.adopt()

    def verify(c):
        v = volume.results(c, receipt.actual)
        for stage, version in (("D10", v.book.graph.version), ("D12", v.graph.version)):
            with pytest.raises(ValueError, match="joint_terms_required"):
                bridge.continuity(c, stage, gate.book, version, None)
            bridge.continuity(c, stage, gate.book, version, arrival(stage, 4))

    gate.db.read(verify)


def test_case_N11_memory_revision_between_review_and_adoption_invalidates_the_switch(
    provisional, opened, approved
):
    gate, case, _ = provisional
    svc = decide(provisional, opened, approved)

    def revised(c):
        from dataclasses import astuple

        other = replace(case.snapshot, snapshot_id="再次核验", memory=case.snapshot.memory + 1)
        c.execute("INSERT INTO book_snapshots VALUES(?,?,?,?,?,?,?,?,?)", astuple(other))
        c.execute(
            "UPDATE book_head SET snapshot_id=? WHERE book_id=?", (other.snapshot_id, gate.book)
        )

    gate.db.write(revised)
    with pytest.raises(ValueError, match="stale_switch"):
        svc.adopt()
    assert not gate.db.read(lambda c: c.execute("SELECT 1 FROM plan_switches").fetchone())


def test_case_N11_prior_review_permission_can_lapse_before_publication(
    provisional, opened, approved, monkeypatch
):
    gate, case, draft = provisional
    svc = decide(provisional, opened, approved)
    authority = svc.gateway.authority
    original = type(authority).confirm
    port = type(svc.comparison)
    confirm = port.confirm

    def reject(*args, **kw):
        raise PermissionError("withdrawn")

    def revoke(self, *args):
        result = confirm(self, *args)
        monkeypatch.setattr(type(authority), "confirm", reject)
        return result

    monkeypatch.setattr(port, "confirm", revoke)
    with pytest.raises(PermissionError, match="withdrawn"):
        svc.adopt()
    assert gate.db.read(lambda c: graph.head(c, gate.book)) == case.snapshot
    monkeypatch.setattr(type(authority), "confirm", original)
