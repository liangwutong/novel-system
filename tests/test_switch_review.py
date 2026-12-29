"""N11. Review the same provisional actions and locked evidence that enter C08."""

from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.material import Request
from novel.core.rights import Receiver
from novel.gateway.schema import Reply, ReplySchema
from novel.planning.comparison import render_action
from novel.planning.replan import Draft, protocol
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.storage.material import LocalMaterialStore
from tests.test_library_fingerprint import USE
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_plan_comparison import fixture as fixture
from tests.test_replan_protocol import answer as propose
from tests.test_replan_protocol import plan as plan

pytestmark = pytest.mark.offline


def answer(case, draft):
    """P02 replay of the independent item and mandate checks, in the order supplied."""
    scope = f"第{case.snapshot.last_chapter}章锁后局部替代"
    updates = []
    for n, line in enumerate((x for x in case.lines if x.key in draft.changes), 1):
        new = draft.changes[line.key]
        name = f"原版{line.version}第{line.number}项·{line.action.行动.简称}"
        if new is None:
            change = next(x for x in draft.answer.逐项核对 if (x.原版, x.待写项) == line.key)
            description = change.处置.撤销理由
            name = "撤销" + name
        else:
            description = new.行动.描述
        updates.append((n, description, name, line.requirements))

    def item(kind, n, quote, dest):
        return dict(
            类别=kind,
            编号=n,
            原句=quote,
            计划落点=dest,
            必要前提=["当事人到场"],
            依据或待写位置=dest,
            受影响范围=scope,
            判定="成立",
            理由="未更换原指定的执行者。",
        )

    requirements = []
    for i, _, _, q in case.mandates:
        names = "、".join(name for _, _, name, ids in updates if i in ids)
        requirements.append(item("要求", i, q.quote, names or "无"))
    return dict(
        核对项=requirements + [item("行动", n, text, name) for n, text, name, _ in updates],
        结论="可采用",
        处理范围=dict(
            适用范围=scope,
            受影响行动=[],
            受影响要求=[],
            断处="无",
            最小改处="无",
            待查事项=[],
            互斥原话=[],
        ),
    )


def _build(case, msg):
    value = protocol.Answer.model_validate(msg)
    return Draft(34, "35", "e" * 64, value, protocol.validate(case, value), (), ())


@pytest.fixture
def prepared(plan):
    from novel.planning.switch import review

    _, case, new = plan
    draft = _build(case, propose(case, {case.lines[0].key: new}))
    return review, case, draft


def test_case_N11_local_review_uses_frozen_positions_and_scope(prepared):
    r, c, d = prepared
    key = RoundKey("P02", "replacement")
    schema = ReplySchema(key, r.Review)
    req = Request("本书", "planning", 37, "联合核可", c.snapshot, {})
    blocks = r.blocks(c, d, trial={"结论": "可行", "保留号": [[8, 2]]})
    assert {x.slot for x in blocks} == {
        "范围",
        "委托",
        "意图",
        "前态",
        "候选",
        "修改边界",
        "依赖试算",
    }
    assert all(x.scope == "private" for x in blocks)
    assert {c.initial[0], c.mandates[0][3]} <= {x.source for x in blocks}
    packet = compile_prompt(
        req,
        key,
        blocks,
        receiver=Receiver("P02", "deepseek", "cn", 0, False, False),
        purpose="planning",
        cutoff=1,
        moment=0,
        output_format=schema.output_format,
    )
    assert all(t in packet.user for t in ("须入船行", "临时作证", "公证处", "保留号", "可行"))
    assert c.reserve[0].quote not in packet.user and not packet.tools
    a = r.Review.model_validate(answer(c, d))
    result = schema.receive(
        packet, Reply(a.model_dump_json(), "stop"), check=lambda v: r.validate(c, d, v)
    )
    assert result.value == a
    assert r.validate(c, d, a) is True
    raw = a.model_dump()
    for change in ("错版", "漏项", "错范围"):
        wrong = deepcopy(raw)
        if change == "错版":
            wrong["核对项"][-1]["计划落点"] = "原版8第2项·查账"
        elif change == "漏项":
            wrong["核对项"].pop()
        else:
            wrong["处理范围"]["适用范围"] = "全书"
        with pytest.raises(ValueError):
            r.validate(c, d, r.Review.model_validate(wrong))
    raw["核对项"][-1]["判定"] = "待查"
    raw["结论"] = "待补证"
    raw["处理范围"].update(受影响行动=[1], 待查事项=[3])
    assert r.validate(c, d, r.Review.model_validate(raw)) is False
    raw["处理范围"]["待查事项"] = [999]
    with pytest.raises(ValueError):
        r.validate(c, d, r.Review.model_validate(raw))


def test_case_N11_exact_replacements_enter_real_comparison(prepared, comparison_for, tmp_path):
    r, c, d = prepared
    m = r.material(c, d)
    (new,) = d.changes.values()
    assert m.actions == (new,) and m.text.count(render_action(new)) == 1
    assert m.version == d.task and m.snapshot == c.snapshot
    assert m.commission == (c.mandates[0][3].quote,)
    assert c.initial[0].quote not in m.text
    assert m.candidate != r.material(c, replace(d, basis="1" * 64)).candidate
    store = LocalMaterialStore(tmp_path / "compare", c.snapshot.book_id)
    port = comparison_for(store, c.snapshot.book_id, USE.subject)
    result = port.check(m)
    assert result.passed and port.confirm(m, result)
    assert not port.confirm(r.material(c, replace(d, basis="1" * 64)), result)
    for bad in (replace(d, quotes=()), _build(c, propose(c))):
        with pytest.raises(ValueError):
            r.material(c, bad)
        with pytest.raises(ValueError):
            r.blocks(c, bad)


def test_case_N11_cancel_requires_its_own_review_and_surviving_context(prepared):
    r, c, _ = prepared
    a, b = c.lines
    a = replace(a, requirements=(), cancelled_allowed=True)
    c = replace(c, lines=(a, b))
    body = propose(c)
    op = body["逐项核对"][0]["处置"]
    op.pop("复核项")
    op.update(类型="撤销", 撤销理由="临时帮手已退出")
    d = _build(c, body)
    raw = answer(c, d)
    assert r.validate(c, d, r.Review.model_validate(raw))
    m = r.material(c, d)
    assert m.actions == (b.action,) and "临时帮手已退出" in m.text and "存续" in m.text
    raw["核对项"][-1]["原句"] = a.action.行动.描述
    with pytest.raises(ValueError):
        r.validate(c, d, r.Review.model_validate(raw))


def test_case_N11_identical_descriptions_in_two_versions_never_collapse(
    prepared, comparison_for, tmp_path
):
    r, c, d = prepared
    a, b = c.lines
    c = replace(c, lines=(a, replace(b, status="前提失效", editable=True)))
    new = d.changes[a.key]
    draft = _build(c, propose(c, {a.key: new, b.key: new}))
    raw = answer(c, draft)
    assert r.validate(c, draft, r.Review.model_validate(raw))
    assert raw["核对项"][1]["计划落点"] != raw["核对项"][2]["计划落点"]
    m = r.material(c, draft)
    assert len(m.actions) == 2 and len(set(map(render_action, m.actions))) == 2
    store = LocalMaterialStore(tmp_path / "compare", c.snapshot.book_id)
    port = comparison_for(store, c.snapshot.book_id, USE.subject)
    assert port.check(m).passed
    raw["核对项"][1]["判定"] = "待查"
    raw["结论"] = "待补证"
    raw["处理范围"].update(受影响行动=[1], 待查事项=[1])
    assert r.validate(c, draft, r.Review.model_validate(raw)) is False
