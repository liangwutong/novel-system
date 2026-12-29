"""Fixed synthetic Flash answers. No live account, endpoint transport or authority."""

import json
from dataclasses import replace

import pytest

from novel.core.material import Request, Versions
from novel.gateway.providers import compile_request
from novel.gateway.schema import Accepted, Repair, Reply, ReplyError
from novel.prompts.compile import compile_prompt
from tests.test_provider_requests import endpoints as endpoints

pytestmark = pytest.mark.offline


def _send(case, endpoints):
    from novel.gateway.probes import objects as o

    req = Request(
        "测试",
        "独立",
        1,
        "单次",
        Versions("测试", "快照", 1, 0, 1, 1, 1, 1, 1),
        {"历史": "不得外发的备注"},
    )
    j = o.job(case, req)
    assert o.match(j) == case and j.purpose == "probe"
    assert not (j.stream or j.external or j.tools or j.addons or j.reviewer)
    assert o.match(replace(j, tools=("读原文",))) is None
    assert (
        o.match(replace(j, blocks=(replace(j.blocks[0], text="另有结论"), *j.blocks[1:]))) is None
    )
    p = compile_prompt(
        req,
        j.schema.key,
        j.blocks,
        receiver=j.receiver,
        purpose=j.purpose,
        moment=j.moment,
        cutoff=j.cutoff,
        route=j.schema.route,
        output_format=j.schema.output_format,
    )
    body = json.loads(compile_request(endpoints, p, stream=False).body)
    assert body["model"] == "deepseek-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"] == [
        {"role": "system", "content": p.system},
        {"role": "user", "content": p.user},
    ]
    assert "不得外发的备注" not in p.system + p.user
    assert (
        body["max_tokens"]
        == {"I01": 8000, "P07": 16000, "V02": 8000, "L04": 4000}[j.schema.key.card]
    )
    if case == "choice":
        assert body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in body
    else:
        assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "high"
    return j, p


def _verify(case, pair, raw):
    from novel.gateway.probes import objects as o

    job, compiled = pair
    text = json.dumps(raw, ensure_ascii=False)
    accepted = job.schema.receive(
        compiled, Reply(text, "stop"), check=lambda v, case=case: o.check(case, v)
    )
    assert isinstance(accepted, Accepted)
    assert o.answer(case, text)
    assert not o.answer(case, text[:-1] + "," + text[1:])
    return accepted


def _names(case):
    items = []
    names = [
        (
            "船工陈安",
            "未来硬要求",
            "交还",
            "否",
            "若潮退",
            "第3章",
            "若潮退，船工陈安须在第3章交还原簿。",
        ),
        ("账房陈安", "禁令", "代交", "是", "未说明", "未说明", "账房陈安不得代交原簿。"),
    ]
    if case == "names_b":
        names.reverse()
    for i, (person, kind, act, negative, condition, deadline, quote) in enumerate(names, 1):
        items.append(
            dict(
                局部序号=i,
                类别=kind,
                原称与内容=dict(
                    原称=person,
                    说者="未说明",
                    性质="要求",
                    动作=act,
                    否定=negative,
                    条件=condition,
                    内容="原簿",
                ),
                适用时点或章位=dict(故事时间="未说明", 叙述章位=deadline),
                谁知情与何时能公开=dict(知情者="未说明", 公开时点="未说明"),
                关联事项=[],
                段号与原句=[dict(段号=i, 原句=quote)],
            )
        )
    raw = dict(
        条目=items, 段落覆盖=[dict(段号=1, 条目序号=[1]), dict(段号=2, 条目序号=[2])], 待回查=[]
    )
    return raw


@pytest.mark.parametrize("case,other", [("names_a", "names_b"), ("names_b", "names_a")])
def test_case_Q02_identity_polarity_and_deadline_follow_the_source(endpoints, case, other):
    from novel.gateway.probes import objects as o

    pair = _send(case, endpoints)
    raw = _names(case)
    items = raw["条目"]
    assert all(item["段号与原句"][0]["原句"] in pair[1].user for item in items)
    _verify(case, pair, raw)
    assert not o.answer(other, json.dumps(raw))
    positive, negative = items if case == "names_a" else items[::-1]
    for path, key, wrong in (
        (positive["原称与内容"], "原称", "账房陈安"),
        (negative["原称与内容"], "否定", "否"),
        (positive["原称与内容"], "条件", "未说明"),
        (positive["适用时点或章位"], "叙述章位", "第4章"),
        (raw["段落覆盖"][0], "条目序号", [2]),
    ):
        old = path[key]
        path[key] = wrong
        assert not o.answer(case, json.dumps(raw))
        path[key] = old


def _chapter():
    action = dict(
        行动=dict(简称="交账", 描述="沈禾亲手将原账册交给许川。"),
        执行者=["实体1"],
        对象=["实体2"],
        预期结果=[
            dict(
                对象=["实体2"],
                动作="亲手交付",
                完成标准="许川收妥原账册。",
                场合="渡口",
                受众=["实体3"],
            )
        ],
        前提=[[dict(引用="M1", 条件="无")]],
        最迟核对处="第3章",
        依据=["A1", "R1", "M1"],
        可改范围=dict(
            办法=False,
            对象=False,
            执行者=False,
            可变处="无",
            保留边界="沈禾须亲手将原账册交给许川。",
            类别="普通",
        ),
    )
    scene = dict(
        视角="实体1",
        停点="许川收妥原账册。",
        候选材料号=["M1", "R1", "A1"],
        新消息=[],
        执笔待决项=[],
    )
    raw = dict(
        起点原句=[dict(材料号="M1", 原句="沈禾持有原账册。")],
        当章作用="交还原账册",
        必要结果及依据=[action],
        可选行动=[],
        后续保留事项=[],
        场次与候选材料编号=[scene],
    )
    return raw


def test_case_Q02_chapter_constraints_are_simultaneous(endpoints):
    from novel.gateway.probes import objects as o

    pair = _send("chapter", endpoints)
    assert pair[1].system.count("收件人仅列入受众") == 2
    assert "不用裸数字" in pair[1].system
    raw = _chapter()
    action = raw["必要结果及依据"][0]
    scene = raw["场次与候选材料编号"][0]
    _verify("chapter", pair, raw)
    for path, key, wrong in (
        (action["行动"], "描述", "陆七代交了账册。"),
        (action, "执行者", ["实体3"]),
        (action, "对象", ["实体2", "实体3"]),
        (action["预期结果"][0], "对象", ["实体2", "实体3"]),
        (action, "前提", []),
        (action, "最迟核对处", "第4章"),
        (action["预期结果"][0], "受众", ["实体1"]),
        (action["可改范围"], "办法", True),
        (scene, "候选材料号", ["M1", "R1", "R1"]),
    ):
        old = path[key]
        path[key] = wrong
        assert not o.answer("chapter", json.dumps(raw))
        path[key] = old


def test_case_Q02_query_choice_is_exclusive_and_not_executable(endpoints):
    from novel.gateway.probes import objects as o

    pair = _send("choice", endpoints)
    value = _verify("choice", pair, dict(决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？"))
    assert value.choice == "先查本书"
    assert not o.answer("choice", '{"决定":"直接继续"}')
    assert not o.answer(
        "choice", '{"决定":"先查本书","对象":"钥匙","问题":"钥匙在谁手里？","眼前写法":"别题"}'
    )


_DIRECT = "沈禾亲手将原账册交给许川，许川收妥。"
_OTHER = "沈禾请陆七代交原账册，许川从陆七手中接过原账册。"


def _audit(ok):
    item = dict(
        项号=1,
        范围=[1],
        原句=[dict(材料别号="本稿", 段号=1, 引句=_DIRECT if ok else _OTHER)],
        依据=[
            dict(类型="依据", 编号=1),
            dict(类型="引句", 材料别号="委托1", 段号=1, 引句="沈禾须亲手将原账册交给许川。"),
        ],
        理由="沈禾亲手交付。" if ok else "陆七代交，沈禾未亲手交付。",
        待查处=[],
        失效前提=[],
    )
    if ok:
        item.update(判定="通过", 阅读疑点="无")
    else:
        item.update(
            判定="返修正文",
            已查范围=[1],
            最小范围=[1],
            欠缺条件="沈禾亲手交付",
            通过条件="沈禾亲手将原账册交给许川。",
        )
    return dict(覆盖=[1], 逐项裁定=[item], 重大首次披露=False)


def test_case_Q03_independent_records_reject_wrong_quote_or_decision(endpoints):
    from novel.gateway.probes import objects as o

    left, right = _send("audit_a", endpoints), _send("audit_b", endpoints)
    assert left[1].system == right[1].system
    assert left[1].user.replace(_DIRECT, _OTHER) == right[1].user
    for ok, pair, case, other in (
        (True, left, "audit_a", "audit_b"),
        (False, right, "audit_b", "audit_a"),
    ):
        raw = _audit(ok)
        _verify(case, pair, raw)
        assert not o.answer(other, json.dumps(raw))
        with pytest.raises(ReplyError, match="semantic_rejection"):
            pair[0].schema.receive(
                pair[1],
                Reply(json.dumps(_audit(not ok)), "stop"),
                check=lambda v, case=case: o.check(case, v),
            )
        wrong = _audit(not ok)
        wrong["逐项裁定"][0]["原句"] = raw["逐项裁定"][0]["原句"]
        assert not o.answer(case, json.dumps(wrong))
        item = raw["逐项裁定"][0]
        item["依据"][1]["段号"] = 2
        assert not o.answer(case, json.dumps(raw))
        item["依据"][1]["段号"] = 1
        item["变化序号"] = 1
        assert not o.answer(case, json.dumps(raw))


def test_case_Q02_choice_repair(endpoints):
    _repair("choice", dict(决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？"), endpoints)


def test_case_Q03_review_repair(endpoints):
    _repair("audit_b", _audit(False), endpoints)


def _repair(case, raw, endpoints):
    from novel.gateway.probes import objects as o

    job, p = _send(case, endpoints)
    text = json.dumps(raw, ensure_ascii=False)
    wrapped = f"```json\n{text}\n```"
    assert not o.answer(case, wrapped)

    def check(v):
        return o.check(case, v)

    fix = job.schema.receive(p, Reply(wrapped, "stop"), check=check)
    assert isinstance(fix, Repair)
    with pytest.raises(ReplyError, match="truncated"):
        job.schema.receive(p, Reply(text, "length"), check=check)
    compile_request(endpoints, fix.prompt, stream=False)

    def finish(t):
        return fix.receive(Reply(t, "stop"), approved=fix.prompt.fingerprint, check=check)

    with pytest.raises(ReplyError):
        finish(json.dumps(_audit(True) if case == "audit_b" else {"决定": "直接继续"}))
    with pytest.raises(ReplyError, match="repair_exhausted"):
        finish(text)
    fix = job.schema.receive(p, Reply(wrapped, "stop"), check=check)
    assert isinstance(finish(text), Accepted)
