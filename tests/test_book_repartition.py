"""D09. A new partition needs a complete local scope and a fresh book approval."""

from copy import deepcopy

import pytest

from novel.bootstrap import intake
from novel.gateway.dispatch import DispatchError
from novel.planning.book.protocol import Proposal, Review, revision
from tests import test_planning_book as sample
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline


def plans():
    original = sample.plan()
    volume = original["分卷草案"][0]
    delivery = volume["关键行动"][0]
    delivery["最迟核对处"] = "第2章"
    search = deepcopy(delivery)
    search.update(行动=dict(简称="查船", 描述="沈禾查验船名。"), 依据=["记录1"], 最迟核对处="第1章")
    search["预期结果"][0].update(动作="查验", 完成标准="查明船名")
    volume.update(末章=2, 关键行动=[search, delivery])
    original["要求落实表"][0].update(起章=2, 止章=2)
    changed = deepcopy(original)
    changed["分卷草案"] = [
        dict(volume, 末章=1, 交接="认出约定的船", 关键行动=[search]),
        dict(volume, 首章=2, 末章=3, 起点="去船上寻人", 关键行动=[delivery]),
    ]
    changed["要求落实表"][0]["准备章位"] = [1]
    return original, changed


def result(*, revise):
    data = sample.review()
    rows = data["核对项"]
    rows.insert(1, dict(rows[1], 原句="沈禾查验船名。", 计划落点="查船"))
    rows[-1]["编号"] = 2
    if revise:
        data["结论"] = "定点改计划"
        for row in rows:
            row["判定"] = "缺口"
        data["处理范围"].update(
            受影响行动=[1, 2], 受影响要求=[3], 断处="相遇前缺准备", 最小改处="分卷写查船和交账"
        )
    return data


@pytest.mark.parametrize("fixed", [None, 2])
def test_case_D09_repartition_before_adoption_needs_a_new_trial_and_review(
    fixed, request, monkeypatch, comparison_for
):
    submit = intake.submit

    def submit_book(*args, **kwargs):
        kwargs["chapters"] = fixed
        return submit(*args, **kwargs)

    monkeypatch.setattr(intake, "submit", submit_book)
    case = request.getfixturevalue("ready")
    book, (cfg, svc, store, _), gw, before = case
    old, new = plans()
    sample.send(case, "P01", "main", old)
    worker = sample.send(case, "P02", "book", result(revise=True))
    assert worker.status() == "replan"
    if fixed:
        with pytest.raises(DispatchError):
            sample.send(case, "P01", "replan", new)
        assert gw.committer.current() == before
        return
    worker = sample.send(case, "P01", "replan", new)
    assert worker.status() == "review" and worker.trial().problem.layout.ends == (1, 3)
    with pytest.raises(ValueError, match="approval_required"):
        worker.candidate()
    port = comparison_for(store, svc.book, cfg.subject)
    worker = sample.send(case, "P02", "book", result(revise=False), comparison=port)
    assert worker.candidate().graph.version == 2
    receipt = worker.adopt()
    adopted = svc.db.read(lambda c: book.results(c, receipt.actual))
    assert adopted.proposal.model_dump() == new and adopted.layout.ends == (1, 3)


def test_case_D09_only_the_named_contiguous_volumes_can_change_shape():
    before, after = plans()
    for proposal in (before, after):
        last = proposal["分卷草案"][-1]
        last["末章"] = 3
        follow = deepcopy(last["关键行动"][-1])
        follow["行动"].update(简称="返程", 描述="沈禾回到渡口。")
        proposal["分卷草案"].append(dict(last, 首章=4, 末章=4, 起点="交账完成", 关键行动=[follow]))
    decision = Review.model_validate(result(revise=True))
    old, new = Proposal.model_validate(before), Proposal.model_validate(after)
    revision(old, decision, new)
    revision(new, decision, old)
    partial = result(revise=True)
    partial["处理范围"]["受影响行动"] = [1]
    # A requirement number alone cannot authorize moving its action to another volume.
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, Review.model_validate(partial), new)
    changed = deepcopy(after)
    changed["分卷草案"][-1]["交接"] = "另改后卷"
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, decision, Proposal.model_validate(changed))
    after["要求落实表"][0]["原句"] = "许川可以请人代收。"
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, decision, Proposal.model_validate(after))
    before["分卷草案"][0]["关键行动"].reverse()
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, decision, Proposal.model_validate(before))


def test_case_D09_changed_blocks_cannot_jump_over_an_unaffected_volume():
    def proposal(ends):
        plan = sample.plan()
        volumes = plan["分卷草案"]
        start = 1
        base = volumes.pop()
        for i, end in enumerate(ends, 1):
            a = deepcopy(base["关键行动"][0])
            a["行动"]["简称"] = f"来客{i}"
            volumes.append(dict(base, 首章=start, 末章=end, 关键行动=[a]))
            start = end + 1
        return Proposal.model_validate(plan)

    data = result(revise=True)
    data["处理范围"]["受影响行动"] = [4, 5]
    old = proposal([1, 3, 4, 5, 7])
    revision(old, Review.model_validate(data), proposal([1, 3, 4, 6, 7]))
    data["处理范围"]["受影响行动"] = [1, 2, 4, 5]
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, Review.model_validate(data), proposal([2, 3, 4, 6, 7]))
