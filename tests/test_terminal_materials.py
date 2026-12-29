"""E07. Build an independent F04 reading from the revised evidence for this candidate."""

from dataclasses import replace

import pytest

from novel.planning import ending
from novel.prompts import RoundKey
from tests import test_compile as compiler
from tests import test_review_flow as flow
from tests.test_review_flow import approved as approved
from tests.test_review_flow import assigned as assigned
from tests.test_review_flow import base as base
from tests.test_review_flow import comparison_for as comparison_for
from tests.test_review_flow import end as end
from tests.test_review_flow import fixture as fixture
from tests.test_review_flow import opened as opened
from tests.test_review_flow import planned as planned
from tests.test_review_flow import ready as ready
from tests.test_review_flow import released as released
from tests.test_review_flow import source as source

pytestmark = pytest.mark.offline


def test_case_E07_recover_six_sections_from_originals_and_delivery(request, monkeypatch):
    from novel.bootstrap import config, intake

    submit, load = intake.submit, config.load_config
    monkeypatch.setattr(config, "load_config", lambda *a, **kw: load(*a, **kw, target_chars=8000))

    def short(*args, **kw):
        return submit(*args, **kw, form="短篇")

    monkeypatch.setattr(intake, "submit", short)
    approved = request.getfixturevalue("approved")
    from novel.verify.ending import materials

    flow.setup_review(approved, flow.DONE)
    for n, mode in ((1, "independent"), (2, "compare")):
        reviewed = flow.audit(approved)
        assert reviewed.schedule() == (n,)
        instruction = next(b.text for b in reviewed.packet(n).blocks if b.slot == "模式")
        assert "8000" in instruction and "短篇" in instruction
        flow.send(approved, n, mode)
    report = flow.audit(approved).result()
    assert report.passed
    _, (_, svc, store, _), s, plan = approved
    permit = svc.db.read(lambda c: ending.active(c, s, plan.permit))

    def read(agg=report.aggregate, permission=permit):
        return svc.db.read(lambda c: materials.prepare(c, store, s, plan, permission, agg))

    packet = read()
    assert packet == read(permission=None) and not packet.own
    assert tuple(dict.fromkeys(b.slot for b in packet.blocks)) == (
        "终章许可",
        "委托",
        "兑现证据",
        "承诺",
        "终章候选",
        "实际规模",
    )
    assert all(b.trim == "keep" and b.moment == packet.moment for b in packet.blocks)
    assert packet.sources["本稿"] == {1: flow.DONE}
    item = packet.requirements[3]
    assert item.window == (1, 1) and item.keys == ("行动1结果1",)
    assert item.quotes == ("委托1",) and item.duties == permit.duties
    assert packet.sources["委托1"] == {2: "沈禾须亲手将原账册交给许川。"}
    assert packet.origins["委托1"].quote == packet.sources["委托1"][2]
    assert packet.balances == {3: 0} and packet.obligations[3].edition == "原件"
    assert packet.changes[1] in packet.credits[0].events
    assert packet.coverage == dict(enumerate(report.aggregate.coverage, 1))
    request = replace(compiler.REQUEST, book_id=s.book_id, branch=plan.branch, expected=s)
    joined = compiler.build(
        packet.blocks,
        RoundKey("F04"),
        request=request,
        purpose="review",
        cutoff=0,
        moment=packet.moment,
    ).user
    assert all(v in joined for v in (flow.DONE, "沈禾持有原账册。", "原账册为原件。", "行动1结果1"))
    assert not any(v in joined for v in ("逐项裁定", "船主等着结账", "目送渡船"))
    scope = next(b.text for b in packet.blocks if b.slot == "实际规模")
    assert "8000" in scope and "短篇" in scope
    candidate = report.aggregate.candidate
    with pytest.raises(ValueError, match="wrong_terminal_length"):
        read(replace(report.aggregate, candidate=replace(candidate, chars=candidate.chars + 1)))
    for changed in (
        replace(candidate, text=flow.DONE.replace("原", "副")),
        replace(candidate, branch="错支"),
    ):
        with pytest.raises(ValueError):
            read(replace(report.aggregate, candidate=changed))
    with pytest.raises(ValueError):
        read(permission=replace(permit, requirements=()))
    svc.db.write(lambda c: ending.revoke(c, s, plan.permit))
    with pytest.raises(ValueError, match="inactive_permit"):
        read()


def test_case_E07_withdrawn_change_cannot_become_a_receipt_again(approved):
    from novel.verify.ending import materials

    original = flow.setup_review(approved, flow.INTENT)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare", withdraw=1)
    flow.send(approved, 3, "compare")
    report = flow.audit(approved).result()
    assert not report.passed and original.changes and not report.aggregate.changes
    _, (_, svc, store, _), s, plan = approved
    # Isolated negative evidence. The scheduler must reject the ordinary-review failure.
    packet = svc.db.read(lambda c: materials.prepare(c, store, s, plan, None, report.aggregate))
    assert not packet.credits and not packet.changes and packet.balances == {3: 1}
    assert packet.sources["本稿"] == {1: flow.INTENT}
    assert all(b.scope != "external" for b in packet.blocks)


def test_case_E07_focus_preserves_aliases_and_reads_only_neighbors(approved):
    from novel.verify import extract
    from novel.verify.ending import materials
    from tests import test_candidate_extract as pickup

    lines = ("渡口起雾了。", "沈禾解开包袱。", flow.DONE, "许川点点头。", "船开了。")
    pickup.draft.write(approved, "\n".join(lines))
    event = flow.item(flow.DONE)
    event["引句"][0]["段号"] = 3
    pickup.send(extract, approved, 1, pickup.answer(event, coverage=range(1, 6)))
    aggregate = pickup.agent(extract, approved).result()
    _, (_, svc, store, _), s, plan = approved
    packet = svc.db.read(lambda c: materials.prepare(c, store, s, plan, None, aggregate))
    focused = materials.focused(packet, [3])
    assert replace(focused, blocks=packet.blocks) == packet
    extra = [b for b in focused.blocks if b.slot == "兑现证据" and b.scope == "draft"]
    assert [b.text for b in extra] == list(lines[1:4])
    assert all(b.moment == packet.moment and b.trim == "keep" for b in extra)
    assert [b.source.spans[0].paragraph for b in extra] == [2, 3, 4]
    for invalid in ([], [True], [6], [2, 2], [2, 1]):
        with pytest.raises(ValueError):
            materials.focused(packet, invalid)
