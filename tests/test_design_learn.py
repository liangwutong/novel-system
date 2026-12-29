"""H10. Real G08, G12, G13, W01 and T05 with book-local grants and a G09-11 receipt fixture."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, Rule
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.learning.compose import Link, Offer
from novel.learning.question import Desk, Permit
from novel.learning.receipts import Provenance
from novel.library.read import Ref
from tests import test_gateway_approval as review
from tests import test_learning_question as question
from tests import test_rights as rights
from tests.test_design import choice, result
from tests.test_memory_inquiry import BOOK
from tests.test_planning_split import case as case
from tests.test_planning_split import design, direct, issue, record
from tests.test_planning_split import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg(tmp_path):
    base, conf = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in review.URLS.items())
    )
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["summary","planning","review"]')
    return replace(load_config(conf, base=base, environ={}), _identity=("replay", 501))


@pytest.fixture
def enabled(case, tmp_path, cfg):
    from novel.planning.design import Learning, Reading

    s, replay, b, _ = case
    index, pin = rights.bundle(tmp_path / "pack")
    reader, ledger = rights.reader(tmp_path, (pin,))
    reader = replace(reader, project=BOOK)
    receiver = Receiver("P05", "deepseek", "cn", 0, False, False)
    rules = tuple(
        replace(r, receiver=review.REVIEWER if r.receiver.role == "W01" else receiver)
        if r.receiver
        else r
        for r in rights.RULES
    )
    grant = replace(rights.grant(index), project=BOOK, purpose="planning", rules=rules)
    compare = replace(
        grant,
        name="独立复核",
        purpose="review",
        rules=tuple(Rule(action, rights.MID) for action in (Action.READ, Action.COMPARE)),
    )
    ledger.issue(grant)
    ledger.issue(compare)
    secondary = question.Replies(replay.runtime)

    def send(raw, *, fingerprint, verified):
        transport = secondary if json.loads(raw)["locator"]["card"] in ("L04", "W01") else replay
        return transport(raw, fingerprint=fingerprint, verified=verified)

    send.runtime = replay.runtime
    service = s.gateway.service
    s.gateway = gw = replay_gateway(
        cfg,
        service,
        Authority(lambda *_: review.GRANT, reader),
        replay=send,
        approval=Approvals(service),
    )
    permit = Permit("b" * 64, 2, 3)
    desk = Desk(gw, gw, lambda _: permit, replace(receiver, role="L04"), review.REVIEWER)
    received = []

    def study(raw):
        assert "渡口" not in raw.decode() and "老方" not in raw.decode()
        received.append(raw)
        ref = Ref(sha256(raw).hexdigest(), 1, grant.catalog)
        link = Link(ref, "a" * 64, "c" * 64, (rights.MID,), True, None)
        origin = Provenance(ref, "同源甲", "d" * 64, "e" * 64, compare)
        return Reading(
            (Offer(ref, grant),),
            lambda identity: (link,) if identity == ref.request else (),
            (origin,),
        )

    return s, replay, b, secondary, Learning(desk, study, ("老方", "渡口")), received


def state(c, n):
    from novel.planning.design import Fact, State

    return State(
        "本章关系",
        facts=(Fact("原持有人", "原件", "归还", "昨夜", "在场", "已发生", "M1"),),
        impact="关系转折",
        mutable=True,
    )


@pytest.mark.parametrize("trigger", ["closed", "ordinary", "continue", "merge"])
def test_case_H10_open_choice_only_one_approved_integration(enabled, trigger):
    from novel.planning.design import Design

    s, replay, b, secondary, learning, seen = enabled
    item = design(1)
    if trigger != "ordinary":
        item["影响类型"] = "关系转折"
    replay.frames = direct(item) + [("P05", choice())]
    if trigger == "continue":
        secondary.frames = [("L04", question.GO)]
    elif trigger == "merge":
        secondary.frames = [
            ("L04", question.SAMPLE),
            ("W01", {"条目": [review.ALLOW]}),
            ("W01", {"条目": [review.ALLOW]}),
        ]
        replay.frames.append(
            ("P05", dict(choice(), 拟议决定=dict(行动="先归还再请证人", 可改处=["渡口"])))
        )
    plan = s.run(11, "主动", b)
    d = Design(
        s,
        11,
        "主动",
        b,
        read=lambda c, n: replace(state(c, n), mutable=trigger != "closed"),
        learning=learning,
    )
    d.execute(plan.nodes[0].task)
    assert not replay.frames and not secondary.frames
    assert d.result().action == ("先归还再请证人" if trigger == "merge" else "请见证人在场")
    assert len(seen) == int(trigger == "merge")
    if trigger == "merge":
        assert replay.calls[-1]["locator"]["mode"] == "merge"
        assert "甲停步" in replay.calls[-1]["body"]
        assert "甲停步" not in replay.calls[-2]["body"]
        assert (
            s.db.read(lambda c: c.execute("SELECT count(*) FROM learning_uses").fetchone()[0]) == 1
        )


def test_case_H10_explicit_and_automatic_share_receipt_only_once(enabled):
    from novel.planning.design import Design

    s, replay, b, secondary, learning, seen = enabled
    b = replace(b, independent="双方核对原件")
    request = design(1, op="学习", optional=True)
    action = design(2, after=(1,))
    action.update(影响类型="关系转折", 卡号="S02")
    replay.frames = issue(request, action) + [
        ("P05", choice()),
        ("P05", choice(used=(1,))),
        ("P06", result((2,))),
    ]
    secondary.frames = [
        ("L04", question.SAMPLE),
        ("W01", {"条目": [review.ALLOW]}),
        ("W01", {"条目": [review.ALLOW]}),
    ]
    p = s.run(11, "合读", b)
    d = Design(s, 11, "合读", b, read=state, learning=learning)
    for n in p.nodes:
        d.execute(n.task)
    d.execute(p.merge)
    hand = d.result()
    assert hand.used == (p.nodes[1].task,) and len(seen) == 1
    assert all("甲停步" not in c["body"] for c in replay.calls if c["locator"]["card"] == "P06")
    assert len(hand.readings) == 1
    s.gateway.approval.revoke(hand.readings[0])
    with pytest.raises((ValueError, PermissionError), match="expired_example|missing_approval"):
        d.result()


def test_case_H10_optional_lookup_absence_retains_original(enabled):
    from novel.planning.design import Design

    s, replay, b, secondary, learning, _ = enabled
    replay.frames = direct(dict(design(1), 影响类型="关系转折")) + [("P05", choice())]
    secondary.frames = [("L04", question.SAMPLE), ("W01", {"条目": [review.ALLOW]})]
    n = s.run(11, "无结果", b).nodes[0]
    d = Design(s, 11, "无结果", b, read=state, learning=replace(learning, study=lambda raw: None))
    d.execute(n.task)
    assert d.result().action == "请见证人在场" and not d.result().readings
    assert record(s, n.task)["state"] == "done" and not secondary.frames


@pytest.mark.parametrize("allow", [True, False])
def test_case_H10_explicit_post_design_never_resends_on_denial(enabled, allow):
    from novel.planning.design import Design

    s, replay, b, secondary, learning, seen = enabled
    idea = dict(design(1), 影响类型="关系转折")
    request = design(2, op="学习", optional=True, after=(1,))
    replay.frames = issue(idea, request) + [("P05", choice())]
    if allow:
        replay.frames.append(("P05", choice(used=(1,))))
    replay.frames.append(("P06", result((2,) if allow else (1,))))
    refusal = dict(
        范围="件1",
        决定="需改写",
        原句=[],
        依据=[dict(材料别号="限制", 段号=1, 引句="只读写法")],
        最小处置="消息退回",
        复查条件="改后复核",
    )
    secondary.frames = [
        ("L04", question.SAMPLE),
        ("W01", {"条目": [review.ALLOW]}),
        ("W01", {"条目": [review.ALLOW if allow else refusal]}),
    ]
    p = s.run(11, "后置", b)
    job = Design(s, 11, "后置", b, read=state, learning=learning)
    job.execute(p.nodes[0].task)
    assert not seen and len(secondary.frames) == 3
    job.execute(p.nodes[1].task)
    job.execute(p.merge)
    assert job.result().used == (p.nodes[1 if allow else 0].task,)
    assert len(job.result().readings) == int(allow) and len(seen) == 1
    assert not replay.frames and not secondary.frames


def test_case_H10_learning_lookup_returns_to_current_book(enabled, case):
    from novel.planning.design import Design
    from tests.test_memory_inquiry import ORIGINAL, batch, ok

    s, replay, b, secondary, learning, seen = enabled
    w02 = case[-1]
    replay.frames = direct(dict(design(1), 影响类型="关系转折")) + [("P05", choice())]
    secondary.frames = [("L04", question.LOCAL)]
    w02.expected = [batch(ok(4, 1, 1, ORIGINAL))]
    n = s.run(11, "先查原件", b).nodes[0].task
    job = Design(s, 11, "先查原件", b, read=state, learning=learning)
    job.execute(n)
    assert not secondary.frames and not w02.expected and not seen
    assert record(s, n)["state"] == "blocked" and not job.schedule()
    assert question.LOCAL["问题"] in job.missing(n)
