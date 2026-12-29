"""D04. Claims are independently checked against the original commission."""

import json
from copy import deepcopy

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from tests import test_commission_extract as first
from tests import test_commission_resolve as second
from tests.test_commission_extract import GRANT, NEGATIVE, TASK, THIRD, digest, encode, entry
from tests.test_commission_extract import source as source
from tests.transport import Replay

pytestmark = pytest.mark.offline
ROLES = {
    "I01": first.WHO,
    "I02": second.TARGET,
    "I03": Receiver("I03", "deepseek", "cn", 0, False, False),
    "B03": Receiver("B03", "deepseek", "cn", 0, False, False),
}


@pytest.fixture
def api():
    from novel.book import verify

    return verify


def line(n, owner, quote, kind="原文支持", others=()):
    return dict(
        来源段号=n,
        候选号或漏项=str(owner),
        原句=quote,
        判定=kind,
        理由="逐句对读",
        被影响事项=list(others),
    )


def report(*lines, conclusion="可发布"):
    return dict(
        逐项核对=list(lines),
        结论=conclusion,
        范围=sorted({row["来源段号"] for row in lines}),
        待补原句=[],
    )


def test_case_D04_permissions_bounds_and_exceptions(api):
    from novel.book.extract.protocol import Item

    def inspect(quote, edit=None):
        raw = entry(1, 1, quote, "未来硬要求", "公开账目")
        if edit:
            raw["原称与内容"].update(edit)
        return api.mismatch(Item.model_validate(raw), quote)

    assert inspect("沈禾可公开账目。")
    assert not inspect("沈禾必须公开账目。")
    assert inspect("沈禾必须公开账目，除非大雪封山。")
    assert not inspect("沈禾必须公开账目，除非大雪封山。", {"条件": "除非大雪封山"})
    assert inspect("沈禾不得公开账目。")
    assert inspect("沈禾最迟在第8章公开账目。")
    from novel.book.verify.protocol import _number

    for phrase, n in (("一百", 100), ("两千零一十", 2010), ("4,500", 4500)):
        assert _number(phrase) == n
    clause = "沈禾最迟在第一百章公开账目。"
    raw = entry(1, 1, clause, "未来硬要求", "公开账目")
    raw["关联事项"] = [
        dict(
            首项="1",
            次项="未说明",
            关系="取值",
            下界="无界",
            上界="1",
            单位="章",
            启用条件="未说明",
        )
    ]
    assert api.mismatch(Item.model_validate(raw), clause)
    raw["关联事项"][0]["上界"] = "100"
    assert not api.mismatch(Item.model_validate(raw), clause)


def test_case_D04_conflicts_require_same_action_time_and_condition(api):
    from novel.book.extract.protocol import Item

    left = entry(1, 1, "沈禾须取回签条。", "未来硬要求", "取回签条")
    right = entry(2, 2, "沈禾不得取回签条。", "禁令", "取回签条")
    right["适用时点或章位"]["叙述章位"] = "未说明"
    a = Item.model_validate(left)
    assert api.conflicting(a, Item.model_validate(right))
    for slot, field, value in (
        ("适用时点或章位", "叙述章位", "第三章前"),
        ("原称与内容", "条件", "雨天"),
        ("原称与内容", "原称", "阿桂"),
        ("原称与内容", "动作", "交账"),
    ):
        other = deepcopy(right)
        other[slot][field] = value
        assert not api.conflicting(a, Item.model_validate(other))
    assert not api.conflicting(Item.model_validate(right), Item.model_validate(right))


def boot(source):
    from novel.book import resolve

    service, store = second.d02(resolve, source)
    replay, gw = second.make_gateway(resolve, source, second.response(), service, store)
    resolve.Resolution(gw, store, second.TARGET).execute(1)
    replay.finish()
    return gw


def worker(api, source, gateway):
    return api.Verification(gateway, source[2], ROLES)


def send(api, source, gateway, expected, answer, *, denied=False):
    agent = worker(api, source, gateway)
    (step,) = agent.schedule()
    job = agent.job(step)
    frozen = gateway.prepare(job).frozen
    raw = json.loads(frozen.data)
    context = raw["context"]
    body = json.loads(raw["body"])
    key = job.schema.key
    assert (key.mode if key.card == "I03" else key.card) == expected
    assert not context["tools"]
    message = body["messages"][1]["content"]
    if expected == "independent":
        assert NEGATIVE in message and TASK not in message and THIRD not in message
        assert "候选与归并" not in message and "逐句对读" not in message
    if expected == "I01":
        assert "段号2" in message and TASK not in message and THIRD not in message
    replay, client = transport(source, step, frozen, answer)
    actual = worker(api, source, client)
    if denied:
        with pytest.raises(DispatchError, match="schema_error"):
            actual.execute(step)
    else:
        ref = actual.execute(step)
        assert actual.execute(step) == ref
    replay.finish()
    assert len(replay.receipts()) == 1
    return message


def independent():
    return dict(独读=[dict(段号=2, 必要含义="第三章前禁止取回。", 仍可有的读法=[])])


def compared():
    return report(
        line(1, 1, TASK),
        line(1, 2, TASK),
        line(2, 3, NEGATIVE),
        line(3, "无须登记", THIRD, "无须登记"),
    )


def test_case_D04_independent_and_comparison_are_separate(api, source):
    gateway = boot(source)
    send(api, source, gateway, "independent", independent())
    svc = source[1]
    with pytest.raises(ValueError, match="incomplete_verification"):
        svc.db.read(lambda c: api.results(c, svc.book))
    message = send(api, source, gateway, "compare", compared())
    assert "第三章前禁止取回。" in message and TASK in message
    assert not worker(api, source, gateway).schedule()
    out = svc.db.read(lambda c: api.results(c, svc.book))
    assert out.publishable and set(out.approved) == {1, 2, 3}
    assert gateway.committer.current().memory == 0


def test_case_D04_missing_coverage_cannot_publish(api, source):
    gateway = boot(source)
    send(api, source, gateway, "independent", independent())
    bad = compared()
    bad["逐项核对"].pop(0)
    send(api, source, gateway, "compare", bad, denied=True)
    svc = source[1]
    with pytest.raises(ValueError, match="incomplete_verification"):
        svc.db.read(lambda c: api.results(c, svc.book))


def altered(request, monkeypatch, text, kind="未来硬要求"):
    original = first.answer

    def answer(batch):
        data = original(batch)
        if batch == 2:
            data["待回查"] = []
            data["条目"] = [entry(1, 2, text, kind, "取回签条")]
        return data

    monkeypatch.setattr(first, "NEGATIVE", text)
    monkeypatch.setattr(second, "NEGATIVE", text)
    monkeypatch.setattr(first, "SECOND", text + "雨。" * 12)
    monkeypatch.setattr(first, "answer", answer)
    case = request.getfixturevalue("source")
    data = compared()
    data["逐项核对"][2]["原句"] = text
    return case, boot(case), data


@pytest.mark.parametrize("legacy", [False, True])
def test_case_D04_only_affected_bound_is_reextracted_then_rechecked(
    api, request, monkeypatch, legacy
):
    from novel.book import extract

    text = "沈禾最迟在第8章取回签条。"
    case, gw, initial = altered(request, monkeypatch, text)
    send(api, case, gw, "compare", initial)
    new = entry(1, 2, text, "未来硬要求", "取回签条")
    new["关联事项"] = [
        dict(
            首项="1",
            次项="未说明",
            关系="取值",
            下界="无界",
            上界="8",
            单位="章",
            启用条件="未说明",
        )
    ]
    reextract = dict(条目=[new], 段落覆盖=[dict(段号=2, 条目序号=[1])], 待回查=[])
    send(api, case, gw, "I01", reextract)
    person = second.person(4, "沈禾", category="事项")
    link = dict(来源候选号=4, 事项序号=1, 首项="4", 次项="未说明", 关系="取值", 时间锚="叙述章位")
    revision = second.proposal(second.group([(person, 2, text)], "关联两项要求", relations=[link]))
    if legacy:
        # Freeze as an older installation did, then resume with the regular worker.
        original = api.blocks

        def unversioned(book, scope, state, inputs):
            scope.pop("revision")
            return original(book, scope, state, inputs)

        with monkeypatch.context() as patch:
            patch.setattr(api, "blocks", unversioned)
            assert worker(api, case, gw).schedule() == (3,)
    retry = send(api, case, gw, "I02", revision)
    assert TASK not in retry and THIRD not in retry
    assert "来源批内序号" not in retry
    assert ("提及位置[]" in retry) if legacy else ('"candidate":4' in retry)
    msg = send(api, case, gw, "compare", report(line(2, 4, text)))
    assert TASK not in msg and THIRD not in msg and text in msg
    svc = case[1]
    out = svc.db.read(lambda c: api.results(c, svc.book))
    assert out.publishable and set(out.approved) == {1, 2, 4}
    assert [(g.决定, g.候选号) for g in out.groups] == [("保持不同", [1, 2]), ("关联两项要求", [4])]
    assert not svc.db.read(lambda c: extract.results(c, svc.book))[1].candidates[0].item.关联事项
    (limit,) = out.conditions
    assert (limit.lhs, limit.high, limit.low_state) == (4, 8, "无界")
    assert worker(api, case, gw).schedule() == ()


@pytest.mark.parametrize(("word", "kind"), [("可公开", "可选办法"), ("必须公开", "未来硬要求")])
def test_case_D04_ordinary_permission_and_obligation(api, request, monkeypatch, word, kind):
    text = f"沈禾{word}取回签条。"
    case, gw, initial = altered(request, monkeypatch, text, kind)
    send(api, case, gw, "compare", initial)
    svc = case[1]
    out = svc.db.read(lambda c: api.results(c, svc.book))
    assert out.publishable and out.approved[3].item.类别 == kind


def test_case_D04_unresolved_identity_is_rechecked_then_held(api, source):
    gateway = boot(source)
    send(api, source, gateway, "independent", independent())
    partial = compared()
    partial["逐项核对"][2]["判定"] = "指代未定"
    partial["结论"] = "材料不足"
    send(api, source, gateway, "compare", partial)
    retry = second.proposal(
        second.group([(second.person(3, "沈禾", category="事项"), 2, NEGATIVE)], "暂待辨认")
    )
    retry["未定项"] = [
        dict(候选号=3, 可能读法=["前任", "继任"], 可能所指=[], 缺证="任期", 影响="禁令对象")
    ]
    send(api, source, gateway, "I02", retry)
    send(
        api,
        source,
        gateway,
        "compare",
        report(line(2, 3, NEGATIVE, "指代未定"), conclusion="材料不足"),
    )
    svc = source[1]
    out = svc.db.read(lambda c: api.results(c, svc.book))
    assert not out.publishable and out.paused == (2,)
    assert set(out.approved) == {1, 2} and set(out.unresolved) == {3}
    assert not worker(api, source, gateway).schedule()


def transport(source, step, frozen, answer, *, model="deepseek-flash"):
    raw = json.loads(frozen.data)
    context = raw["context"]
    card = raw["locator"]["card"]
    if card in ("I01", "I02", "I03", "I04"):
        first.verify_flash(raw, 8000 if card in ("I01", "I02") else 16000)
    elif card == "B03" and raw["locator"]["mode"].startswith("I"):
        first.verify_flash(raw, 4000, thinking=False)
    frame = dict(
        model=model,
        id="review",
        usage=first.meter(66, 38),
        choices=[
            dict(
                index=0,
                message=dict(role="assistant", content=encode(answer).decode()),
                finish_reason="stop",
            )
        ],
    )
    event = dict(
        name=f"复核{step}",
        request=raw,
        sha256=frozen.fingerprint,
        frames=[encode(frame).decode()],
        bindings={},
        after=[],
        output_marks=[],
        fault=None,
        evidence=False,
    )
    deps = dict(
        rules="D04",
        models=model,
        materials=digest(encode(context["materials"])),
        protocol=context["contract"],
        prompts=context["template"],
    )
    case = encode(
        dict(
            schema=1,
            case="D04",
            reviewed=True,
            dependencies=deps,
            initial="intake1",
            assertions=["scope", "claims"],
            events=[event],
        )
    )
    cfg, service, _, _ = source
    replay = Replay(service.runtime, case, digest(case), dependencies=deps)
    client = replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=replay)
    return replay, client


def test_case_D04_cross_file_opposites_stay_together_and_each_quote_matters(api, source):
    from novel.book.extract import read
    from novel.book.extract.protocol import Item
    from novel.book.extract.results import Candidate
    from novel.book.resolve.materials import Inputs
    from novel.book.verify.ledger import Review
    from novel.book.verify.materials import select
    from novel.book.verify.protocol import assess

    _, svc, store, _ = source
    original = svc.db.read(lambda c: read(c, svc.book, store))
    rows = {n: original[1] for n in range(1, 33)}
    rows[33] = original[3]
    positive = "沈禾必须交账。"
    negative = "沈禾不得交账。"
    extra = "交账人为沈禾。"
    a = entry(1, 1, positive, "未来硬要求", "交账")
    a["段号与原句"].append(dict(段号=1, 原句=extra))
    b = entry(1, 33, negative, "禁令", "交账")
    b["适用时点或章位"]["叙述章位"] = "未说明"
    claims = {
        1: Candidate(1, Item.model_validate(a), ()),
        2: Candidate(2, Item.model_validate(b), ()),
    }
    current = Review(claims, [], set(), [], 2, 2, 33, [])
    inputs = Inputs(rows, claims, (), (), ())
    initial = select(current, inputs)
    assert initial["mode"] == "independent" and initial["paragraphs"] == [1, 33]
    current.done.update(range(2, 33))
    current.readings.update({1: None, 33: None})
    scope = select(current, inputs)
    assert scope["paragraphs"] == [1, 33]
    data = report(
        line(1, 1, positive, "冲突", [2]),
        line(33, 2, negative, "冲突", [1]),
        conclusion="委托相互冲突",
    )
    assert assess(api.Comparison.model_validate(data), scope, current, rows) is None
    data["逐项核对"].append(line(1, 1, extra))
    result = assess(api.Comparison.model_validate(data), scope, current, rows)
    assert result["paused"] == [1, 33] and result["approved"] == []


def test_case_D04_interrupted_tool_child_returns_only_authorized_read(api, source, monkeypatch):
    from novel.gateway.tools import Broker

    gw = boot(source)
    send(api, source, gw, "independent", independent())
    partial = compared()
    partial.update(结论="材料不足", 待补原句=[2])
    send(api, source, gw, "compare", partial)
    _, svc, store, _ = source
    broker = Broker(svc, store, lambda *_: GRANT)
    frozen = []
    before = broker.open

    def stop(q, lease):
        turn = before(q, lease)
        frozen.append(gw.prepare(turn.job).frozen)
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(broker, "open", stop)
        with pytest.raises(InterruptedError):
            api.Verification(gw, store, ROLES, broker=broker).schedule()
    decision = dict(
        决定="回读原段",
        条目=[
            dict(材料编号="M1", 起段偏移=-1, 止段偏移=-1, 疑点="前段动作是谁执行", 用途="核指代")
        ],
    )
    replay, client = transport(source, 3, frozen[0], decision)
    active = api.Verification(client, store, ROLES, broker=broker)

    def after_read(q, lease):
        if lease is None:
            return before(q, lease)
        stop(q, lease)

    with monkeypatch.context() as patch:
        patch.setattr(broker, "open", after_read)
        with pytest.raises(InterruptedError):
            active.schedule()
    replay.finish()
    assert len(frozen) == 2
    assert first.FIRST in json.loads(frozen[1].data)["body"]
    replay, client = transport(source, 4, frozen[1], {"决定": "继续"})
    active = api.Verification(client, store, ROLES, broker=broker)
    assert active.schedule() == (3,)
    replay.finish()
    assert len(replay.receipts()) == 1
    job = active.job(3)
    assert job.schema.key.mode == "independent"
    assert any(b.text == first.FIRST for b in job.blocks)
    assert not any(THIRD in b.text or b.slot == "候选与归并" for b in job.blocks)
    assert svc.db.read(lambda c: c.execute("SELECT count(*) FROM tool_rounds").fetchone()[0]) == 2


def test_case_D04_new_explicit_direction_in_intent_must_pass_original_again(api, source):
    gw = boot(source)
    send(api, source, gw, "independent", independent())
    send(api, source, gw, "compare", compared())
    svc = source[1]
    agent = worker(api, source, gw)
    token = digest(b"intent-7")
    assert agent.reopen((2,), token) == (3,)
    with pytest.raises(ValueError, match="incomplete_verification"):
        svc.db.read(lambda c: api.results(c, svc.book))
    assert agent.reopen((2,), token) == (3,)
    with pytest.raises(ValueError, match="scope"):
        agent.reopen((1,), token)
    send(api, source, gw, "independent", independent())
    send(api, source, gw, "compare", report(line(2, 3, NEGATIVE)))
    assert not agent.reopen((2,), token)
    assert len(svc.db.read(lambda c: api.results(c, svc.book)).receipts) >= 4
