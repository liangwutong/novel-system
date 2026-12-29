"""E09. A non-final chapter publishes evidence, never a permit or an early discharge."""

import pytest

from novel.verify import overlap, review
from novel.workflow import graph
from tests import test_terminal_flow as sample
from tests.test_preflight import gate
from tests.test_preflight_ordinary import approved as approved
from tests.test_preflight_ordinary import assigned as assigned
from tests.test_preflight_ordinary import base as base
from tests.test_preflight_ordinary import comparison_for as comparison_for
from tests.test_preflight_ordinary import fixture as fixture
from tests.test_preflight_ordinary import library as library
from tests.test_preflight_ordinary import opened as opened
from tests.test_preflight_ordinary import planned as planned
from tests.test_preflight_ordinary import ready as ready
from tests.test_preflight_ordinary import released as released
from tests.test_preflight_ordinary import source as source
from tests.test_transfer import action

pytestmark = pytest.mark.offline


@pytest.fixture
def ordinary_case(approved, library):
    _, case, s, _ = approved
    flow = sample.flow
    text = "沈禾翻开原账册，当着许川的面查验名册，查清1号船已靠过岸，便站在渡口目送渡船。"
    event = action(text, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    draft = flow.setup_review(approved, text, [event]).candidate
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    full = audit.gateway.prepare(audit.job(1))
    reply = flow.samples.comparison(audit.packet(1))
    replay, client = flow.pickup.transport(case, 1, full.frozen, reply)
    flow.audit(approved, client).execute(1)
    replay.finish()
    check = sample.compare.run(overlap, approved, library, effective=review.assessed)
    title = sample.named(case, s, draft.version.text.sha256)
    run = gate(approved, (audit.result(), check, check.run(), title), False)
    return run, run.prepare("首章").request


@pytest.fixture
def preparation(monkeypatch, request):
    # The baseline schedules preparation in chapter 2. Move both P01 and P03 to
    # chapter 1 in the second run, before either planning decision is made.
    if not request.param:
        return False
    from tests import test_planning_volume as volume

    submit, draft = volume.parent.send, volume.draft

    def earlier(case, host, mode, data, *args, **kw):
        if host == "P01":
            data["要求落实表"][0]["准备章位"] = [1]
        return submit(case, host, mode, data, *args, **kw)

    def assign(*args, **kw):
        result = draft(*args, **kw)
        first, second, _ = result["近期行动"]
        first["承接"] = [dict(责任号=1, 行动="查验1")]
        second["承接"] = []
        return result

    from tests import test_planning_chapter as chapter

    answer = chapter.report

    def review_prep(data):
        result = answer(data)
        item = volume.parent.review()["核对项"][0]
        item.update(计划落点="查验1", 理由="在交账前先查验名册，未递账册。")
        result["核对项"].insert(0, item)
        return result

    monkeypatch.setattr(chapter, "report", review_prep)
    monkeypatch.setattr(volume.parent, "send", earlier)
    monkeypatch.setattr(volume, "draft", assign)
    return True


@pytest.mark.parametrize("preparation", [False, True], indirect=True)
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E09_ordinary_schedules_impact_not_another_writer(preparation, ordinary_case):
    from novel.commit.publish import Publisher

    run, req = ordinary_case
    assert bool(run.confirm(req).plan.position.preparations) == preparation
    receipt = Publisher(run).submit(req)
    assert receipt == Publisher(run).submit(req)
    (task,) = receipt.successors

    def read(c):
        row = graph.current(c, run.book, task)
        assert row["state"] == "ready" and row["acceptance"] == "impact"
        assert row["snapshot_id"] == receipt.actual.snapshot_id
        assert not c.execute("SELECT 1 FROM terminal_permits").fetchone()
        assert not c.execute("SELECT 1 FROM chapter_duty_events").fetchone()
        statuses = [x[0] for x in c.execute("SELECT status FROM chapter_duties")]
        assert statuses == (["preparation"] if preparation else [])
        assert c.execute("SELECT count(*) FROM chapters").fetchone()[0] == 1

    run.db.read(read)
