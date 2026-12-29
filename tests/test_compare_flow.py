"""H08. Exercise D10 → simultaneous planning → frozen A02 → adoption."""

import pytest

from novel.core.rights import Receiver
from novel.workflow import graph
from tests import test_planning_chapter as chapter
from tests.integration.learning.replay import Script
from tests.test_alternatives_chain import source as source
from tests.test_gateway_approval import ALLOW, REVIEWER
from tests.test_proposals_flow import alternate, build
from tests.test_proposals_flow import comparison_for as comparison_for
from tests.test_proposals_flow import fixture as fixture
from tests.test_proposals_flow import opened as opened
from tests.test_proposals_flow import ready as ready

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


def vote(word="难分", *, stop=None):
    entry = dict(行动序号=1, 依据=["共01"])
    data = dict(
        决定=word,
        关键差别=dict(甲=entry, 乙=entry, 取舍="人物所用的办法让后果不同"),
        要保住的地方=["保留沈禾认船的本领"],
        放弃的东西=["不再写旧办法的细枝末节"],
    )
    if stop:
        data["共同停点"] = stop
    return data


def commission(opened, *, same=False, trial=False, decline=False):
    from novel.planning.compare import Compare

    fork, script = build(opened)
    if not decline:
        alternative = alternate(script)
        if same or trial:
            alternative["比较项"]["停点"] = "目送渡船"
        if same:
            alternative["比较项"]["后续影响"] = []
            a = script.answers["P07"]["必要结果及依据"][0]
            alternative["比较项"]["行动序列"][0].update(行动=a["行动"]["描述"], 本书依据=a["依据"])
        script.answers["A01"] = alternative
    fork.run()
    p = fork.plan
    user = Script(script.cfg, script.service)
    p.gateway = user.gateway()
    p.receivers = {
        **p.receivers,
        "W01": REVIEWER,
        "A02": Receiver("A02", "deepseek", "cn", 0, False, False),
    }
    data = script.answers["P07"].copy()
    del data["比较项"]
    return Compare(fork), user, data


def test_case_H08_change_method_merge_once_then_review(opened):
    from novel.planning.compare import Compare

    flow, script, data = commission(opened)
    first = flow.schedule()
    assert first in (0, 1) and flow.schedule() == first
    script.expect("A02", "main", vote("取乙" if first == 0 else "取甲"))
    decision = flow.decide()
    assert decision.status == "alternative" and Compare(flow.fork).decide() == decision
    assert "私有初拟" not in script.calls[0][1] and "船主等着结账" not in script.calls[0][1]
    data["当章作用"] = "借数船试探艄公"
    data["必要结果及依据"][0]["行动"]["描述"] = "沈禾边看绳结边打听船号"
    data["场次与候选材料编号"][0]["停点"] = "数完最后一船"
    script.expect("W01", "main", dict(条目=[ALLOW]))
    script.expect("P07", "merge", data, "缆绳", "保留沈禾认船的本领")
    script.expect("P02", "chapter", chapter.report(data))
    saved = flow.adopt()
    assert Compare(flow.fork).adopt() == saved
    assert not script.queue and len(script.calls) == 4
    assert "不再写旧办法的细枝末节" not in script.calls[2][1]
    p = flow.fork.plan
    result = p.db.read(lambda c: chapter_result(c, saved.actual))
    assert result.proposal.当章作用 == "借数船试探艄公"
    assert "艄公可能听出" not in result.proposal.model_dump_json()
    assert p.db.read(lambda c: graph.current(c, p.book, result.task)["acceptance"]) == "P08"


def chapter_result(c, s):
    from novel.planning.chapter import results

    return results(c, s)


@pytest.mark.parametrize("mode", ["same", "decline", "original", "tie", "timeout"])
def test_case_H08_only_verified_original_survives_without_merge(opened, mode):
    flow, script, data = commission(opened, same=mode == "same", decline=mode == "decline")
    first = flow.schedule()
    if mode in ("same", "decline"):
        assert first is None
    elif mode == "timeout":
        script.runtime.clock.seconds += 601
    else:
        script.expect(
            "A02", "main", vote("难分" if mode == "tie" else ("取甲" if first == 0 else "取乙"))
        )
    script.expect("P02", "chapter", chapter.report(data))
    assert flow.adopt().successors
    assert not script.queue and [k[0] for k, _, _ in script.calls].count("P02") == 1


def test_case_H08_unverified_vote_not_used(opened):
    flow, script, _ = commission(opened)
    assert flow.schedule() is not None
    raw = vote()
    raw["关键差别"]["甲"]["依据"] = ["共99"]
    script.expect("A02", "main", raw)
    assert flow.decide().status == "review"
    assert not script.queue and not flow.fork.plan._adoption()


def test_case_H08_trial_is_parked_before_review_or_reading(opened):
    flow, script, _ = commission(opened, trial=True)
    script.expect("A02", "main", vote("交章内试写", stop="目送渡船"))
    outcome = flow.decide()
    assert outcome.status == "trial" and outcome.stop == "目送渡船"
    with pytest.raises(ValueError, match="trial_required"):
        flow.adopt()
    assert len(script.calls) == 1
    assert not flow.fork.plan._adoption()


@pytest.mark.parametrize("independent", [True, False])
def test_case_H08_read_once_then_commit_the_actual_reviewed_version(opened, tmp_path, independent):
    from novel.planning.chapter import ledger
    from novel.planning.compare import Compare
    from novel.planning.compare.reading import Reading
    from tests import test_alternatives_chain as prior
    from tests.test_compare_reading import examples, prepared

    fork, desk, tape, initial = prepared(opened, tmp_path, independent=independent)
    p = fork.plan
    tape.frames = [(("L04", "main"), prior.q.SAMPLE), prior.APPROVE]
    study = Reading(fork, desk)
    raw = study.request()
    assert raw and not tape.frames
    data = initial.copy()
    data.pop("比较项", None)
    data["当章作用"] = "听出船号背后的疑点"
    a = data["必要结果及依据"][0]
    a["行动"]["描述"] = "沈禾逐一问船离岸时刻，再回看名册"
    with examples(tmp_path, raw, fork, tape) as sample:

        def pick(q):
            assert q == raw
            return sample

        flow = Compare(fork, reading=study, read=pick)
        tape.frames = [
            prior.APPROVE,
            (("P07", "merge"), data),
            (("P02", "chapter"), chapter.report(data)),
        ]
        saved = flow.adopt()
        assert not tape.frames and flow.adopt() == saved
        proposal = p.db.read(lambda c: ledger.results(c, saved.actual))
        assert proposal.proposal.当章作用 == data["当章作用"]

        def check(c):
            selected = c.execute("SELECT proposal,review FROM chapter_plan_adoptions").fetchone()
            assert tuple(selected) == ((1, 2) if independent else (2, 3))
            links = c.execute(
                """SELECT u.adoption FROM learning_uses u JOIN chapter_merges m USING(book_id,packet)"""
            ).fetchall()
            assert len(links) == 1 and links[0][0] and "合流稿" in links[0][0]
            assert c.execute("SELECT count(*) FROM chapter_merges").fetchone()[0] == 1

        p.db.read(check)


def test_case_H08_original_lost_qualification_after_vote(opened):
    flow, script, _ = commission(opened)
    first = flow.schedule()
    script.expect("A02", "main", vote("取乙" if first == 0 else "取甲"))
    assert flow.decide().status == "alternative"
    flow.qualify = lambda i, c, direction, n, path: direction != flow.pair.original
    with pytest.raises(ValueError, match="no_eligible_route"):
        flow.adopt()
    assert len(script.calls) == 1 and not flow.plan._adoption()


@pytest.mark.parametrize("failure", ["wrong_stop", "malformed", "replan"])
def test_case_H08_rejected_merge_rechecks_only_original(opened, failure):
    from copy import deepcopy

    from novel.planning.compare import Compare

    flow, script, data = commission(opened)
    first = flow.schedule()
    script.expect("A02", "main", vote("取乙" if first == 0 else "取甲"))
    script.expect("W01", "main", dict(条目=[ALLOW]))
    revised = deepcopy(data)
    if failure == "replan":
        revised["场次与候选材料编号"][0]["停点"] = "数完最后一船"
        revised["必要结果及依据"][0]["行动"]["描述"] = "反过来问艄公"
    script.expect("P07", "merge", {} if failure == "malformed" else revised)
    if failure == "replan":
        rejection = chapter.report(revised)
        rejection["结论"] = "定点改计划"
        rejection["处理范围"].update(受影响行动=[1], 最小改处="换回当事人自己验船")
        rejection["核对项"][-1].update(判定="缺口")
        script.expect("P02", "chapter", rejection)
    script.expect("P02", "chapter", chapter.report(data))
    saved = flow.adopt()
    assert not script.queue and Compare(flow.fork).adopt() == saved
    p = flow.plan
    adopted = p.db.read(lambda c: chapter_result(c, saved.actual))
    assert adopted.proposal.model_dump() == data
    state = p.db.read(
        lambda c: c.execute(
            "SELECT t.outcome FROM chapter_merges m JOIN tasks t USING(book_id,task_id)"
        ).fetchone()[0]
    )
    assert state == ("value" if failure == "replan" else "empty")
    assert [x[0] for x in script.calls].count(("P07", "merge")) == 1
    assert (
        p.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM learning_uses WHERE adoption IS NOT NULL"
            ).fetchone()[0]
        )
        == 0
    )
