"""Through the real lock, dependency gate, gap fill and independent P02."""

import pytest

from novel.commit.publish import Publisher
from novel.planning import volume
from novel.workflow import graph
from tests import test_planning_volume as samples
from tests.continuation_fixtures import line
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def first_lock(ordinary_first):
    gate, request = ordinary_first
    first = Publisher(gate).submit(request)
    assert Publisher(gate).submit(request) == first
    return first


@pytest.fixture
def next_plan(first_lock, opened):
    from novel.workflow.continue_book import ReviewWindow, advance

    _, (_, case, gw, _), compare, _ = opened
    _, svc, store, _ = case
    lock = first_lock
    result = advance(gw, store, lock.receipt_id)
    assert result == advance(gw, store, lock.receipt_id)
    assert result.successors, svc.db.read(
        lambda c: graph.current(c, svc.book, lock.successors[0])["reason"]
    )
    (root,) = result.successors
    assert svc.db.read(lambda c: graph.current(c, svc.book, root)["acceptance"]) == "P03.rolling"
    assert not svc.db.read(lambda c: volume.ledger.dispatch(c, svc.book))

    def run(client):
        return ReviewWindow(
            client, store, samples.ROLES, receipt=lock.receipt_id, comparison=compare
        )

    def fill(client):
        return volume.RollingPlan(client, store, samples.ROLES, receipt=lock.receipt_id)

    worker = fill(gw)
    assert worker.schedule() == (1,)
    full = samples.draft(opened, 4, prep=True)
    full["真实起点"] = dict(来源="末场", 收据=lock.receipt_id, 依据记录=[1], 依据原句=[line(1)])
    full["近期行动"] = full["近期行动"][1:]
    answer = dict(full, 近期行动=full["近期行动"][-1:])
    replay, client = samples.transport(case, 1, gw.prepare(worker.job(1)).frozen, answer)
    fill(client).execute(1)
    replay.finish()
    assert not worker.schedule()
    assert worker.candidate().proposal.model_dump() == full
    review = run(gw)
    with pytest.raises(ValueError):
        review.adopt()
    assert review.schedule() == (2,)
    job = review.job(2)
    assert job.schema.key.card == "P02"
    assert any("查验2" in b.text and "查验4" in b.text for b in job.blocks)
    replay, client = samples.transport(case, 2, gw.prepare(job).frozen, samples.review(full))
    run(client).execute(2)
    replay.finish()
    adopted = review.adopt()
    assert adopted == run(gw).adopt()
    return adopted


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_only_reviewed_window_can_dispatch(next_plan, first_lock, opened):
    _, (_, (_, svc, _, _), _, _), _, _ = opened
    position = svc.db.read(lambda c: volume.next_chapter(c, next_plan.actual, 2))
    assert position.volume.window == (2, 3, 4) and position.start_receipt == first_lock.receipt_id
    assert position.actions[0].行动.简称 == "查验2"
    assert position.preparations == (3,) and not position.requirements
    assert next_plan.successors == (position.task,)
    with pytest.raises(ValueError):
        svc.db.read(lambda c: volume.next_chapter(c, next_plan.actual, 3))


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_rejects_unrelated_lock(first_lock, opened):
    from novel.workflow.continue_book import advance

    _, (_, (_, svc, store, _), gw, _), _, _ = opened
    with pytest.raises(ValueError):
        advance(gw, store, "999")
    assert (
        svc.db.read(lambda c: graph.current(c, svc.book, first_lock.successors[0])["state"])
        == "ready"
    )


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_rolling_reads_only_the_confirmed_role_after_first_appearance(
    opened, request, monkeypatch
):
    from novel.gateway.dispatch import Gateway
    from novel.memory.continuity import read
    from tests import test_review_flow as flow

    _, (_, (_, svc, store, _), _, _), _, _ = opened
    packets = {}
    setup, comparison, prepare = flow.setup_review, flow.samples.comparison, Gateway.prepare

    def scene(case, text, events):
        events[0]["感知者"].append(dict(原称="许川", 所见所闻="查验名册"))
        return setup(case, text, events)

    def witness(packet):
        answer = comparison(packet)
        issue = next(i for i in packet.issues if i.kind == "变化" and 1 in i.changes)
        answer["逐项裁定"][issue.id - 1]["依据"].append(
            dict(类型="登场", 编号=1, 首次变化号=1, 原称="许川", 类别="人物", 角色="感知者")
        )
        return answer

    def capture(self, job):
        packet = prepare(self, job)
        key = job.schema.key
        if (key.card, key.mode) in (("P03", "rolling"), ("P02", "volume")):
            packets[key.card] = packet.compiled.manifest
        return packet

    monkeypatch.setattr(flow, "setup_review", scene)
    monkeypatch.setattr(flow.samples, "comparison", witness)
    first = request.getfixturevalue("first_lock")
    chain = svc.db.read(lambda c: read(c, store, first.actual, receipt=first.receipt_id))
    who = chain.entity("拟议人物:许川")
    assert who and chain.holding(2, 1) and not chain.view.amount("实体2", "持有", f"实体{who}")
    monkeypatch.setattr(Gateway, "prepare", capture)
    request.getfixturevalue("next_plan")
    for card in ("P03", "P02"):
        blocks = [b for b in packets[card] if "已登场身份" in b.text]
        assert len(blocks) == 1 and blocks[0].scope == "private"
        assert "拟议人物:许川" in blocks[0].text and f"实体{who}" in blocks[0].text
        assert "感知者" in blocks[0].text and "接收方" not in blocks[0].text
