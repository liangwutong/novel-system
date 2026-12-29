"""D04 can read the entire short outline, but only decide the assigned evidence."""

import json
from functools import partial

import pytest

from novel.book import extract, verify
from novel.core.material import RecordRef
from novel.prompts.compile import CompileError
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import FIRST, NEGATIVE, SECOND, TASK, THIRD, answer
from tests.test_commission_resolve import response
from tests.test_commission_verify import compared, independent, line, report

pytestmark = pytest.mark.offline


@pytest.fixture
def batches(monkeypatch):
    monkeypatch.setattr(extract, "Extraction", partial(extract.Extraction, story_context=True))
    return FIRST, SECOND, answer


@pytest.mark.parametrize("limited", [False, True])
def test_case_D04_outline_scope_survives_restart(chain, limited, monkeypatch):
    book, reopen, queue, seen = chain
    queue.extend([("I02", response()), ("I03", independent()), ("I03", compared())])
    with reopen() as (_, story, worker, check):
        worker.execute(*worker.schedule())
        prepare = story.gateway.prepare

        def window(job):
            if limited and any("大纲背景" in b.text for b in job.blocks):
                raise CompileError("split_required")
            return prepare(job)

        with monkeypatch.context() as m:
            m.setattr(story.gateway, "prepare", window)
            (step,) = check.schedule()
        saved = check._lookup(step)
        scope = json.loads(saved["scope"])
        assert bool(scope.get("whole")) != limited and scope["paragraphs"] == [2]
        extra = independent()
        extra["独读"].append(dict(段号=1, 必要含义=TASK, 仍可有的读法=[]))
        assert verify._check(scope, None, None, verify.Independent.model_validate(extra)) is None

    with reopen() as (_, story, _, check):
        assert story.gateway.prepare(check.job(step)).frozen.fingerprint == saved["packet"]
        check.execute(step)
        message = seen[-1][1]
        assert NEGATIVE in message and message.count(TASK) == (0 if limited else 1)
        assert THIRD not in message and "候选与归并" not in message
        if not limited:
            assert "大纲背景" in message and "后文" in message and "否定" in message
        check.execute(*check.schedule())
        assert not queue and "连读成完整事件" in seen[-1][1]
        assert "主体" in seen[-1][1] and "说者" in seen[-1][1]
        queue.append(("I03", independent()))
        check.execute(*check.reopen((2,), "c" * 64))
        (step,) = check.schedule()
        scope = json.loads(check._lookup(step)["scope"])
        job = check.job(step)
        assert scope["paragraphs"] == [2] and scope["ids"] == [3]
        assert {
            b.source.local_id
            for b in job.blocks
            if b.slot == "委托原段"
            and isinstance(b.source, RecordRef)
            and b.source.category == "段标"
        } == {2}
        assert FIRST in {b.text for b in job.blocks} and THIRD not in {b.text for b in job.blocks}
        assert "无候选段[]" in job.blocks[-1].text
        state, inputs = check._read()
        wrong = report(line(2, 3, NEGATIVE), line(1, "漏项", TASK, "漏提"))
        wrong["范围"] = [2]
        assert (
            verify._check(scope, state, inputs.rows, verify.Comparison.model_validate(wrong))
            is None
        )
        queue.append(("I03", report(line(2, 3, NEGATIVE))))
        check.execute(step)
        assert not check.schedule() and not queue
