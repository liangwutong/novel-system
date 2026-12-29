"""N09. The approval flag may locate, never imply, a completed result."""

from types import SimpleNamespace

import pytest

from novel.planning.actions.evidence import identified

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "actual,accepted",
    [
        ("查清1号船已靠岸", True),
        ("查清一号船已抵岸", True),
        ("查清一号船仍未靠岸", False),
        ("查清一号船已离港", False),
        ("查清二号船已靠岸", False),
        ("查清01号船已靠岸", False),
        ("听说一号船已靠岸", False),
        ("查清一号船可能靠岸", False),
        ("查清一号船已靠岸又离港", False),
    ],
)
def test_case_N09_contrary_results_are_not_certified_by_a_pointer(actual, accepted):
    item = SimpleNamespace(
        种类="行动", 后态="已确认", 附项=SimpleNamespace(动作="查验", 地点="渡口", 结果=actual)
    )
    out = SimpleNamespace(动作="查验", 场合="渡口", 完成标准="查清一号船已靠岸")
    for explicit in (False, True):
        assert identified(item, out, explicit=explicit) is accepted
        item.后态 = "尚未完成"
        assert not identified(item, out, explicit=explicit)
        item.后态 = "已确认"
    out.完成标准 = "门已打开"
    item.附项.结果 = "门已关闭"
    assert not identified(item, out, explicit=True)


@pytest.mark.parametrize(
    "actual,verb,standard,passed",
    [
        ("打开", "打开", "正门已打开", True),
        ("已经", "打开", "正门已打开", True),
        ("待定", "打开", "正门已打开", False),
        ("听说", "打开", "正门已打开", False),
        ("听说", "听闻", "听闻正门已打开", True),
        ("听说", "获知", "听闻正门已打开", False),
        ("代劳", "打开", "正门已打开", False),
        ("错门", "打开", "正门已打开", False),
        ("后态矛盾", "打开", "正门已打开", False),
        ("原称", "打开", "正门已打开", True),
    ],
)
def test_case_E08_proved_gate_requires_current_actor_object_and_kind(
    tmp_path, monkeypatch, actual, verb, standard, passed
):
    """Isolate E08 with a real located extraction, E02 projection and intentionally wrong V02."""
    from types import SimpleNamespace as S

    from novel.commit.preflight.events import observed
    from novel.memory import transfer
    from novel.verify.review.protocol import Change
    from tests.test_preflight_identity import record
    from tests.test_transfer import action, page

    who = {"代劳": "严骥", "原称": "阿岚"}.get(actual, "孟岚")
    what = "偏门" if actual == "错门" else "正门"
    result = {"已经": "正门已经打开", "待定": "正门仍未打开"}.get(actual, "正门已打开")
    text = f"{who}按下铜钮，{what}应声而开。"
    row = action(
        text, who, what, "打开", "正门仍未打开" if actual == "后态矛盾" else "入口敞开", result
    )
    row["附项"]["地点"] = "山寺"
    if actual == "听说":
        text = "孟岚听人讲正门开了，仍旧半信半疑。"
        from tests.test_candidate_extract import quote

        row.update(
            种类="知情",
            后态="听闻正门已打开",
            引句=[quote(text)],
            附项=dict(命题="正门已打开", 途径="转告", 态度="存疑"),
        )
    chapter = page(tmp_path, transfer, [row])
    assert len(chapter.changes) == 1
    aliases = {"孟岚": 1, "正门": 2, "严骥": 3, "偏门": 4, "阿岚": 1}
    basis = transfer.Basis("舟", {x: (f"实体{n}",) for x, n in aliases.items()}, (), (), ())
    view = transfer.project(basis, provisional=chapter, branch="甲")
    monkeypatch.setattr(transfer, "trial", lambda *_: view)
    snap = S(last_chapter=0, book_id="舟")
    outcome = S(完成标准=standard, 场合="山寺", 动作=verb, 对象=["实体2"], 受众=[])
    act = S(
        依据=["上案:2:1:1", "上案:1:1:1", "A1"],
        行动=S(简称="验门"),
        执行者=["实体1"],
        对象=["实体2"],
        预期结果=[outcome],
    )
    book = S(graph=S(version=1, actions={1: act}), proposal=S(要求落实表=[S(要求号=1, 结果项=1)]))
    unit = S(章号=1, 承接=[S(责任号=1, 行动="验门")])
    duty = S(kind="承接", action=1, id=1, low=1, high=1, requirements=[1])
    volume = S(
        book=book, graph=S(version=2, actions={1: act}), duties=[duty], proposal=S(近期行动=[unit])
    )
    plan = S(
        graph=S(memory=S(records=[record(k, v) for k, v in aliases.items()]), actions={1: act}),
        position=S(volume=volume, requirements=[1]),
        proposal=S(必要结果及依据=[act]),
        task=1,
        chapter=1,
        receipt=2,
        branch="甲",
        permit=None,
    )
    doc = S(version=chapter.version, parent=1, chapter=1, branch="甲", manifest={"plan": 2})
    issues = [S(id=1, target="行动1结果1"), S(id=2, target="委托1")]
    decisions = [
        S(项号=i.id, 判定="通过", 依据=[Change(类型="变化", 编号=1)], 原句=[S(段号=1, 引句=text)])
        for i in issues
    ]
    chain = S(
        snapshot=snap,
        status="passed",
        receipt=3,
        store=None,
        context=S(terminal=False, issues=issues),
        aggregate=S(candidate=doc, changes=chapter.changes, doubts=()),
        verdict=S(逐项裁定=decisions),
    )
    evidence = {}
    if passed:
        assert observed(None, snap, plan, chain, None, evidence=evidence) == ((1, 1),)
        assert evidence == {(1, 1): (1,)}
    else:
        with pytest.raises(ValueError, match="unproved_action"):
            observed(None, snap, plan, chain, None, evidence=evidence)
        assert not evidence


def test_case_N09_speech_commitment_and_fulfilment_are_separate():
    from novel.verify.extract.protocol import Agreed, Said
    from tests.test_candidate_extract import statement

    data = statement(line="顾云答应明日归还功法。")
    data.update(主体="顾云", 对象="功法", 感知者=[], 后态="已承诺归还")
    pledge = Agreed.model_validate(data)
    expected = SimpleNamespace(动作="承诺", 完成标准="已承诺归还")
    assert identified(pledge, expected)
    expected.动作 = "归还"
    assert not identified(pledge, expected, explicit=True)
    data.update(种类="言语", 后态="承认落败", 附项=dict(命题="落败", 听者=[], 来源="本人"))
    stated = Said.model_validate(data)
    expected.完成标准 = "承认落败"
    expected.动作 = "承认"
    assert identified(stated, expected)
    expected.动作 = "落败"
    assert not identified(stated, expected, explicit=True)


def test_case_E08_quoted_rumour_is_not_a_physical_accomplishment(tmp_path):
    from novel.memory import transfer
    from tests.test_transfer import action, page

    rows = [
        action(line, "崔越", "正门", "打开", "敞开", "正门已打开")
        for line in ("崔越听说正门已打开。", "先前只是听说。崔越亲手移开门闩，正门已打开。")
    ]
    (fact,) = page(tmp_path, transfer, rows).changes
    assert fact.key == (1, 2)


def test_case_N09_ability_result_and_postcondition_must_agree():
    event = SimpleNamespace(
        种类="能力",
        对象="剑诀",
        后态="剑诀尚未掌握",
        附项=SimpleNamespace(阶段="掌握", 结果="剑诀已掌握", 环境="石室"),
    )
    goal = SimpleNamespace(动作="掌握", 场合="石室", 完成标准="剑诀已经掌握")
    assert not identified(event, goal)
    event.后态 = "已掌握"
    assert identified(event, goal)


def test_case_E08_recheck_only_the_occurrence_supported_by_full_quotes(tmp_path):
    from novel.memory import transfer
    from novel.verify.review.judgment import recheck_results
    from tests.test_transfer import action, page

    row = "铜闩滑落，崔越从推开的正门望见天光。"
    unrelated = "崔越又把侧门推开。"
    ch = page(
        tmp_path,
        transfer,
        [
            action(row, "崔越", "正门", "打开", "已开", "入口敞开"),
            action(unrelated, "崔越", "侧门", "打开", "已开", "正门已打开"),
        ],
    )
    decision = SimpleNamespace(依据=[], 原句=[SimpleNamespace(段号=1, 引句=row)])
    issue = SimpleNamespace(
        id=1, kind="结果", outcome=SimpleNamespace(动作="打开", 场合="渡口", 完成标准="正门已打开")
    )
    packet = SimpleNamespace(
        issues=[issue],
        aggregate=SimpleNamespace(candidate=ch, changes=ch.changes),
        changes=dict(enumerate(ch.changes, 1)),
    )
    verdict = SimpleNamespace(逐项裁定=[decision])
    assert recheck_results(packet, verdict) == {1}
    issue.outcome.完成标准 = "入口敞开"
    assert not recheck_results(packet, verdict)


def test_case_E08_two_sentences_must_both_be_covered(tmp_path):
    from dataclasses import replace

    from novel.memory import transfer
    from novel.verify.review.judgment import result_sources
    from novel.verify.review.protocol import Change
    from tests.test_transfer import action, page

    first, second = "黄钺将军令递进窗去。", "那面拦路的旗便撤了。"
    ch = page(
        tmp_path, transfer, [action(first + second, "黄钺", "军令", "出示", "已放行", "已放行")]
    )
    both = tuple(ch.version.locate(1, t).unique() for t in (first, second))
    rows = (replace(ch.changes[0], citations=both),)
    d = SimpleNamespace(
        依据=[Change(类型="变化", 编号=1)], 原句=[SimpleNamespace(段号=1, 引句=second)]
    )
    assert result_sources(ch, rows, d) == ({1}, set())
    d.原句.append(SimpleNamespace(段号=1, 引句=first))
    assert result_sources(ch, rows, d) == ({1}, {1})
