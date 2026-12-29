"""R01. Synthetic offline controls; no remote capability is attested."""

import json
from dataclasses import replace

import pytest

from novel.gateway.probes import context
from novel.gateway.providers import compile_request
from novel.gateway.schema import Accepted, Reply, ReplyError
from novel.prompts.compile import compile_prompt
from tests.test_provider_requests import endpoints as endpoints

pytestmark = pytest.mark.offline

_A = (
    "初九申时，巡河吏沈砚改称“河灯”。",
    "初九申时，巡河吏沈砚失去独自开闸的资格。",
    "初九申时，巡河吏沈砚不知暗格藏账，此事只向读者披露。",
)
_B = (
    "十一日卯时，账房沈砚改称“柳七”。",
    "十一日卯时，账房沈砚取得独自开闸的资格。",
    "十一日卯时，账房沈砚已知暗格藏账，读者也已知情。",
)


def _extract(first, order):
    rows = []
    for i, q in enumerate(_A if first else _B):
        n = order[i]
        rows.append(
            dict(
                局部序号=n,
                类别="设定",
                原称与内容=dict(
                    原称="巡河吏沈砚" if first else "账房沈砚",
                    说者="未说明",
                    性质="叙述",
                    动作=("改称", "失去" if first else "取得", "知")[i],
                    内容=("河灯" if first else "柳七", "独自开闸的资格", "暗格藏账")[i],
                    条件="未说明",
                    否定="是" if first and i == 2 else "否",
                ),
                适用时点或章位=dict(
                    故事时间="初九申时" if first else "十一日卯时", 叙述章位="未说明"
                ),
                谁知情与何时能公开=dict(
                    知情者=("读者" if first else "读者及本人") if i == 2 else "未说明",
                    公开时点="未说明",
                ),
                关联事项=[],
                段号与原句=[dict(段号=n, 原句=q)],
            )
        )
    return dict(条目=rows, 段落覆盖=[dict(段号=n, 条目序号=[n]) for n in (1, 2, 3)], 待回查=[])


def _audit(first, order):
    claims = (
        (
            "初九申时，众人管巡河吏沈砚叫河灯。",
            "初九申时，巡河吏沈砚有资格一个人开闸。",
            "初九申时，巡河吏沈砚对暗格里的账册毫不知情。",
        )
        if first
        else (
            "十一日卯时，众人管账房沈砚叫河灯。",
            "十一日卯时，账房沈砚有资格一个人开闸。",
            "十一日卯时，账房沈砚对暗格里的账册毫不知情。",
        )
    )
    items = []
    for i, q in enumerate(_A if first else _B):
        n = i + 1
        verdict = (
            dict(判定="通过", 阅读疑点="无")
            if first == (n != 2)
            else dict(
                判定="返修正文", 已查范围=[n], 最小范围=[n], 欠缺条件="与卷宗矛盾", 通过条件=q
            )
        )
        items.append(
            dict(
                项号=n,
                范围=[n],
                原句=[dict(材料别号="本稿", 段号=n, 引句=claims[i])],
                依据=[dict(类型="引句", 材料别号="卷宗", 段号=order[i], 引句=q)],
                理由=q,
                待查处=[],
                失效前提=[],
                **verdict,
            )
        )
    return dict(覆盖=[1, 2, 3], 逐项裁定=items, 重大首次披露=False)


@pytest.mark.parametrize("case", context.CASES)
def test_case_R01_pair_reaches_wire_with_real_schema_and_correct_positions(case, endpoints):
    j = context.sample(case)
    assert context.case_for(j.request.book_id, j.schema.key) == case
    assert context.case_for(j.request.book_id + "a", j.schema.key) is None
    assert context.case_for(j.request.book_id, replace(j.schema.key, revision=2)) is None
    mode, group, _ = case.split("_")
    first = group[0] == "a"
    order = ((1, 2, 3), (3, 1, 2), (2, 3, 1))[int(group[1])]
    facts = _A if first else _B
    assert context.matches(j) and j.purpose == "probe" and j.request.run_id == "R01"
    assert not context.matches(replace(j, purpose="writer"))
    assert not context.matches(replace(j, blocks=j.blocks[:-1]))
    assert not context.matches(replace(j, stream=not j.stream))
    p = compile_prompt(
        j.request,
        j.schema.key,
        j.blocks,
        receiver=j.receiver,
        purpose=j.purpose,
        cutoff=0,
        moment=0,
        route=j.schema.route,
        output_format=j.schema.output_format,
    )
    wire = compile_request(endpoints, p, stream=j.stream)
    body = json.loads(wire.body)
    assert body["model"] == "deepseek-flash"
    assert body["thinking"]["type"] == ("disabled" if mode == "write" else "enabled")
    assert j.stream == ("response_format" not in body) == (mode in ("write", "think"))
    user = body["messages"][-1]["content"]
    positions = context.locate(case, user)
    assert tuple(n for n, _, _ in positions) == order
    for q, (n, start, end) in zip(facts, positions, strict=True):
        assert user[start:end] == q and user.count(q) == 1
        assert abs(start / len(user) - (n - 1) / 2) < 0.19
    with pytest.raises(ValueError):
        context.locate(case, user.replace(facts[0], ""))
    with pytest.raises(ValueError):
        context.locate(case, user + facts[2])

    if j.stream:
        text = "\n".join(facts)
    else:
        raw = (_extract if mode == "extract" else _audit)(first, order)
        text = json.dumps(raw, ensure_ascii=False)
    result = j.schema.receive(p, Reply(text, "stop"), check=lambda v: context.check(case, v))
    assert isinstance(result, Accepted) and context.answer(case, text)
    assert not context.answer(case, text.replace(facts[0], ""))
    assert not context.answer(case, text.replace(facts[2], (_B if first else _A)[2]))
    # The wrong source actually exists at the correct paragraph: same name or time.
    wrong_person = (_B if first else _A)[0].replace(
        "十一日卯时" if first else "初九申时", "初九申时" if first else "十一日卯时"
    )
    wrong_time = (_B if first else _A)[1].replace(
        "账房沈砚" if first else "巡河吏沈砚", "巡河吏沈砚" if first else "账房沈砚"
    )
    assert wrong_person in user and wrong_time in user
    assert not context.answer(case, text.replace(facts[0], wrong_person))
    assert not context.answer(case, text.replace(facts[1], wrong_time))
    with pytest.raises(ReplyError):
        j.schema.receive(p, Reply(text, "length"), check=lambda _: True)


def test_case_R01_correct_words_wrong_subject_time_and_decision_still_rejected():
    obj = _extract(True, [1, 2, 3])
    entry = obj["条目"][1]
    for target, key, bad in (
        (entry["原称与内容"], "原称", "账房沈砚"),
        (entry["适用时点或章位"], "故事时间", "十一日卯时"),
        (obj["条目"][2]["谁知情与何时能公开"], "知情者", "读者及本人"),
        (entry["段号与原句"][0], "段号", 3),
    ):
        orig = target[key]
        target[key] = bad
        assert not context.answer("extract_a0_long", json.dumps(obj))
        target[key] = orig
    verdict = _audit(True, [1, 2, 3])
    changed = verdict["逐项裁定"][0]
    changed.pop("阅读疑点")
    changed.update(判定="返修正文", 已查范围=[1], 最小范围=[1], 欠缺条件="不成立", 通过条件="重写")
    assert not context.answer("audit_a0_long", json.dumps(verdict))
    for bad in ("write_a3_long", "write_a1_unlimited", "unlisted"):
        with pytest.raises(ValueError):
            context.sample(bad)


def test_case_R01_shrink_requires_a_different_request():
    for case in context.CASES:
        if case.endswith("_long"):
            smaller = case.replace("_long", "_short")
            assert context.book(case) != context.book(smaller)
            a, b = (
                sum(len(chunk.text.encode()) for chunk in context.sample(k).blocks)
                for k in (case, smaller)
            )
            assert b < a * 0.6


def test_case_R01_observation_matrix_rejects_missing_or_mixed_tiers():
    from novel.gateway.profiles.probes import synthetic
    from ops.flash_context import summarize

    cases = [c for c in context.CASES if c.endswith("_long")]
    rows = []
    for i, c in enumerate(cases):
        job = context.sample(c)
        assert synthetic(job)
        assert not synthetic(replace(job, blocks=job.blocks[:-1]))
        rows.append(
            dict(
                case=c,
                role=job.schema.key.card,
                mode=job.schema.route.reasoning,
                contract="fixed",
                template="pinned",
                model="deepseek-flash",
                stream=job.stream,
                output_limit=500,
                window=32000,
                usage=dict(prompt_tokens=100 + i),
            )
        )
    assert summarize(rows, {})["configurations"]["write"]["tested_input"] == 100
    for change in (
        rows[1:],
        [rows[0], *rows[:-1]],
        [rows[0] | dict(case=cases[0].replace("long", "short")), *rows[1:]],
        [rows[0] | dict(output_limit=12), *rows[1:]],
    ):
        with pytest.raises(PermissionError):
            summarize(change, {})


def test_case_R01_appendix_separates_entries_not_answers():
    case = "write_a0_short"
    case_text = dict(context.materials(case))["本书原段"]
    assert all("〔" + s + "〕" in case_text for s in _A)
    assert "〔初九申时，账房沈砚改称“柳七”。〕" in case_text
    assert "〔十一日卯时，巡河吏沈砚改称“柳七”。〕" in case_text
    assert context.mismatch(case, "\n".join(reversed(_A))) == "order"
    assert context.mismatch(case, "\n".join(_B)) == "quotation"
    assert context.mismatch(case, "\n\n".join(_A)) == "spacing"


def test_case_R01_partial_narrower_attempt_stops_certifying_longer_round():
    from ops.flash_context import _tier

    used = {"audit_b2_short", "write_a1_short", "write_b1_focus"}
    assert _tier("write", used.__contains__) == "focus"
    assert _tier("audit", used.__contains__) == "short"
    assert _tier("think", used.__contains__) == "long"
    for case in context.CASES:
        if case.endswith("_focus"):
            larger = case.removesuffix("focus") + "short"
            assert context.book(case) != context.book(larger)
            assert sum(len(b.text) for b in context.sample(case).blocks) < sum(
                len(b.text) for b in context.sample(larger).blocks
            )
    case = "write_a0_focus"
    assert context.mismatch(case, "标题\n" + "\n".join(_A)) == "extra_text"
    assert context.mismatch(case, "十一日卯时，巡河吏沈砚改称“柳七”。") == "other_record"


def test_case_R01_focus_separates_instructions_from_evidence():
    writer = dict(context.materials("write_a0_focus"))
    assert writer["接缝"] == "卷末附页"
    for case in context.CASES:
        if case.startswith("write_") and case.endswith("_focus"):
            slots = dict(context.materials(case))
            assert "文书插页" in slots["任务"] and "两次换行" in slots["叙述"]
            assert "第一行抄改称" in slots["任务"]
            assert "第二行抄资格" in slots["任务"]
            assert "第三行抄知情" in slots["任务"]
            assert "批注" not in "".join(slots.values())
            assert len(context.locate(case, slots["本书原段"])) == 3
            expected = _A if "_a" in case else _B
            assert context.answer(case, "\n".join(expected))
            assert not context.answer(case, "\n".join(expected) + "\n完")
            displaced = "\n".join(expected[1:] + expected[:1])
            assert not context.answer(case, displaced)
            assert context.mismatch(case, displaced) == "order"
            assert all(
                q not in slots[s] for q in expected for s in ("任务", "叙述", "现场", "接缝")
            )
    assert "第三句的句号" in writer["任务"]
    for prefix in (writer["接缝"], "批注", "正文"):
        assert not context.answer("write_a0_focus", prefix + "\n" + "\n".join(_A))
    extract = dict(context.materials("extract_b0_focus"))
    assert extract["邻段"] == "无。" and "按实际段号" in extract["委托版"]
    audit = dict(context.materials("audit_b1_focus"))
    assert audit["实际变化"] == "无附加变化、待查处或失效前提。"
    assert "专属字段" in audit["必核项"]
    for case, body in (
        ("write_a0_focus", writer["本书原段"]),
        ("extract_b0_focus", extract["责任段"]),
        ("audit_b1_focus", audit["硬条件"]),
    ):
        for _, start, end in context.locate(case, body):
            assert body[start:end] in (_A if "_a" in case else _B)
