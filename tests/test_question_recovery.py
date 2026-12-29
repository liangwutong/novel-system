"""G08. Revocation before an attempt and re-approval after another disclosure."""

import json
from dataclasses import replace

import pytest

from novel.core.runtime import Phase
from tests.test_gateway_approval import ALLOW
from tests.test_learning_question import GO, LOCAL, SAMPLE, ask, owner
from tests.test_learning_question import env as env
from tests.test_learning_question import q as q

pytestmark = pytest.mark.offline
APPROVE = ("W01", {"条目": [ALLOW]})


def test_case_G08_local_audience_preserved_at_review(env):
    desk, topic, replies, _ = env
    topic = replace(topic, limits=replace(topic.limits, audience=("L04",)))
    assert ask(desk, topic, replies, SAMPLE) == SAMPLE
    replies.frames.append(APPROVE)
    with pytest.raises(PermissionError, match="outside_scope"):
        desk.review(topic, owner(desk), 6)
    assert len(replies.calls) == 1 and desk.release(topic) is None


def assert_resumed(desk, child):
    tasks = {t.task_id: t for t in desk.service.recover().tasks}
    assert tasks[1].action == "execute"
    assert tasks[child].action == "done" and tasks[child].call is None
    assert owner(desk).task_id == 1


def test_case_G08_revoke_unclaimed_planner(env):
    desk, topic, replies, permit = env
    assert desk.open(topic, owner(desk), 5) == 5
    permit[0] = None
    assert desk.decide(topic) == GO
    assert not replies.calls and desk.release(topic) is None
    assert_resumed(desk, 5)


def test_case_G08_revoke_after_review_attached_before_send(env):
    desk, topic, replies, permit = env
    assert ask(desk, topic, replies, SAMPLE) == SAMPLE
    clock = desk.service.runtime.clock

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "question_open":
            raise InterruptedError("after_attach")

    clock.pause = interrupt
    with pytest.raises(InterruptedError, match="after_attach"):
        desk.review(topic, owner(desk), 6)
    clock.pause = lambda _event: None
    assert 6 in {s.task_id for s in desk.service.recover().ready}
    permit[0] = None
    assert desk.review(topic, None, 6) is None
    assert len(replies.calls) == 1 and desk.release(topic) is None
    assert_resumed(desk, 6)


def test_case_G08_request_serial_does_not_reopen_planner(env):
    desk, topic, replies, _ = env
    assert desk.open(topic, owner(desk), 5) == 5
    retry = replace(
        topic, triggered_by="B03", parent=replace(topic.parent, request_id="另一次请求")
    )
    assert desk.open(retry, None, 7) == 5
    replies.frames.append(("L04", LOCAL))
    assert desk.decide(retry) == LOCAL
    assert len(replies.calls) == 1


def test_case_G08_debit_keeps_first_local_lookup(env):
    desk, topic, replies, permits = env
    assert ask(desk, topic, replies, LOCAL) == LOCAL
    permits[0] = replace(permits[0], queries=1, reads=1)
    assert desk.pending_lookup(topic) == LOCAL
    assert desk.open(topic, None, 8) == 5
    assert desk.decide(topic) == LOCAL
    assert len(replies.calls) == 1
    assert {s.task_id for s in desk.service.recover().tasks if s.task_id >= 5} == {5}


def test_case_G08_reapprove_after_new_disclosure(env):
    desk, first, replies, _ = env
    assert ask(desk, first, replies, SAMPLE) == SAMPLE
    replies.frames.append(APPROVE)
    assert desk.review(first, owner(desk), 6) == "可发送"
    second = replace(first, decision="再会")
    another = SAMPLE | {"眼前写法": "怎样接住重逢后的沉默？"}
    assert desk.open(second, owner(desk), 7) == 7
    replies.frames.extend([("L04", another), APPROVE])
    assert desk.decide(second) == another
    assert desk.review(second, owner(desk), 8) == "可发送"
    earlier = json.loads(desk.release(second))
    assert desk.release(first) is None
    replies.frames.append(APPROVE)
    assert desk.review(first, owner(desk), 9) == "可发送"
    assert another["眼前写法"] in json.dumps(replies.calls[-1]["body"], ensure_ascii=False)
    later = json.loads(desk.release(first))
    assert later["眼前写法"] == SAMPLE["眼前写法"]
    assert earlier["匿名请求号"] != later["匿名请求号"]
    assert [item["locator"]["card"] for item in replies.calls] == [
        "L04",
        "W01",
        "L04",
        "W01",
        "W01",
    ]


def test_case_G08_anonymous_id_reuses_runtime_draws(env):
    desk, topic, replies, _ = env
    assert ask(desk, topic, replies, SAMPLE) == SAMPLE
    replies.frames.append(APPROVE)
    assert desk.review(topic, owner(desk), 6) == "可发送"
    packet = desk.release(topic)
    draws = desk.service.runtime.choices.records()
    assert packet is not None
    assert draws
    assert desk.open(topic, None, 7) == 5
    assert desk.release(topic) == packet
    assert desk.service.runtime.choices.records() == draws
    assert len(replies.calls) == 2


def test_case_G08_retry_approved_attempt_does_not_reuse_retired_decision(env):
    desk, topic, replies, permit = env
    ask(desk, topic, replies, SAMPLE)
    replies.frames.append(APPROVE)
    assert desk.review(topic, owner(desk), 6) == "可发送"
    permit[0] = replace(permit[0], queries=1)
    assert desk.release(topic) is None
    clock = desk.service.runtime.clock

    def cut(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "question_open":
            raise InterruptedError

    clock.pause = cut
    with pytest.raises(InterruptedError):
        desk.review(topic, owner(desk), 7)
    clock.pause = lambda _: None
    replies.frames.append(APPROVE)
    assert desk.review(topic, None, 7) == "可发送"
    assert len(replies.calls) == 3
    assert json.loads(desk.release(topic))["预算"]["查询"] == 1


def test_case_G08_unsubmitted_review_with_changed_budget_can_end(env):
    desk, topic, replies, permit = env
    ask(desk, topic, replies, SAMPLE)
    clock = desk.service.runtime.clock

    def cut(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "question_open":
            raise InterruptedError

    clock.pause = cut
    with pytest.raises(InterruptedError):
        desk.review(topic, owner(desk), 6)
    clock.pause = lambda _: None
    permit[0] = replace(permit[0], reads=1)
    assert desk.review(topic, None, 6) is None
    assert len(replies.calls) == 1 and desk.release(topic) is None
    assert_resumed(desk, 6)
