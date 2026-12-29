"""D05. The public projection can never copy a private rationale or an invented obligation."""

import json
from copy import deepcopy

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.prompts.compile import Budget
from tests import test_commission_extract as first
from tests import test_commission_resolve as second
from tests import test_commission_verify as third
from tests.test_commission_extract import source as source

pytestmark = pytest.mark.offline
PUBLIC = "可公开的叙述偏好是语气平实。"
SECRET = "沈禾的真实身份是柳荫。"
END = "最后沈禾把账簿留在渡口。"
ROLES = {
    **third.ROLES,
    "I04": Receiver("I04", "deepseek", "cn", 0, False, False),
    "B03": Receiver("B03", "deepseek", "cn", 0, False, False),
}


@pytest.fixture
def api():
    from novel.book import intent

    return intent


@pytest.fixture
def ready(api, request, monkeypatch):
    from novel.book import resolve, verify

    monkeypatch.setattr(first, "FIRST", PUBLIC + SECRET + "见附件1第1段。" + "阴。" * 13)
    monkeypatch.setattr(first, "SECOND", END + "雨。" * 12)
    monkeypatch.setattr(second, "TASK", PUBLIC)
    monkeypatch.setattr(second, "NEGATIVE", END)
    preference = first.entry(1, 1, PUBLIC, "偏好", "语气平实")
    preference["谁知情与何时能公开"]["公开时点"] = "可公开"
    secret = first.entry(2, 1, SECRET, "设定", "本名为柳荫")
    secret["谁知情与何时能公开"]["公开时点"] = "终章"
    ending = first.entry(1, 2, END, "设定", "留下账簿")

    def answer(batch):
        if batch == 1:
            return dict(
                条目=[preference, secret], 段落覆盖=[dict(段号=1, 条目序号=[1, 2])], 待回查=[]
            )
        return dict(
            条目=[ending],
            段落覆盖=[dict(段号=2, 条目序号=[1]), dict(段号=3, 条目序号=[])],
            待回查=[],
        )

    monkeypatch.setattr(first, "answer", answer)
    case = request.getfixturevalue("source")
    service, store = second.d02(resolve, case)
    response = second.response()
    response["关联"][0]["段号与引句"][1]["引句"] = SECRET
    replay, gw = second.make_gateway(resolve, case, response, service, store)
    resolve.Resolution(gw, store, second.TARGET).execute(1)
    replay.finish()
    reply = third.report(
        third.line(1, 1, PUBLIC),
        third.line(1, 2, SECRET),
        third.line(2, 3, END),
        third.line(3, "无须登记", first.THIRD, "无须登记"),
    )
    third.send(verify, case, gw, "compare", reply)
    return case, gw


def claim(n, pos, quote, kind, strength, owner, meaning):
    return dict(
        编号=n,
        类别=kind,
        强度=strength,
        解释=meaning,
        对应候选=owner,
        依据=[dict(段号=pos, 引句=quote)],
        查过段号=[pos],
        理由="原文如此",
        另一种读法="未说明",
        缺项="未说明",
        失效条件="本段调整时",
        限制范围=[],
        需回读段号=[],
    )


def main():
    style = claim(1, 1, PUBLIC, "明确", "偏好", [1], PUBLIC)
    identity = claim(2, 1, SECRET, "明确", "设定", [2], SECRET)
    ending = claim(3, 2, END, "合理推断", "参考", [], "重点或在归还账簿")
    ending.update(另一种读法="也可能着重写离开", 理由="物件留在渡口")
    return dict(
        整书意图=[identity, ending],
        叙述与阅读感受=[style],
        可变处和待辨处=[],
        可见短版=[dict(条目编号=1, 候选号=1, 段号=1, 短句=PUBLIC, 强度="偏好")],
    )


def send(api, ready, mode, data, *, denied=False, **kwargs):
    case, gw = ready
    service, store = case[1:3]
    agent = api.Intention(gw, store, ROLES, **kwargs)
    (step,) = agent.schedule()
    job = agent.job(step)
    assert job.schema.key.mode == mode
    frozen = gw.prepare(job).frozen
    instruction = json.loads(json.loads(frozen.data)["body"])["messages"][1]["content"]
    assert not job.tools
    replay, client = third.transport(case, step, frozen, data)
    work = api.Intention(client, store, ROLES, **kwargs)
    if denied:
        with pytest.raises(DispatchError, match="schema_error"):
            work.execute(step)
    else:
        ref = work.execute(step)
        assert work.execute(step) == ref
    replay.finish()
    assert len(replay.receipts()) == 1
    return instruction


def test_case_D05_projection_rewrite_revocation_and_local_invalidation(api, ready):
    case, gw = ready
    svc = case[1]
    raw = main()
    raw["可见短版"][0]["短句"] = SECRET
    original = send(api, ready, "main", raw)
    assert (
        original.index(PUBLIC)
        < original.index(SECRET)
        < original.index(END)
        < original.index(first.THIRD)
    )
    assert svc.db.read(lambda c: c.execute("SELECT count(*) FROM intent_short").fetchone()[0]) == 0
    with pytest.raises(ValueError, match="incomplete_intent"):
        svc.db.read(lambda c: api.results(c, svc.book))
    msg = send(api, ready, "main", main())
    assert "重拟" in msg
    assert api.Intention(gw, case[2], ROLES).schedule() == ()
    private = svc.db.read(lambda c: api.results(c, svc.book))
    assert {x.note.编号 for x in private.items} == {1, 2, 3}
    assert SECRET in repr(private.items)
    assert all(x.revision == 1 and x.evidence for x in private.items)
    shortened = svc.db.read(lambda c: api.results(c, svc.book, changed=(2,)))
    assert {x.note.编号 for x in shortened.items} == {1, 2}
    brief = svc.db.read(lambda c: api.public(c, svc.book))
    assert len(brief) == 1 and brief[0].text == PUBLIC and brief[0].strength == "偏好"
    assert "柳荫" not in repr(brief) and "归还账簿" not in repr(brief)
    assert svc.db.read(lambda c: api.public(c, svc.book, allow=())) == ()
    assert svc.db.read(lambda c: api.public(c, svc.book, changed=(1,))) == ()
    assert svc.db.read(lambda c: api.public(c, svc.book, changed=(2,))) == brief
    assert svc.db.read(lambda c: api.public(c, svc.book, recipient="W04")) == ()
    assert gw.committer.current().memory == 0


def test_case_D05_no_hardening_or_unanchored_evidence(api, ready):
    raw = main()
    raw["整书意图"][1]["强度"] = "未来硬要求"
    send(api, ready, "main", raw, denied=True)


def test_case_D05_sensitive_interpretation_gets_blind_review(api, ready):
    data = main()
    data["整书意图"][1]["限制范围"] = ["结局"]
    send(api, ready, "main", data)
    svc = ready[0][1]
    blind = send(
        api,
        ready,
        "independent",
        dict(独读=[dict(段号=2, 必要含义="只说留在渡口", 仍可有的读法=["托管"])]),
    )
    assert END in blind and "归还账簿" not in blind and SECRET not in blind
    compared = third.report(third.line(2, 3, END, "解释过强"), conclusion="材料不足")
    msg = send(api, ready, "compare", compared)
    assert "归还账簿" in msg and "只说留在渡口" in msg
    plan = svc.db.read(lambda c: api.results(c, svc.book))
    assert {x.note.编号 for x in plan.items} == {1, 2}
    assert len(svc.db.read(lambda c: api.public(c, svc.book))) == 1


def test_case_D05_long_commission_reads_in_order_then_reopens_originals(api, ready):
    def counter(route, text):
        return 50000 if "整读模式" in text else max(1, len(text))

    budget = Budget(counter=counter)
    one = deepcopy(main())
    one["整书意图"].pop()
    one["可见短版"] = []
    start = send(api, ready, "batch", one, budget=budget)
    two = deepcopy(main())
    two["整书意图"].pop(0)
    two["叙述与阅读感受"] = []
    two["可见短版"] = []
    end = send(api, ready, "batch", two, budget=budget)
    assert PUBLIC in start and END not in start and END in end
    merge = send(api, ready, "merge", main(), budget=budget)
    assert "分批记录" in merge and "关键原段" in merge and PUBLIC in merge and END in merge
    svc = ready[0][1]
    assert len(svc.db.read(lambda c: api.results(c, svc.book)).items) == 3


def test_case_D05_new_explicit_claim_reopens_only_its_original_scope(api, ready, monkeypatch):
    from novel.book import verify

    case, gw = ready
    svc, store = case[1:3]
    raw = main()
    raw["整书意图"].append(claim(4, 3, first.THIRD, "明确", "设定", [], first.THIRD))
    send(api, ready, "main", raw)
    before = verify.Verification.reopen

    def stop(self, paragraphs, reason):
        assert paragraphs == (3,)
        before(self, paragraphs, reason)
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(verify.Verification, "reopen", stop)
        with pytest.raises(InterruptedError):
            api.Intention(gw, store, ROLES).schedule()
    independent = dict(独读=[dict(段号=3, 必要含义="没有另行约定", 仍可有的读法=[])])
    compare = third.report(third.line(3, "无须登记", first.THIRD, "无须登记"))
    for mode, expected in (("independent", independent), ("compare", compare)):
        v = verify.Verification(gw, store, third.ROLES)
        (step,) = v.schedule()
        job = v.job(step)
        assert job.schema.key.mode == mode
        assert all(SECRET not in b.text and END not in b.text for b in job.blocks)
        frozen = gw.prepare(job).frozen
        replay, client = third.transport(case, step, frozen, expected)
        verify.Verification(client, store, third.ROLES).execute(step)
        replay.finish()
    msg = send(api, ready, "main", main())
    assert "已更新证据" in msg
    result = svc.db.read(lambda c: api.results(c, svc.book))
    assert {n.note.编号 for n in result.items} == {1, 2, 3}
    assert svc.db.read(lambda c: c.execute("SELECT count(*) FROM verify_steps").fetchone()[0]) == 3


def test_case_D05_wrong_grant_and_withdrawal_between_reviews(api, ready):
    case, _ = ready
    svc = case[1]
    raw = main()
    raw["整书意图"][1]["限制范围"] = ["身份"]
    send(api, ready, "main", raw)
    send(api, ready, "independent", dict(独读=[dict(段号=2, 必要含义="放下账簿", 仍可有的读法=[])]))
    send(api, ready, "compare", third.report(third.line(2, 3, END)), allow=())
    assert svc.db.read(lambda c: api.public(c, svc.book)) == ()
    assert svc.db.read(lambda c: c.execute("SELECT count(*) FROM intent_short").fetchone()[0]) == 0
    assert len(svc.db.read(lambda c: api.results(c, svc.book)).items) == 3


def test_case_D05_unsupported_quote_cannot_become_an_obligation(api, ready):
    wrong = main()
    wrong["整书意图"][0]["依据"][0]["引句"] = "真实身份是柳荫。"
    send(api, ready, "main", wrong, denied=True)


def test_case_D05_caller_can_only_narrow_publicity_and_overlap_is_private(api, ready):
    from dataclasses import replace

    from novel.book import verify
    from novel.book.intent.protocol import permissions

    svc = ready[0][1]
    data = svc.db.read(lambda c: verify.results(c, svc.book))
    item = data.approved[1]

    def as_note(text):
        proof = item.item.段号与原句[0].model_copy(update={"原句": text})
        return replace(item, item=item.item.model_copy(update={"段号与原句": [proof]}))

    ordinary = "叙述语气尽量平实。"
    simple = as_note(ordinary)
    allowed = replace(data, approved={1: simple})
    granted = api.Permit(svc.book, 1, 1, ordinary)
    assert api.automatic(svc.book, allowed) == (granted,)
    assert not api.automatic(
        svc.book, replace(data, approved={1: as_note("语气平实，身份留待终章。")})
    )
    secret = replace(data.approved[2], evidence=simple.evidence)
    both = replace(allowed, approved={1: simple, 2: secret})
    assert not api.automatic(svc.book, both)
    assert not permissions(svc.book, both, (granted,))
    assert not permissions(svc.book, allowed, (replace(granted, revision=2),))
    assert not permissions(svc.book, data, (api.Permit(svc.book, 2, 1, SECRET),))
    assert not permissions(svc.book, replace(allowed, unresolved={2: secret}), None)


def test_case_D05_different_ending_invalidates_only_dependent_interpretations(api, ready, tmp_path):
    from novel.book import extract
    from novel.bootstrap import intake
    from novel.bootstrap.database import book_database
    from novel.bootstrap.material import book_store

    case, _ = ready
    cfg, svc, store, _ = case
    send(api, ready, "main", main())
    outline = tmp_path / "second.txt"
    outline.write_text(first.FIRST + "\n" + first.SECOND.replace(END, "沈禾带着账簿上船了。"))
    revision = intake.submit(
        cfg, "另版申请", outline, tmp_path / "list.json", tmp_path / "other", runtime=svc.runtime
    )
    book = revision["book_id"]
    before = svc.db.read(lambda c: extract.read(c, svc.book, store))
    with book_database(cfg, book) as db:
        after = db.read(lambda c: extract.read(c, book, book_store(cfg, book)))
    affected = api.changed_paragraphs(before, after)
    assert affected == (2,)
    retained = svc.db.read(lambda c: api.results(c, svc.book, changed=affected))
    assert {i.note.编号 for i in retained.items} == {1, 2}


def test_case_D05_reread_recovers_and_waits_for_proceed(api, ready, monkeypatch):
    from novel.gateway.tools import Broker

    case, gw = ready
    _, svc, store, _ = case
    draft = main()
    draft["整书意图"][1]["需回读段号"] = [2]
    send(api, ready, "main", draft)
    broker = Broker(svc, store, lambda *_: first.GRANT)
    captured = []
    before = broker.open

    def stop(q, lease):
        turn = before(q, lease)
        if lease:
            captured.append(gw.prepare(turn.job).frozen)
            raise InterruptedError
        return turn

    def agent(client):
        return api.Intention(client, store, ROLES, broker=broker)

    with monkeypatch.context() as patch:
        patch.setattr(broker, "open", stop)
        with pytest.raises(InterruptedError):
            agent(gw).schedule()
        decision = dict(
            决定="回读原段",
            条目=[
                dict(
                    材料编号="M1",
                    起段偏移=-1,
                    止段偏移=0,
                    疑点="开头是否提示物件归属",
                    用途="核归还一说",
                )
            ],
        )
        replay, client = third.transport(case, 2, captured[0], decision)
        with pytest.raises(InterruptedError):
            agent(client).schedule()
        replay.finish()
        assert not agent(gw).pending()
    assert len(captured) == 2
    replay, client = third.transport(case, 3, captured[1], dict(决定="继续"))
    assert agent(client).schedule() == (2,)
    replay.finish()
    msg = send(api, ready, "main", main(), broker=broker)
    assert "回取获准上下文" in msg and "核归还一说" not in msg
    assert svc.db.read(lambda c: c.execute("SELECT count(*) FROM tool_rounds").fetchone()[0]) == 2
