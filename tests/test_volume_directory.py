"""D10. The window's responsibility, action and requirement numbers are separate."""

import pytest

from novel.bootstrap.database import book_database
from novel.gateway.dispatch import DispatchError
from novel.planning.volume import VolumePlan
from novel.prompts.compile.model import canonical
from novel.workflow.lease import LeaseService
from tests import test_story_intake as script
from tests.test_active_intake import commission as commission
from tests.test_active_story_planning import staged as staged

pytestmark = pytest.mark.offline


def test_case_D10_local_only_no_wider_edits():
    from copy import deepcopy

    from novel.planning.volume.ledger import Turn
    from novel.planning.volume.protocol import Proposal, local_conditions, restatement

    first = script.book.plan()["分卷草案"][0]["关键行动"][0]
    second = deepcopy(first)
    second["行动"]["简称"] = "查验"
    second["前提"] = [[dict(引用="结果:交账:1", 条件="许川收讫")]]
    before = dict(
        真实起点=dict(来源="开篇", 收据="书", 依据记录=[], 依据原句=[]),
        本卷问题与各方选择=dict(问题="查什么", 各方=[]),
        近期行动=[dict(章号=1, 有序行动=[first, second], 承接=[])],
        远期条件=[],
        私有披露安排=[],
        预期卷末=dict(阶段结果=[], 未完目标=[], 后续可用条件=[]),
    )

    def source():
        return Turn(
            dict(mode="main", volume_index=True),
            Proposal.model_validate(before),
            dict(next="pending", trial=dict(联合=["卷内使用条件2"], 待查=[])),
            "plan",
            1,
        )

    turn = source()
    assert len(local_conditions(turn)) == 1
    restatement(turn, turn.value)
    after = deepcopy(before)
    amended = after["近期行动"][0]["有序行动"][1]
    amended["前提"][0][0]["条件"] = "无"
    amended["行动"]["描述"] = "改由他人查验"
    with pytest.raises(ValueError, match="revision_scope"):
        restatement(turn, Proposal.model_validate(after))
    second["前提"].append([dict(引用="记录1", 条件="无")])
    assert not local_conditions(source())
    second["前提"] = [[dict(引用="记录1", 条件="使用时仍由本人持有")]]
    assert not local_conditions(source())
    second["前提"] = [[dict(引用="结果:查验:1", 条件="提前查验")]]
    assert not local_conditions(source())


@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
def test_case_D10_window_prerequisites_keep_evidence(staged):
    from copy import deepcopy

    from novel.workflow import graph

    cfg, book, rt, tape, calls, queued, run = staged
    plan = script.book.plan()
    action = plan["分卷草案"][0]
    action.update(末章=600, 篇幅=1500000)
    rt.clock.seconds += 65
    tape.expect("P01", "main", plan)
    tape.expect("P02", "book", script.book.review())
    assert run("D09")["stage"] == "D09"
    with book_database(cfg, book) as db:
        case = (None, (cfg, LeaseService(db, rt), None, None), None, tape.opened)
        proposal = script.volume.draft((None, case, None, None), 3)
    original = deepcopy(proposal)
    rows = [c["有序行动"][0] for c in original["近期行动"]]
    deps = ("许川收到了原账册", "查清2号船")
    for i, phrase in enumerate(deps, 1):
        rows[i]["前提"] = [[dict(引用="结果:" + rows[i - 1]["行动"]["简称"] + ":1", 条件=phrase)]]
    fixed = deepcopy(original)
    for ch in fixed["近期行动"][1:]:
        ch["有序行动"][0]["前提"][0][0]["条件"] = "无"
    tape.expect("P03", "main", original)
    tape.expect("P03", "replan", fixed, "逐条判断", "结果:交账:1", "许川收到了原账册")
    report = script.volume.review(fixed)
    tape.expect("P02", "volume", report, "原条件", "许川收到了原账册")
    with pytest.raises(DispatchError) as error:
        run("D10")
    assert error.value.diagnostic == "unreviewed_condition" and not queued
    assert run("D10", send=False)["stage"] == "D09"
    for row, phrase in zip(report["核对项"][-2:], deps, strict=True):
        row["必要前提"] = [phrase]
    tape.expect("P02", "volume", report, "本轮逐项重核")
    assert run("D10")["stage"] == "D10" and not queued
    count = len(calls)
    assert run("D10")["stage"] == "D10" and len(calls) == count
    with book_database(cfg, book) as db:
        from novel.planning.volume import results

        adopted = db.read(lambda c: results(c, graph.head(c, book)))
        assert [a.前提[0][0].引用 for a in adopted.proposal.actions()[1:]] == [
            "结果:交账:1",
            "结果:查验2:1",
        ]


@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
@pytest.mark.parametrize("legacy", [False, True])
def test_case_D10_active_window_review_directory(staged, monkeypatch, legacy):
    cfg, book, rt, tape, calls, queued, run = staged
    plan = script.book.plan()
    volume = plan["分卷草案"][0]
    volume.update(末章=600, 篇幅=1_500_000)
    action = volume["关键行动"][0]
    action["最迟核对处"] = "第4章"
    plan["要求落实表"][0].update(起章=4, 止章=4)
    extra = script.book.step("查验船票", deadline="第2章", result=("核验",))
    extra["依据"] = ["拟议"]
    volume["关键行动"].append(extra)
    review = script.book.review()
    review["核对项"].append(
        dict(review["核对项"][1], 编号=2, 计划落点="查验船票", 原句=extra["行动"]["描述"])
    )
    rt.clock.seconds += 65
    tape.expect("P01", "main", plan)
    tape.expect("P02", "book", review)
    assert run("D09")["stage"] == "D09"
    with book_database(cfg, book) as db:
        case = (None, (cfg, LeaseService(db, rt), None, None), None, tape.opened)
        proposal = script.volume.draft((None, case, None, None), 3, prep=True)
    proposal["近期行动"][1]["承接"] = [dict(责任号=2, 行动="验票")]
    local = dict(extra, 行动=dict(extra["行动"], 简称="验票"), 依据=["上案:1:2:1"])
    proposal["近期行动"][1]["有序行动"] = [local]
    proposal["远期条件"] = [dict(责任号=1, 准备结果="带原件到渡口", 最迟核对章=4)]
    report = script.volume.review(proposal)
    if legacy:
        enqueue = VolumePlan._enqueue

        def interrupt(self, inputs, turns, scope):
            scope.pop("volume_index", None)
            enqueue(self, inputs, turns, scope)
            raise InterruptedError("frozen")

        with monkeypatch.context() as patch:
            patch.setattr(VolumePlan, "_enqueue", interrupt)
            with pytest.raises(InterruptedError, match="frozen"):
                run("D10")
        tape.expect("P03", "main", proposal)
    else:
        invalid = proposal | {"真实起点": proposal["真实起点"] | {"收据": "未核收据"}}
        tape.expect("P03", "main", invalid)
        with pytest.raises(DispatchError) as exc:
            run("D10")
        assert exc.value.diagnostic == "wrong_start" and not queued
        assert run("D10", send=False)["stage"] == "D09"
        tape.expect(
            "P03",
            "main",
            proposal,
            "承接依据目录",
            "本轮逐项重核",
            "开篇可用原句",
            "远期可选区间",
            "上案:1:1:1",
            '"责任2":["上案:1:2:1"]',
            '"实体1":["沈禾"]',
        )
    # This fixture normally uses the first near duty as its user-specified landing.
    # Here the near duty is autonomous and only the remote duty carries requirement 3.
    report["核对项"][0]["计划落点"] = "责任1"
    directory = [
        {k: row[k] for k in ("类别", "编号", "原句", "计划落点")} for row in report["核对项"]
    ]
    assert directory[0]["编号"] == 3 and directory[0]["计划落点"] == "责任1"
    if not legacy:
        report["核对项"][0]["计划落点"] = "交账"
    tape.expect("P02", "volume", report, "本卷核对清单", canonical(directory), canonical(action))
    if legacy:
        assert run("D10")["stage"] == "D10"
    else:
        with pytest.raises(DispatchError) as exc:
            run("D10")
        assert exc.value.diagnostic == "incomplete_review"
        count = len(calls)
        assert run("D10", send=False)["stage"] == "D09" and len(calls) == count
        report["核对项"][0]["计划落点"] = "责任1"
        tape.expect("P02", "volume", report, "本卷核对清单", "本轮逐项重核")
        assert run("D10")["stage"] == "D10"
        count = len(calls)
        assert run("D10")["stage"] == "D10" and len(calls) == count
    assert not queued
