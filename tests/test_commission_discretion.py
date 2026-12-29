"""D04. An unassigned detail may be disputed, never silently dropped."""

import json

import pytest

from novel.book import extract, verify
from tests.test_active_commission import batches as batches
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import TASK
from tests.test_commission_resolve import response
from tests.test_commission_verify import compared, independent, line, report

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("explicit", [False, True])
def test_case_D04_unspecified_recipient_cannot_become_an_invented_duty(chain, explicit):
    book, reopen, queue, seen = chain
    initial = compared()
    doubt = line(1, "漏项", TASK, "漏提")
    doubt["理由"] = "还没有指定把账簿交给谁。"
    initial["逐项核对"].append(doubt)
    initial["结论"] = "需局部重提"
    query = dict(段号=1, 问题=TASK, 缺项或并列读法="原话只规定交出账簿，收件人没有指定。")
    filing = dict(条目=[], 段落覆盖=[dict(段号=1, 条目序号=[])], 待回查=[query])
    queue.extend([("I02", response()), ("I03", independent()), ("I03", initial), ("I01", filing)])
    with reopen() as (db, story, worker, audit):
        worker.execute(*worker.schedule())
        audit.execute(*audit.schedule())
        assert "同段" in seen[-1][1] and "相邻" in seen[-1][1]
        audit.execute(*audit.schedule())
        (step,) = audit.schedule()
        scope = json.loads(audit._lookup(step)["scope"])
        state, inputs = audit._read()
        check = extract.Extract.model_validate(filing)
        assert verify._check(scope, state, inputs.rows, check) == {}
        legacy = {k: v for k, v in scope.items() if k != "explicit_only"}
        assert verify._check(legacy, state, inputs.rows, check) is None
        assert verify._check(dict(scope, replace=[1]), state, inputs.rows, check) is None
        for wrong in (
            [],
            [dict(query, 问题="原委托未写明。")],
            [dict(query, 缺项或并列读法="未说明")],
        ):
            bad = extract.Extract.model_validate(dict(filing, 待回查=wrong))
            assert verify._check(scope, state, inputs.rows, bad) is None
        audit.execute(step)
        assert "完整原句" in seen[-1][1]
        (step,) = audit.schedule()
        assert audit.job(step).schema.key.card == "I03"
        frozen = story.gateway.prepare(audit.job(step)).frozen.fingerprint
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
    with reopen() as (db, story, _, audit):
        assert story.gateway.prepare(audit.job(step)).frozen.fingerprint == frozen
        state, inputs = audit._read()
        scope = json.loads(audit._lookup(step)["scope"])
        claims = [line(1, i, TASK) for i in (1, 2)]
        unmentioned = line(1, "无须登记", TASK, "无须登记")
        unmentioned["理由"] = "原文没有把收件人限定为某人。"
        for answers in ([], [unmentioned, doubt], [dict(unmentioned, 原句="没有收件人。")]):
            bad = verify.Comparison.model_validate(report(*claims, *answers))
            assert verify._check(scope, state, inputs.rows, bad) is None
        decision = doubt if explicit else unmentioned
        queue.append(
            ("I03", report(*claims, decision, conclusion="需局部重提" if explicit else "可发布"))
        )
        audit.execute(step)
        assert not audit.schedule() and not queue
        assert "未明示待核" in seen[-1][1]
        result = db.read(lambda c: verify.results(c, book))
        if explicit:
            assert not result.publishable and result.paused == (1,)
        else:
            assert set(result.approved) == {1, 2, 3} and result.publishable
            assert result.approved == state.candidates
