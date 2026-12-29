"""N11. Test the real F01 handoff before an action-plan switch can be approved."""

from dataclasses import replace

import pytest

from novel.planning import joint, volume
from tests.test_joint_bridge_plans import arrival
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

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_N11_real_preparation_preserves_receipt_and_rechecks_resources(
    provisional, monkeypatch
):
    from novel.planning.switch import trial

    gate, case, draft = provisional

    def read(inputs=case, answer=draft):
        return gate.db.read(lambda c: trial.stage(c, gate.store, inputs, answer))

    staged = read()
    old = gate.db.read(lambda c: volume.results(c, case.snapshot))
    assert staged.volume.book == staged.book
    assert staged.volume.graph.version == old.graph.version
    assert staged.volume.graph.actions[2] == draft.changes[old.graph.version, 2]
    assert staged.volume.graph.actions[1] == old.graph.actions[1]
    assert staged.volume.graph.actions[3] == old.graph.actions[3]
    assert old.graph.actions[2].前提 and not staged.volume.graph.actions[2].前提
    assert staged.problem.last_receipt == case.lock and len(staged.problem.locked) == 1
    assert staged.problem.actual == () and staged.problem.absent == (1,)
    assert staged.follow == ((old.book.graph.version, 1),)
    assert staged.digest == read().digest
    with pytest.raises(ValueError):
        read(replace(case, lines=case.lines[:1]))
    with pytest.raises(ValueError):
        read(answer=replace(draft, basis="0" * 64))

    def verify(proof, source=None):
        return gate.db.read(lambda c: trial.verify(c, staged, proof, source))

    # Neither a lost possession nor an event scheduled after its consumer may
    # be repaired by borrowing the proved half of the other route.
    from novel.planning import impact
    from novel.planning.actions.protocol import Premise
    from novel.planning.switch.patch import apply

    key = old.graph.version, 2
    held = Premise(引用="记录1", 条件="无")
    delivered = Premise(引用="结果:查验1:2", 条件="无")
    later = Premise(引用="结果:查验3:1", 条件="无")

    def alternatives(paths):
        proposed = {key: draft.changes[key].model_copy(update={"前提": paths})}
        p, g = apply(old.proposal, old.graph, proposed)
        report = gate.db.read(
            lambda c: impact.read(
                c, gate.store, case.snapshot, case.lock, plan=replace(old, proposal=p, graph=g)
            )
        )
        return trial._routes(report, proposed, g.version, {2: (2, 0), 3: (3, 0)})

    with pytest.raises(ValueError, match="failed_switch_premise"):
        alternatives([[delivered, held], [later, delivered]])
    assert alternatives([[later], [delivered]]) == ()

    proof = trial.solve(staged)
    assert verify(proof).words[:1] == staged.problem.locked
    live = arrival("D10", 5)

    def source(step, graph, p, local):
        assert step == "D10" and graph.digest == p.digest and local == staged
        return live

    with pytest.raises(ValueError, match="joint_infeasible"):
        trial.solve(staged, source)
    live = arrival("D10", 4, allowed=None)
    with pytest.raises(ValueError, match="joint_pending"):
        trial.solve(staged, source)
    live = arrival("D10", 4)
    checked = trial.solve(staged, source)
    monkeypatch.setattr(joint, "_attempt", lambda *_args, **_kw: pytest.fail("solver in fence"))
    assert verify(checked, source).allocation.legs[0].arrival == 5
    with pytest.raises(ValueError):
        verify(checked)
    live = arrival("D10", 4, source="更新后的通行依据")
    with pytest.raises(ValueError, match="joint_changed"):
        verify(checked, source)
    with pytest.raises(ValueError):
        verify(dict(proof, stage="0" * 64))


def test_case_N11_describing_a_new_method_never_revives_old_custody(replan_case, approved):
    from novel.planning.switch import trial
    from tests.test_replan_flow import dispatch, propose, worker

    gate, case = replan_case
    assert worker(gate, case).schedule() == "F01"
    change = propose(case)
    first = change["逐项核对"][0]["处置"]["新行动"]
    first["前提"] = [[dict(引用="记录1", 条件="无")]]
    draft = dispatch(gate, case, approved[1], change)
    with pytest.raises(ValueError, match="failed_switch_premise"):
        gate.db.read(lambda c: trial.stage(c, gate.store, case, draft))
