"""E03. Read one real D14/E01 result, then build two isolated V02 messages."""

from dataclasses import replace

import pytest

from novel.verify import extract
from tests import test_candidate_extract as pickup
from tests import test_transfer as movement
from tests.test_candidate_extract import approved as approved
from tests.test_candidate_extract import assigned as assigned
from tests.test_candidate_extract import base as base
from tests.test_candidate_extract import comparison_for as comparison_for
from tests.test_candidate_extract import end as end
from tests.test_candidate_extract import fixture as fixture
from tests.test_candidate_extract import opened as opened
from tests.test_candidate_extract import planned as planned
from tests.test_candidate_extract import ready as ready
from tests.test_candidate_extract import released as released
from tests.test_candidate_extract import source as source

pytestmark = pytest.mark.offline


def test_case_E03_isolated_reading_terms_and_missing_receipt(approved):
    from novel.verify.review import materials

    pickup.draft.write(approved, pickup.TEXT)
    pickup.send(extract, approved, 1, pickup.answer(pickup.statement()))
    first = pickup.agent(extract, approved).result()
    _, (_, svc, store, _), s, plan = approved
    ctx = svc.db.read(lambda c: materials.prepare(c, store, s, plan.task))
    assert ctx.independent and ctx.aggregate.digest == first.digest
    packet = materials.build(ctx, "independent")
    from tests.test_material import extract as text_version

    example = text_version(body="旁白，不可见。问完那句话。\r\n\n还没人答。")
    tail = example.excerpt(1, len("旁白，不可见。"), 3, len("还没人答。"))
    expanded = materials.build(replace(ctx, before={"前章末场": tail}), "independent")
    assert expanded.sources["前章末场"] == {1: "问完那句话。", 2: "", 3: "还没人答。"}
    assert [b.text for b in expanded.blocks if b.source == tail] == [tail.quote]
    assert set(b.slot for b in packet.blocks) == {"模式", "责任目录", "原文", "视角", "前态"}
    assert packet.sources["本稿"] == {1: pickup.TEXT}
    assert not packet.issues and not packet.changes and not packet.basis and not packet.premises
    assert packet.coverage == dict(enumerate(first.coverage, 1))
    user = "".join(b.text for b in packet.blocks)
    assert all(x not in user for x in ("答应次日交出", "沈禾须亲手", "目送渡船", "船主等着结账"))
    assert all(x in user for x in (pickup.TEXT, "沈禾", "沈禾持有原账册。"))
    assert all(b.trim == "keep" and b.moment == ctx.moment for b in packet.blocks)
    assert any(i.kind == "交接" and i.missing for i in ctx.issues)
    with pytest.raises(ValueError):
        materials.build(ctx, "independent", reading=object())
    with pytest.raises(ValueError, match="missing_first_reading"):
        materials.build(ctx, "compare")
    read = materials.Reading(
        覆盖=[1],
        原句=[pickup.quote(pickup.TEXT)],
        疑点=[dict(问题="是否真正交出？", 引句=[pickup.quote(pickup.PROMISE)])],
    )
    compare = materials.build(ctx, "compare", reading=read)
    assert compare.issues[:-1] == ctx.issues and compare.issues[-1].kind == "独读疑点"
    assert compare.sources["委托1"] == {2: "沈禾须亲手将原账册交给许川。"}
    assert all(k in compare.basis for i in compare.issues for k in i.basis)
    assert any(
        b.slot == "必核项" and "人物当时可知" in b.text and "允许误判" in b.text
        for b in compare.blocks
    )
    assert any(
        b.slot == "必核项"
        and all(word in b.text for word in ("实得", "退路", "停点", "先后", "已知", "待证"))
        for b in compare.blocks
    )
    assert all("人物当时可知" not in b.text and "实得" not in b.text for b in packet.blocks)
    assert any("目送渡船" in x for x in compare.basis.values())
    wrong = read.model_copy(update={"覆盖": [1, 2]})
    with pytest.raises(ValueError, match="incomplete_coverage"):
        materials.build(ctx, "compare", reading=wrong)


def test_case_E03_rebuild_transfer_on_same_text_and_reject_crossed_origins(approved):
    from novel.verify.overlap import Question
    from novel.verify.review import materials

    opening = "沈禾未动。"
    line = "许川从沈禾手里接过原账册。"
    pickup.draft.write(approved, opening + "\n" + line)
    item = movement.item(line)
    item["引句"][0]["段号"] = 2
    pickup.send(extract, approved, 1, pickup.answer(item, coverage=(1, 2)))
    original = pickup.agent(extract, approved).result()
    _, (_, svc, store, _), s, plan = approved

    def prepare(aggregate=original, questions=()):
        return svc.db.read(
            lambda c: materials.prepare(
                c, store, s, plan.task, aggregate=aggregate, questions=questions
            )
        )

    q = Question("e" * 64, "同一物件？", original.changes[0].citations)
    ctx = prepare(questions=(q,))
    assert not any(i.missing for i in ctx.issues)
    assert [i.coverage for i in ctx.issues if i.kind == "变化"] == [(2,)]
    assert [i.coverage for i in ctx.issues if i.kind == "交接"] == [(1, 2)]
    assert [i.question for i in ctx.issues if i.kind == "重合"] == [q.id]
    amended = replace(original, digest="b" * 64, changes=())
    updated = prepare(amended)
    assert any(i.missing and i.kind == "交接" for i in updated.issues)
    assert (
        materials.build(ctx, "independent").blocks == materials.build(updated, "independent").blocks
    )
    with pytest.raises(ValueError, match="changed_aggregate"):
        prepare(replace(original, changes=()))
    with pytest.raises(ValueError, match="changed_review_candidate"):
        prepare(replace(original, candidate=replace(original.candidate, branch="错支")))
    with pytest.raises(ValueError, match="wrong_overlap"):
        prepare(questions=(q, q))
    forged = replace(q.citations[0], source=next(iter(ctx.before.values())).source)
    with pytest.raises(ValueError, match="quote_mismatch"):
        prepare(questions=(replace(q, citations=(forged,)),))


def test_case_E03_risk_disclosure_and_deadline_are_independent_of_terminal_permission():
    from types import SimpleNamespace as Item

    from novel.verify.review.checklist import risk

    scene = Item(新消息=[])
    plan = Item(
        permit=None,
        chapter=1,
        proposal=Item(场次与候选材料编号=[scene]),
        records={"M1": 1},
        position=Item(requirements=(2,)),
    )
    records = {
        1: Item(visible_at=1, access="限场"),
        2: Item(position="第1章", chapter=1, activation="未说明", story="未说明"),
    }
    view = Item(obligations={})
    assert not risk(plan, records, view)
    scene.新消息 = [Item(来源="M1")]
    assert risk(plan, records, view)
    scene.新消息 = []
    records[2].position = "渡船启航前"
    records[2].chapter = None
    assert risk(plan, records, view)
