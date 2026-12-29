"""Synthetic book specifications through the actual L04/W01 and P05/P06 requests."""

import json

import pytest

from tests.test_design import case as case
from tests.test_design import choice, design, issue, result
from tests.test_design import source as source
from tests.test_design_learn import cfg as cfg
from tests.test_design_learn import direct, state
from tests.test_design_learn import enabled as enabled
from tests.test_gateway_approval import ALLOW, digest, encode
from tests.test_learning_question import GO, SAMPLE, ask, owner
from tests.test_learning_question import env as env
from tests.test_learning_question import q as q

pytestmark = pytest.mark.offline


def specification(db, task, form):
    # Both test books have a committed acceptance before the synthetic D01 manifest.
    data = encode(
        dict(
            form=form,
            target_chars=37601,
            chapters=97,
            viewpoint="季氏长孙",
            choices={"秘密": "西岭密钥"},
            title="江河录",
        )
    )
    db.write(
        lambda c: (
            c.execute(
                """INSERT INTO submissions(book_id,request_id,input_sha256,manifest,budget_fen,task_id)
        SELECT book_id,request_id,?,?,100,? FROM receipts WHERE operation='accept'""",
                (digest(data), data, task),
            ).rowcount
        )
    )


def screened(text):
    assert all(piece not in text for piece in ("37601", "季氏长孙", "西岭密钥", "江河录", "97章"))


@pytest.mark.parametrize(
    "form,stage,frame",
    [
        ("长篇", "开书", "长篇整体"),
        ("长篇", "开卷", "长篇局部"),
        ("超长篇", "语体", "长篇局部"),
        ("超长篇", "开书", "长篇整体"),
    ],
)
def test_case_G08_only_anonymous_narrative_function_leaves_the_book(env, form, stage, frame):
    from dataclasses import replace

    d, t, r, _ = env
    specification(d.db, 1, form)
    t = replace(
        t,
        stage=stage,
        first=True,
        explicit=True,
        sample=False,
        purpose="主笔" if stage == "语体" else "规划",
    )
    assert ask(d, t, r, SAMPLE)["决定"] == "请求范例"
    local = r.calls[0]["body"]
    assert "相近作用的连续过程" in local and frame in local
    assert "哪类读者" in local and "缘起、改变和后证" in local
    screened(local)
    assert d.release(t) is None
    r.frames.append(("W01", {"条目": [ALLOW]}))
    d.review(t, owner(d), 6)
    raw = d.release(t)
    item = json.loads(raw)
    assert frame in item["眼前写法"] and SAMPLE["眼前写法"] in item["眼前写法"]
    assert item["需读范围"] == SAMPLE["需读范围"]
    assert item["眼前写法"] in r.calls[1]["body"]
    screened(raw.decode())
    assert "沈禾" not in raw.decode() and "交还账册" not in raw.decode()
    assert d.release(t) == raw and len(r.calls) == 2


@pytest.mark.parametrize(
    "field,unsafe",
    [
        ("眼前写法", "在３７６０１ 字里怎样展开？"),
        ("关系与处境", "第七卷第一章收束。"),
        ("回避条件", "不得提及一共九十七章"),
        ("回避条件", "不必解释沈 禾。"),
    ],
)
def test_case_G08_never_forward_private_structure_or_names(env, field, unsafe):
    d, t, r, _ = env
    specification(d.db, 1, "长篇")
    assert ask(d, t, r, SAMPLE | {field: unsafe}) == GO
    assert d.release(t) is None and len(r.calls) == 1


def test_case_G08_target_alone_does_not_assign_form_or_reject_normal_dialogue(env):
    d, t, r, _ = env
    specification(d.db, 1, None)
    example = SAMPLE | {"眼前写法": "怎样从一字未说写到当面拒绝？"}
    assert ask(d, t, r, example) == example
    screened(r.calls[0]["body"])
    r.frames.append(("W01", {"条目": [ALLOW]}))
    d.review(t, owner(d), 6)
    assert json.loads(d.release(t))["眼前写法"] == example["眼前写法"]


def test_case_H10_specialty_and_merge_use_context_without_private_spec(case):
    from novel.planning.design import Design

    s, r, brief, _ = case
    specification(s.db, 11, "长篇")
    r.frames = issue(design(1), design(2, scope="码头")) + [
        ("P05", choice()),
        ("P05", choice("码头")),
        ("P06", result()),
    ]
    plan = s.run(11, "会面", brief)
    job = Design(s, 11, "会面", brief)
    for n in plan.nodes:
        job.execute(n.task)
    job.execute(plan.merge)
    assert job.result().action == "请双方在渡口会面" and not r.frames
    for call in r.calls[-3:]:
        assert "日后的相处" in call["body"]
        screened(call["body"])


def test_case_H10_anonymous_question_and_approved_comparison_have_distinct_roles(enabled):
    from novel.planning.design import Design

    s, tape, brief, audit, learning, seen = enabled
    specification(s.db, 11, "长篇")
    item = design(1)
    item["影响类型"] = "关系转折"
    tape.frames = direct(item) + [("P05", choice()), ("P05", choice())]
    audit.frames = [("L04", SAMPLE), ("W01", {"条目": [ALLOW]}), ("W01", {"条目": [ALLOW]})]
    task = s.run(11, "主动", brief).nodes[0].task
    work = Design(s, 11, "主动", brief, read=state, learning=learning)
    work.execute(task)
    assert work.result().readings and len(seen) == 1 and not tape.frames and not audit.frames
    assert "长篇局部" in json.loads(seen[0])["眼前写法"]
    screened(seen[0].decode())
    assert "甲停步" not in tape.calls[-2]["body"]
    merged = tape.calls[-1]
    assert merged["locator"]["mode"] == "merge"
    assert "甲停步" in merged["body"] and "相近作用的连续过程" in merged["body"]
    screened(merged["body"])
