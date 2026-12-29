"""J08. Actual trial reviews through one first draft, E01 and E03, including a midpoint."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.planning import chapter
from novel.planning.compare import Compare
from novel.planning.trial import Trials
from novel.writing.draft import handoff
from novel.writing.release import Release
from novel.writing.select import Selection
from novel.writing.trials import TrialRun
from tests import test_candidate_extract as extract
from tests import test_select_trial as selection
from tests import test_trial_run as demo
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source
from tests.test_transfer import action

pytestmark = demo.pytestmark
NEXT = "沈禾抬头，隔着两步石阶追问开船的时辰。"


@pytest.mark.parametrize(
    "prefix,frozen", [(False, False), (False, True), (True, False), (True, True)]
)
def test_case_J08_adoption_to_real_candidate_and_v01_v02(opened, prefix, frozen, monkeypatch):
    if prefix and frozen:
        from tests import test_compare_flow as alternative

        build = alternative.build

        def two_scenes(case):
            fork, script = build(case)
            scenes = script.answers["P07"]["场次与候选材料编号"]
            scenes.append(dict(scenes[0], 停点="追问开船", 候选材料号=["M1"], 执笔待决项=[]))
            return fork, script

        monkeypatch.setattr(alternative, "build", two_scenes)
    selector, tape, order, original, answer = selection._pair(
        opened, prefix=prefix and not frozen, frozen=frozen
    )
    tape.expect("W01", "main", demo.public.PASS)
    tape.expect("W05", "trial", dict(answer, 决定="均可", 决定性差别="都从查验写到送船。"))
    receipt = selector.adopt()
    f = selector.flow
    r = Release(selector.gateway, f.plan.store, selector.work.receivers, receipt.actual)
    with pytest.raises(MaterialError, match="selected_trial_only"):
        r.status()
    plan = f.db.read(lambda c: chapter.results(c, receipt.actual))
    assert plan.branch == original[0] and not plan.pending
    if not prefix and not frozen:
        assert plan.questions and all(q.state == "可选" for q in plan.questions)
        another = replace(plan.questions[0], scene=2)
        assert replace(plan, questions=(*plan.questions, another)).pending == (another.id,)
    selector.work.receivers["V01"] = extract.WHO
    tape.store = f.plan.store
    section = selector.handoff()
    assert section.writer == f.db.read(selector._row)["writer"] and section.branch == plan.branch
    fresh = Selection(TrialRun(Trials(Compare(f.fork)), selector.gateway, selector.work.receivers))
    assert fresh.handoff() == section and section.text == demo.A
    with pytest.raises(MaterialError, match="changed_trial_text"):
        f.db.read(lambda c: handoff._selected(c, f.b, section.manifest, section.text + demo.B))
    with pytest.raises(MaterialError, match="trial_already_selected"):
        fresh.choose()
    first = action(demo.A.splitlines()[0], "沈禾", "原账册", "查验", "已查验", "查清1号船")
    first["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    tape.expect("V01", "scene" if prefix else "main", extract.answer(first, coverage=(1, 2)))
    if prefix:
        tape.expect(
            "P08", "main", dict(给主笔的任务="从沈禾此刻可见的现场接起。跟随沈禾，在渡口追问开船。")
        )
        tape.expect("W01", "main", demo.public.PASS)
        tape.expect("W04", "main", NEXT)
        tape.expect(
            "V01",
            "scene",
            extract.answer(action(NEXT, "沈禾", "开船时辰", "追问", "已问", "追问开船")),
        )
    tape.expect("V02", "compare", None)
    report = selector.run()
    assert report.passed and not tape.queue
    assert fresh.run() == report
    obj = report.aggregate.candidate
    assert obj.text == demo.A + ("\n" + NEXT if prefix else "") and obj.branch == original[0]
    assert not any("艄公冲着缆绳" in message for _, message, _ in tape.calls[8:])
    assert not f.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert (
        f.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM dependencies d JOIN tasks t ON t.task_id=d.prerequisite WHERE t.kind='trial'"
            ).fetchone()
        )
        is None
    )
    # Keep the pre-registered ordinary P07 explicitly in the physical ledger.
    # Its later trial expansion starts at P07.trial. A02 instead includes the three comparison calls.
    records = f.db.read(
        lambda c: c.execute(
            """
        SELECT json_extract(d.metadata,'$.key.card'),json_extract(d.metadata,'$.key.mode')
        FROM tasks t JOIN dispatch_replies d USING(book_id,task_id)
        WHERE t.book_id=? AND t.chapter=? AND t.snapshot_id IN (?,?) ORDER BY t.task_id
    """,
            (f.b, plan.chapter, f.snap.snapshot_id, receipt.actual.snapshot_id),
        ).fetchall()
    )
    calls = [tuple(r) for r in records]
    if frozen:
        assert sorted(calls[:3]) == [("A01", "main"), ("A02", "main"), ("P07", "compare")]
    else:
        assert calls.pop(0) == ("P07", "main")
    assert len(calls) == (15 if frozen else 12) + (4 if prefix else 0)
    assert calls.count(("W04", "trial")) == 2 and calls.count(("W04", "main")) == int(prefix)
    assert calls[-1] == ("V02", "compare")
    from novel.commit.preflight import writing

    assert f.db.read(lambda c: writing.verify(c, r, obj)) == tuple(
        e["packet"] for e in obj.manifest["calls"]
    )
