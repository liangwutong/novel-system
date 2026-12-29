"""H16. Real chapter receipt through two controlled writer calls. No book memory changes."""

import pytest

from novel.planning import chapter
from novel.writing.draft import DraftRun
from tests import test_draft as draft
from tests import test_planning_chapter as drafting
from tests import test_planning_ending as closing
from tests import test_planning_volume as volume
from tests import test_release as release
from tests.test_candidate_extract import WHO
from tests.test_commission_verify import transport
from tests.test_release import base as base
from tests.test_release import comparison_for as comparison_for
from tests.test_release import end as end
from tests.test_release import fixture as fixture
from tests.test_release import opened as opened
from tests.test_release import ready as ready
from tests.test_release import released as released
from tests.test_release import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def two(released, opened, end, request):
    _, case, gw, head, _ = end
    prepared = (chapter, case, gw, opened[2], head, [], volume.draft(opened))
    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    data = drafting.proposal(prepared)
    scene = data["场次与候选材料编号"][0]
    scene.update(视角="全知", 停点="渡口私语")
    scene2 = dict(
        scene, 视角=getattr(request, "param", "实体1"), 停点="追问开船", 候选材料号=["M1", "R1"]
    )
    if scene2["视角"] == "shift":
        scene2.update(视角="实体1", 停点="另起时段，梦中追问开船")
    data["场次与候选材料编号"].append(scene2)
    drafting.send(prepared, "P07", data)
    worker = drafting.send(prepared, "P02", drafting.report(data))
    s = worker.adopt().actual
    approved = case[1].db.read(lambda c: chapter.results(c, s))
    from novel.writing.release import Release

    return Release, case, s, approved


def run(two, replay=None, **options):
    from novel.writing.scenes import Scenes

    r = release.prepare(two, replay)
    return Scenes(r.gateway, r.store, dict(release.ROLES, V01=WHO), r.snapshot, **options)


def one(two, index, **options):
    from tests.test_scene_evidence import FIRST, SECOND, reply

    a = run(two, **options)
    unit = a.schedule()
    assert unit and a.schedule() == unit
    assert (unit.first, unit.last) == ((1, 2) if index == 0 else (index, index))
    r = a.release(unit)
    view = r._state()[1]
    message = f"从{view.start}接着写，跟随{view.viewpoint}。"
    if index != 2:
        message += "写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。"
    if index != 1:
        message += f"让沈禾在桥上{view.stop}。"
    shift = two[3].proposal.场次与候选材料编号[1].time_cut
    for card, data in (("P08", dict(给主笔的任务=message)), ("W01", release.PASS)):
        r = run(two, **options).release(unit)
        job = r.job()
        assert job.schema.key.card == card
        packet = r.gateway.prepare(job)
        replay, _ = transport(two[1], job.step, packet.frozen, data)
        run(two, replay, **options).release(unit).execute()
        replay.finish()
    r = run(two, **options).release(unit)
    d = DraftRun(r)
    assert d.status() == "W04"
    packet = r.writing.prepare(d.job())
    text = {1: FIRST, 2: SECOND, 0: FIRST + "\n" + SECOND}[index]
    if index == 2:
        assert ("许川持有原账册" in packet.compiled.user) is not shift
        assert any(block.slot == "既发材料" and block.scope == "private" for block in r.history)
        for secret in ("今夜不走", "船主等着结账", "许川低声"):
            assert secret not in packet.compiled.user
            assert secret not in message
    replay = draft.tape(two, packet, text)
    candidate = DraftRun(run(two, replay, **options).release(unit)).execute()
    replay.finish()
    assert candidate.text == text
    run2 = run(two, **options)
    assert run2.schedule() == unit
    x = run2.extract(unit)
    assert x.schedule() == (1,)
    j = x.job(1)
    assert j.schema.key.mode == "scene" and j.scene == unit.first
    packet = x.gateway.prepare(j)
    if index == 2:
        assert "今夜不走" not in packet.compiled.user
        assert ("许川持有原账册" in packet.compiled.user) is not shift
    result = reply(1, 2) if index == 0 else reply(index)
    replay, _ = transport(two[1], 1, packet.frozen, result)
    run(two, replay, **options).extract(unit).execute(1)
    replay.finish()
    assert x.schedule() == ()
    return unit, x.result()


def test_case_H16_partial_hearing_reaches_writer_and_extractor_without_the_private_clause(two):
    from novel.writing.scenes import Scenes
    from tests.test_candidate_extract import answer, quote
    from tests.test_continue_runner import Stream
    from tests.test_scene_evidence import FIRST, SECOND, reply
    from tests.test_transfer import action

    # Both events cite the whole final paragraph. Even the action's observer
    # span is over-wide. Only the speech has a receipt for the partial words.
    paragraph = "许川说：“今夜停渡，明晨封桥。”沈禾只听到前半句，低头拢紧衣襟。"
    first = FIRST.splitlines()[0] + "\n" + paragraph
    held, _, said = reply(1)["变化"]
    said.update(
        引句=[quote(paragraph, 2)],
        附项=dict(命题="今夜停渡，明晨封桥", 听者=["沈禾"], 来源="本人发言"),
        感知者=[dict(原称="沈禾", 所见所闻="今夜停渡")],
    )
    turn = action(paragraph, "沈禾", "衣襟", "拢紧", "已拢紧")
    turn.update(引句=[quote(paragraph, 2)], 感知者=[dict(原称="沈禾", 所见所闻=paragraph)])
    cfg, svc, store, _ = two[1]
    script = Stream(cfg, svc)
    for text, msg, changes in (
        (
            first,
            "从沈禾持有原账册。接着写，跟随全知。写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。",
            answer(held, said, turn, coverage=[1, 2]),
        ),
        (SECOND, "从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。", reply(2)),
    ):
        script.expect("P08", "main", dict(给主笔的任务=msg))
        script.expect("W01", "main", release.PASS)
        script.expect("W04", "main", text)
        script.expect("V01", "scene", changes)
    runner = Scenes(script.gateway(), store, dict(release.ROLES, V01=WHO), two[2])
    result = runner.run()
    assert runner.run() == result and not script.queue and len(script.calls) == 8
    assert result.candidate.text == first + "\n" + SECOND
    for (card, _), payload, _ in script.calls[4:]:
        if card != "W01":
            assert "今夜停渡" in payload and "明晨封桥" not in payload
            assert "许川持有原账册" in payload


def test_case_H16_departed_listener_sees_no_later_conversation(two):
    r = run(two)
    _, a = one(two, 1)
    unit, b = one(two, 2)
    assert unit.prior == (a,)
    assert b.candidate.branch == a.candidate.branch and b.candidate.writer != a.candidate.writer
    assert not r.schedule()
    matched = r.assemble()
    assert run(two).assemble() == matched
    with pytest.raises(ValueError, match="scene_not_replaceable"):
        r.reopen(1)
    from novel.verify import extract

    with pytest.raises(ValueError, match="assembled_scene_requires_merge"):
        extract.Extraction(r.gateway, r.store, WHO, r.snapshot, r.root).schedule()
    assert matched.candidate.text == a.candidate.text + "\n" + b.candidate.text
    assert matched.candidate.manifest["segments"] == [a.digest, b.digest]
    assert matched.candidate.revision != b.candidate.revision
    assert len(matched.changes) == len(a.changes) + len(b.changes)
    assert all(
        q.source == matched.candidate.version.text.source
        for item in matched.changes
        for q in item.citations
    )

    def check(c):
        assert not c.execute("SELECT 1 FROM chapters").fetchone()
        assert not c.execute("SELECT 1 FROM candidate_reviews").fetchone()
        assert c.execute("SELECT count(*) FROM scene_units WHERE active").fetchone()[0] == 2

    r.db.read(check)


@pytest.mark.parametrize("two", ["全知"], indirect=True)
def test_case_H16_same_reader_can_keep_two_beats_in_one_call(two):
    _, a = one(two, 0)
    assert run(two).assemble().candidate.text == a.candidate.text


def test_case_H16_replacing_first_scene_invalidates_only_its_suffix(two):
    a, first = one(two, 1)
    b, second = one(two, 2)
    r = run(two)
    r.reopen(1)
    with pytest.raises(ValueError):
        r.extract(b).result()
    with pytest.raises(ValueError):
        r.assemble()
    new = r.schedule()
    assert new.first == 1 and new.epoch == 2 and new.parent != a.parent
    assert not new.prior
    assert (
        r.db.read(lambda c: c.execute("SELECT count(*) FROM writing_candidates").fetchone()[0]) == 2
    )

    from novel.writing.scenes import Scenes
    from tests.test_continue_runner import Stream
    from tests.test_scene_evidence import FIRST, SECOND, reply

    cfg, svc, store, _ = two[1]
    script = Stream(cfg, svc)
    for i, text, msg in (
        (
            1,
            FIRST,
            "从沈禾持有原账册。接着写，跟随全知。写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。",
        ),
        (2, SECOND, "从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。"),
    ):
        script.expect("P08", "main", dict(给主笔的任务=msg))
        script.expect("W01", "main", release.PASS)
        script.expect("W04", "main", text)
        script.expect("V01", "scene", reply(i))
    runner = Scenes(script.gateway(), store, dict(release.ROLES, V01=WHO), r.snapshot)
    updated = runner.run()
    assert runner.run() == updated and not script.queue and len(script.calls) == 8
    assert updated.candidate.manifest["segments"] != [first.digest, second.digest]
    assert updated.candidate.manifest["writer_revision"] == 4
    assert updated.candidate.text == FIRST + "\n" + SECOND


@pytest.mark.parametrize("two", ["全知"], indirect=True)
def test_case_H16_recompute_for_different_listener_or_insufficient_capacity(two):
    split = [(1, 1), (2, 2)]
    assert run(two, contexts={1: {"listener": "甲"}, 2: {"listener": "乙"}}).groups == split
    assert run(two, capacity=1).groups == split


def test_case_H15_alias_or_unresolved_identity_does_not_imply_a_voice_change():
    from types import SimpleNamespace

    from novel.writing.release.projection import _switched

    identities = {"拟议1:旅客": 1, "实体1": 1, "实体2": 2}
    chain = SimpleNamespace(_people={1, 2}, entity=identities.get)
    assert not _switched("拟议1:旅客", "实体1", chain)
    assert not _switched("拟议2:客商", "实体1", chain)
    assert not _switched("拟议1:旅客", "实体2")
    assert _switched("拟议1:旅客", "实体2", chain)
    assert _switched("实体1", "实体2")


@pytest.mark.parametrize("two", ["实体1", "全知"], indirect=True)
def test_case_H15_voice_follows_last_accepted_scene_of_current_branch(two):
    one(two, 1, capacity=1)
    scenes = run(two, capacity=1)
    unit = scenes.schedule()
    view = scenes.release(unit)._state()[1]
    assert view.viewpoint_changed is (view.viewpoint != "全知")
    if view.viewpoint_changed:
        assert all("今夜不走" not in b.text for b in view.writer_blocks)


def test_case_H16_refuse_changed_time_and_uncommitted_prior_before_dispatch(two):
    from dataclasses import replace

    one(two, 1)
    r = run(two)
    u = r.schedule()
    public = r.release(u)
    public.moment = 2
    with pytest.raises(ValueError, match="changed_scene"):
        public.job()
    public = r.release(u)
    public.segment = replace(u, prior=(replace(u.prior[0], changes=()),))
    with pytest.raises(ValueError, match="changed_predecessor"):
        public.job()
