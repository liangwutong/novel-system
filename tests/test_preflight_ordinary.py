"""E08. One real non-closing first chapter before the second volume's deadline."""

from dataclasses import replace

import pytest

from novel.planning import chapter
from novel.verify import overlap, review
from tests import test_draft as draft
from tests import test_planning_chapter as planning
from tests import test_planning_volume as volume
from tests import test_terminal_flow as terminal
from tests.test_preflight import gate
from tests.test_terminal_flow import approved as approved
from tests.test_terminal_flow import assigned as assigned
from tests.test_terminal_flow import base as base
from tests.test_terminal_flow import comparison_for as comparison_for
from tests.test_terminal_flow import fixture as fixture
from tests.test_terminal_flow import library as library
from tests.test_terminal_flow import opened as opened
from tests.test_terminal_flow import ready as ready
from tests.test_terminal_flow import released as released
from tests.test_terminal_flow import source as source
from tests.test_transfer import action

pytestmark = pytest.mark.offline


@pytest.fixture
def planned(opened, monkeypatch):
    _, (_, case, gw, _), comparison, _ = opened
    data = volume.draft(opened, 3, prep=True)
    volume.send(opened, "P03", data)
    s = volume.send(opened, "P02", volume.review(data)).adopt().actual
    assert terminal.named(case, s).kind == "volume"
    material = chapter, case, gw, comparison, s, [], data
    proposal = planning.proposal(material)
    planning.send(material, "P07", proposal)
    approved_plan = planning.send(material, "P02", planning.report(proposal))
    # D14 replays the public assignment for this volume's opening.
    monkeypatch.setattr(
        draft,
        "TASK",
        dict(
            给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。"
        ),
    )
    return approved_plan, material


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E08_ordinary_needs_real_checks_without_a_terminal_permit(approved, library):
    _, case, s, plan = approved
    db = case[1].db
    assert not plan.position.ending and plan.permit is None
    assert plan.position.volume.book.layout.ends == (4, 5)
    line = "沈禾翻开原账册，当着许川的面查验名册，查清1号船已靠过岸，便站在渡口目送渡船。"
    event = action(line, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    flow = terminal.flow
    agg = flow.setup_review(approved, line, [event])
    # No final obligation is due. The ordinary reader goes directly to comparison.
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    assert packet.mode == "compare"
    call = audit.gateway.prepare(audit.job(1)).frozen
    replay, gw = flow.pickup.transport(case, 1, call, flow.samples.comparison(packet))
    flow.audit(approved, gw).execute(1)
    replay.finish()
    result = audit.result()
    assert result.passed
    probe = terminal.compare.run(overlap, approved, library, effective=review.assessed)
    report = probe.run()
    assert report.passed
    title = terminal.named(case, s, agg.candidate.version.text.sha256)
    checks = result, probe, report, title
    service = gate(approved, checks, False)
    approved_request = service.prepare("普通")
    req = approved_request.request
    assert approved_request.status == "可行" and req.payload["terminal"] is None
    assert req.payload["proof"]["actual"] == ()
    assert service.confirm(req).review == result
    assert db.read(lambda c: service.fence(c, req)).candidate == agg.candidate
    for wrong in (
        replace(title, title="提前交账"),
        replace(title, number=2),
        replace(title, candidate="b" * 64),
    ):
        with pytest.raises(ValueError):
            gate(approved, (*checks[:3], wrong), False).prepare("错题")
    for field, value in (("changes", "f" * 64), ("final", (1, 1, "b" * 64))):
        with pytest.raises(ValueError):
            service.confirm(replace(req, payload=dict(req.payload) | {field: value}))
    assert not db.read(
        lambda c: c.execute(
            "SELECT 1 FROM terminal_permits UNION ALL SELECT 1 FROM tasks WHERE acceptance='F04'"
        ).fetchone()
    )
