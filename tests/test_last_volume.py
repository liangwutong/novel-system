"""K05. A real, non-terminal first lock in a two-chapter single volume."""

import pytest

from novel.bootstrap import intake
from novel.commit.publish import Publisher
from novel.planning import chapter, ending, volume
from novel.workflow.continue_book import advance
from tests import test_planning_chapter as planning
from tests import test_planning_ending as closure
from tests import test_planning_volume as vol
from tests import test_terminal_flow as flow
from tests.test_preflight import gate
from tests.test_terminal_flow import approved as approved
from tests.test_terminal_flow import assigned as assigned
from tests.test_terminal_flow import base as base
from tests.test_terminal_flow import comparison_for as comparison_for
from tests.test_terminal_flow import fixture as fixture
from tests.test_terminal_flow import library as library
from tests.test_terminal_flow import ready as ready
from tests.test_terminal_flow import released as released
from tests.test_terminal_flow import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def opened(request, monkeypatch, comparison_for):
    submit = intake.submit

    def two(*args, **kw):
        kw["chapters"] = 2
        kw["form"] = "中篇"
        return submit(*args, **kw)

    monkeypatch.setattr(intake, "submit", two)
    case = request.getfixturevalue("ready")
    _, (cfg, svc, store, _), _, _ = case
    comparison = comparison_for(store, svc.book, cfg.subject)
    plan = vol.parent.plan()
    plan["分卷草案"][0].update(末章=2, 篇幅=100000)
    vol.parent.send(case, "P01", "main", plan)
    book = vol.parent.send(case, "P02", "book", vol.parent.review(), comparison=comparison).adopt()
    return volume, case, comparison, book.actual


@pytest.fixture
def planned(opened):
    _, (_, case, gw, _), comparison, _ = opened
    data = vol.draft(opened, 2)
    second = data["近期行动"][1]["有序行动"][0]
    second["依据"] = ["记录2"]
    second["预期结果"][0]["受众"] = []
    vol.send(opened, "P03", data)
    s = vol.send(opened, "P02", vol.review(data)).adopt().actual
    assert flow.named(case, s).kind == "volume"
    pos = case[1].db.read(lambda c: volume.next_chapter(c, s, 1))
    end = ending, case, gw, s, pos
    closure.send(end, closure.propose("进入收束"))
    closure.send(end, closure.review())
    prepared = chapter, case, gw, comparison, s, [], data
    answer = planning.proposal(prepared)
    planning.send(prepared, "P07", answer)
    return planning.send(prepared, "P02", planning.report(answer)), prepared


@pytest.fixture
def last_root(approved, library, opened):
    _, case, _, plan = approved
    assert not plan.permit
    from novel.verify import overlap, review
    from tests.test_transfer import action, item

    text = "沈禾亲手递出账册，许川收到原账册。"
    result = "许川收到原账册"
    event = action(text, "沈禾", "原账册", plan.graph.actions[1].预期结果[0].动作, "已交付", result)
    event["感知者"] = [dict(原称="沈禾", 所见所闻=result)]
    draft = flow.flow.setup_review(approved, text, [item(text), event]).candidate
    flow.flow.send(approved, 1, "compare")
    audit = flow.flow.audit(approved).result()
    check = flow.compare.run(overlap, approved, library, effective=review.assessed)
    title = flow.named(case, approved[2], draft.version.text.sha256)
    checks = audit, check, check.run(), title
    gate1 = gate(approved, checks, False)
    receipt = Publisher(gate1).submit(gate1.prepare("首章").request)
    _, (_, _, gw, _), _, _ = opened
    move = advance(gw, case[2], receipt.receipt_id, boundary=True)
    assert move.successors, case[1].db.read(
        lambda c: c.execute(
            "SELECT reason FROM tasks WHERE task_id=?", (receipt.successors[0],)
        ).fetchone()[0]
    )
    assert advance(gw, case[2], receipt.receipt_id, boundary=True) == move
    s = move.actual
    p = case[1].db.read(lambda c: volume.next_chapter(c, s, 2))
    return ending, case, gw, s, p


def test_case_K05_fulfilled_first_chapter_still_requires_a_new_closing_check(last_root):
    api, case, gw, s, p = last_root
    assert p.ending and p.chapter == 2 and not p.requirements
    assert s.last_chapter == 1
    agent = api.Closing(gw, case[2], closure.ROLES)
    (n,) = agent.schedule()
    assert agent.job(n).schema.key.card == "F03"
