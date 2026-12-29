"""Freeze two complete proposals, but write only as far as the common stop."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, MaterialError, Source, TextVersion
from novel.planning.compare import Compare
from novel.planning.trial import Trials
from novel.writing.release.projection import Assignment
from tests import test_trial_run as run
from tests import test_trials as demo
from tests.test_trial_projection import view
from tests.test_trial_run import base as base
from tests.test_trial_run import comparison_for as comparison_for
from tests.test_trial_run import fixture as fixture
from tests.test_trial_run import opened as opened
from tests.test_trial_run import ready as ready
from tests.test_trial_run import released as released
from tests.test_trial_run import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def prepare(opened, *, deferred=False):
    fork, old = demo.build(opened, kind="普通")
    data = old.answers["P07"]
    del data["比较项"]
    scenes = data["场次与候选材料编号"]
    scenes[0]["执笔待决项"] = []
    scenes.append(dict(scenes[0], 停点="追问开船", 候选材料号=["M1"]))
    if deferred:
        scenes[0]["候选材料号"], scenes[1]["候选材料号"] = (
            scenes[1]["候选材料号"],
            scenes[0]["候选材料号"],
        )
    tape = demo.Script(old.cfg, old.service)
    plan = fork.plan
    plan.gateway = tape.gateway()
    tape.expect("P07", "main", data)
    (step,) = plan.schedule()
    plan.execute(step)
    raw, other = demo.variants(data)
    tape.expect("P07", "trial", raw)
    tape.expect("P02", "pair", demo.reply(data, other))
    job = Trials(Compare(fork), stop="目送渡船")
    assert job.review().status == "ready"
    return job, tape


def test_case_J06_midpoint_retains_whole_plan(opened):
    job, tape = prepare(opened)
    pair = job.review()
    assert [p.stop_scene for p in pair.branches] == [1, 1]
    assert all(p.proposal.场次与候选材料编号[1].停点 == "追问开船" for p in pair.branches)
    assert len(tape.calls) == 3
    with pytest.raises(MaterialError):
        Trials(job.flow).review()


def test_case_J07_emit_prefix_only(opened):
    job, old = prepare(opened)
    trial, tape = run.runner(job, old)
    run.expect(tape, run.A)
    run.expect(tape, run.B)
    assert trial.run().status == "compare"
    assert not tape.queue
    assert all("追问开船" not in prompt for _, prompt, _ in tape.calls)

    pair, releases, rows = trial._prepare()

    for p, r, row in zip(pair.branches, releases, rows, strict=True):
        with pytest.raises(MaterialError, match="changed_trial"):
            view(job.flow, replace(p, stop_scene=2), row["root"])

        shown = r._state()[1]
        assert not shown.accept(Assignment(给主笔的任务=run.MESSAGE + "随后追问开船。"))


def test_case_J07_later_result_never_assigned_to_trial(opened):
    from novel.writing.trials.screen import _issues

    job, old = prepare(opened, deferred=True)
    trial, _ = run.runner(job, old)
    pair, _, rows = trial._prepare()
    store = job.p.store

    def screen(p, root, n, text):
        source = Source(Domain.CANDIDATE, job.flow.b, root, n, p.branch)
        doc = TextVersion.load(
            store, *(store.put(source, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
        )
        return _issues(p, pair.stop, text, doc, (), "沈禾")

    for p, row in zip(pair.branches, rows, strict=True):
        _, shown = view(job.flow, p, row["root"])
        visible = "".join(x.text for x in (*shown.blocks, *shown.writer_blocks))
        assert "查清1号船" not in visible and p.graph.actions[1].行动.描述 not in visible
        assert not screen(p, row["root"], 1, "沈禾目送渡船。")
        assert screen(p, row["root"], 2, run.A)


def test_case_J06_a02_decides_the_prefix_without_an_override(opened, monkeypatch):
    from tests import test_compare_flow as compare

    def two(*args, **kwargs):
        fork, script = demo.build(*args, **kwargs)
        scenes = script.answers["P07"]["场次与候选材料编号"]
        scenes.append(dict(scenes[0], 停点="追问开船", 候选材料号=["M1"]))
        return fork, script

    monkeypatch.setattr(compare, "build", two)
    job, tape = run.prepare(opened, frozen=True)
    pair = job.review()
    assert pair.frozen and {
        (p.stop_scene, len(p.proposal.场次与候选材料编号)) for p in pair.branches
    } == {(1, 2)}
    with pytest.raises(MaterialError, match="trial_stop"):
        Trials(job.flow, stop="追问开船").review()
    assert not tape.queue
