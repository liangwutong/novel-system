"""N12 private lookback, the locked seam and an overrun of a soft target."""

from types import SimpleNamespace as S

import pytest

from tests import test_continue_runner as runner
from tests.test_continue_runner import approved as approved
from tests.test_continue_runner import assigned as assigned
from tests.test_continue_runner import base as base
from tests.test_continue_runner import comparison_for as comparison_for
from tests.test_continue_runner import first_lock as first_lock
from tests.test_continue_runner import fixture as fixture
from tests.test_continue_runner import library as library
from tests.test_continue_runner import opened as opened
from tests.test_continue_runner import ordinary_first as ordinary_first
from tests.test_continue_runner import planned as planned
from tests.test_continue_runner import ready as ready
from tests.test_continue_runner import released as released
from tests.test_continue_runner import source as source

pytestmark = pytest.mark.offline


def locked(doc, events, people):
    from novel.memory.continuity import Continuity

    return Continuity(
        frames=(doc,),
        projection=S(events=events, unresolved=[]),
        day=None,
        cutoff=(1, 1, 1),
        tail=(),
        duties=(),
        pending=(),
        _initial=(),
        _people=frozenset(people),
    )


def query(actor=1, target=2):
    return S(
        执行者=[f"实体{actor}"],
        对象=[f"实体{target}"],
        预期结果=[
            S(动作="查验", 完成标准="查清首船", 场合="渡口", 对象=[f"实体{target}"], 受众=[])
        ],
    )


def test_case_N12_three_occurrences_are_selected_by_actor_object_and_action(tmp_path):
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party
    from novel.planning.chapter.history import recall
    from tests.test_transfer import action, page

    rows = [
        action(f"沈禾在渡口第{i}次查验原账册。", "沈禾", "原账册", "查验", "已查", "待核")
        for i in range(1, 7)
    ]
    doc = page(tmp_path, transfer, rows, branch=None)
    events = [
        Event(
            i,
            1,
            1,
            1,
            row,
            (Party("主体", "沈禾", 1 if i < 6 else 4), Party("对象", "原账册", 2 if i < 6 else 5)),
        )
        for i, row in enumerate(doc.changes, 1)
    ]
    chain = locked(doc, list(reversed(events)), {1, 4})
    selected = recall(None, chain, (query(),), 1)
    assert [q.spans[0].paragraph for _, q in selected] == [1, 4, 5]
    assert all(doc.version.verify(q) and "查验" in q.quote for _, q in selected)
    assert not recall(None, chain, (query(7, 8),), 7)


def test_case_N12_reunion_recovers_both_sides_without_merging_namesakes(tmp_path):
    from novel.planning.chapter.history import recall
    from tests.test_voice import meeting

    index, _ = meeting(tmp_path)
    result = recall(index.snapshot, index.chain, (query(target=3),), 1)
    text = "".join(q.quote for _, q in result)
    assert "许先生" in text and "清点行李" in text and "改走陆路" in text
    assert "半信半疑" in text
    assert "任渡口掌柜" not in text and "继任" not in text


@pytest.mark.parametrize("written,fixed", [(1900, False), (3800, True), (11000, False)])
def test_case_N12_trajectory_combines_pending_story_and_actuals(written, fixed):
    from novel.planning.chapter.history import pressure

    volumes = [S(首章=1, 末章=4, 篇幅=8000), S(首章=5, 末章=5, 篇幅=2000)]
    actions = {1: S(行动=S(简称="交账")), 2: S(行动=S(简称="过江"))}
    old = S(
        index=1,
        book=S(proposal=S(分卷草案=volumes), layout=S(target=10000), graph=S(actions=actions)),
    )
    note = pressure(old, (written,), actual=((1, 1),), fixed=fixed)
    assert note["本卷已写"] == written and note["已发生"] == [("交账", 1)]
    assert note["待展开"] == ["过江"] and "建议本章" not in note
    assert "不得按字数比例" in note["处理"] and volumes[0].末章 == 4


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_pending_is_private_planning_evidence_not_a_new_writer_fact(
    first_lock, opened, library
):
    from tests.test_candidate_extract import quote

    run, script = runner.story(opened, first_lock, library)
    pending = "等待船过桥"
    last = "沈禾攥着缆绳，仍等渡船穿过桥洞。"
    i = next(i for i, (key, _, _) in enumerate(script.queue) if key[0] == "W04")
    key, text, required = script.queue[i]
    script.queue[i] = (key, text + "\n" + last, required)
    answer = next(answer for key, answer, _ in script.queue if key[0] == "V01")
    answer["覆盖范围"] = [1, 2]
    answer["未完"] = [
        dict(
            事项=pending,
            在场者=["沈禾"],
            已到哪一步="手里攥着缆绳",
            引句=[quote(last, 2)],
        )
    ]
    state = run.run(through=3)
    assert state.snapshot.last_chapter == 3 and not script.queue
    after = [(k, msg) for (k, _), msg, _ in script.calls[-7:]]
    assert [k for k, msg in after if pending in msg] == ["P07", "P02"]
    assert last in after[0][1] and last in after[1][1]
    assert "近次" in after[0][1] and runner.line(1) in after[0][1]
    assert all(runner.line(1) not in msg for k, msg in after if k in ("P08", "W04"))


@pytest.fixture
def soft_book(monkeypatch):
    from novel.bootstrap import intake

    submit = intake.submit
    plan = runner.volume.parent.plan

    def unsized(*args, **kwargs):
        kwargs["chapters"] = None
        return submit(*args, **kwargs)

    def short():
        result = plan()
        result["分卷草案"][0]["篇幅"] = 60
        return result

    monkeypatch.setattr(intake, "submit", unsized)
    monkeypatch.setattr(runner.volume.parent, "plan", short)


@pytest.mark.usefixtures("soft_book", "released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_soft_limit_does_not_drop_optional_work(first_lock, opened, library):
    run, script = runner.story(opened, first_lock, library)
    state = run.run(through=3)
    assert state.snapshot.last_chapter == 3 and not script.queue
    roles = [k for (k, _), text, _ in script.calls if "不得按字数比例" in text]
    assert roles == ["P03", "P07", "P02", "P07", "P02"]
    assert "查清3号船" in state.frames[-1].version.locate(1, runner.line(3)).unique().quote


def test_case_N12_renamed_method_recovers_the_completed_result_and_adjacent_cost(tmp_path):
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party
    from novel.planning.chapter.history import recall
    from tests.test_candidate_extract import statement
    from tests.test_transfer import action, page

    result = "查清1号船"
    rows = [
        action("沈禾翻过原账册，在渡口查清1号船。", "沈禾", "原账册", "翻看", "已查", result),
        dict(
            statement(line="沈禾交了仅剩的一文钱。"),
            种类="资源",
            对象="钱",
            前态="一文",
            后态="用尽",
            感知者=[],
            附项=dict(批次="甲", 保管处="渡口", 单位="文", 增减量="-1", 适用范围="查册"),
        ),
        action("沈禾换了本副册，也查清1号船。", "沈禾", "副册", "复核", "已查", result),
    ]
    doc = page(tmp_path, transfer, rows, branch=None)
    events = [
        Event(i, 1, 1, 1, row, (Party("主体", "沈禾", 1), Party("对象", row.item.对象, i + 1)))
        for i, row in enumerate(doc.changes, 1)
    ]
    chain = locked(doc, events, {1})
    a = query()
    a.预期结果[0].完成标准 = result
    recalls = recall(None, chain, (query(8, 9), a), 1)
    assert [q.spans[0].paragraph for _, q in recalls] == [1, 2]
    assert "A2" in recalls[0][0] and "同结果" in recalls[0][0]
    assert "资源" in recalls[1][0] and "一文钱" in recalls[1][1].quote
    assert all(doc.version.verify(q) for _, q in recalls)
    # A different formulation of both fields still has the same people, object and location.
    a.预期结果[0].完成标准 = "确认首船已靠岸"
    near = recall(None, chain, (a,), 1)
    assert [q.spans[0].paragraph for _, q in near] == [1, 2]
    assert "同场" in near[0][0] and "同结果" not in near[0][0]


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_same_method_new_cost_survives_interrupted_planning(first_lock, opened, library):
    from novel.core.runtime import Phase
    from novel.workflow.continue_book.run import Continuation
    from tests.integration.mi.verify import CHAPTER, boundary
    from tests.test_candidate_extract import quote
    from tests.test_volume_boundary import LAST, story

    run, script = story(opened, first_lock, library)
    i = next(i for i, (k, _, _) in enumerate(script.queue) if k[0] == "W04")
    key, _, required = script.queue[i]
    cost = "沈禾拿最后一张船票抵了查验费，这才在原账册上查清2号船。"
    script.queue[i] = key, cost, required
    extract, reply, _ = script.queue[i + 1]
    reply["变化"][0]["引句"] = [quote(cost)]
    script.queue[i + 1] = extract, reply, (cost,)
    checkpoint = run.run(through=2)
    clock = opened[1][1][3]

    def crash(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "chapter_schedule":
            raise RuntimeError("scheduled")

    clock.pause = crash
    with pytest.raises(RuntimeError, match="scheduled"):
        run.run(boundary=True)
    clock.pause = lambda _: None
    resumed = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    end = resumed.run(boundary=True)
    assert end.frames[1].receipt == checkpoint.receipt.receipt_id
    assert [key[0] for key, _, _ in script.calls[2:]] == CHAPTER * 3 and not script.queue
    for _, message, _ in script.calls[-7:-5]:
        assert "A1" in message and "新代价" in message and cost in message
    assert all(
        cost not in message for key, message, _ in script.calls[-5:] if key[0] in ("P08", "W04")
    )
    boundary(resumed, end, (runner.line(1), cost, runner.line(3), LAST), replacements=0)
