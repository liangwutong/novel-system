"""Self-authored fixed decisions through book tasks, strict replies and two isolated roles."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.storage.commit import Committer
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from tests.test_commission_extract import meter, verify_flash
from tests.test_gateway_approval import (
    ALLOW,
    GRANT,
    KEY,
    ORIGIN,
    accept,
    block,
    digest,
    encode,
    request,
)
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
SAMPLE = dict(
    决定="请求范例",
    眼前写法="怎样让交接产生误解？",
    关系与处境="一人急于归还，另一人不敢收。",
    需读范围=dict(起="见面", 止="拒收后离开", 粒度="场景"),
    回避条件="避免靠第三人解释。",
)
LOCAL = dict(决定="先查本书", 对象="账簿", 问题="最后由谁保管？")
GO = {"决定": "直接继续"}


class Replies:
    def __init__(self, runtime):
        self.runtime = runtime
        self.calls = []
        self.frames = []

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        packet = json.loads(raw)
        key, reply = self.frames.pop(0)
        assert packet["locator"]["card"] == key
        assert not packet["context"]["tools"]
        self.calls.append(packet)
        verify_flash(packet, {"L04": 4000, "W01": 8000}[key], thinking=key == "W01")
        return (
            encode(
                dict(
                    id="synthetic",
                    model="deepseek-flash",
                    usage=meter(90, 65),
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(role="assistant", content=encode(reply).decode()),
                        )
                    ],
                )
            ),
        )


@pytest.fixture
def q():
    from novel.learning import question

    return question


@pytest.fixture
def env(q, tmp_path):
    base, conf = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text('[endpoints]\ndeepseek="https://api.deepseek.com"\n')
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["planning","review"]')
    cfg = load_config(conf, base=base, environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        Committer(db, runtime).accept(
            replace(request(1), expected=ORIGIN), reserved_book="甲", write=accept
        )
        service = LeaseService(db, runtime)
        replies = Replies(runtime)
        gw = replay_gateway(
            cfg, service, Authority(lambda *_: GRANT), replay=replies, approval=Approvals(service)
        )
        valid = [q.Permit("b" * 64, 2, 3)]
        desk = q.Desk(
            gw,
            gw,
            lambda t: valid[0],
            Receiver("L04", "deepseek", "cn", 0, False, False),
            Receiver("W01", "deepseek", "cn", 0, False, False),
        )
        topic = q.Topic(
            request(1),
            "交接",
            "开书",
            "规划",
            "限知",
            1,
            0,
            0,
            block("任务", "交还账册", 1),
            (block("本书依据", "持有人到场。", 2),),
            block("可变处", "交还还是拒收仍未定。", 3),
            block("外查限制", "只查交接前后。", 4),
            ("沈禾", "禾姑娘", "王室旧账", "旧台"),
            impact=2,
        )
        yield desk, topic, replies, valid


def owner(desk):
    return desk.service.claim(1, "父项", KEY)


@pytest.mark.parametrize(
    "stage,options,enabled",
    [
        ("开书", {}, True),
        ("开卷", {}, True),
        ("卷内滚动", {}, False),
        ("重大专项", {"event": "汇合"}, True),
        ("重大专项", {}, False),
        ("关键章", {"revisit": True}, True),
        ("关键章", {}, False),
        ("语体", {"first": True, "explicit": True, "sample": False}, True),
        ("语体", {"changed": True, "sample": True}, False),
        ("语体", {"changed": True, "sample": False}, True),
        ("开书", {"mutable": False}, False),
        ("开卷", {"drafted": False}, False),
    ],
)
def test_case_G08_stage_conditions_and_priority(q, env, stage, options, enabled):
    _, topic, *_ = env
    current = replace(topic, stage=stage, **options)
    assert q.trigger(current) == enabled
    assert q.choose([topic, replace(topic, impact=5)]).impact == 5


def ask(d, t, r, reply):
    r.frames.append(("L04", reply))
    task = d.open(t, owner(d), 5)
    assert task == 5
    return d.decide(t)


@pytest.mark.parametrize("reply", [LOCAL, GO])
def test_case_G08_no_external_for_book_lookup_or_continue(env, reply):
    d, t, r, _ = env
    answer = ask(d, t, r, reply)
    assert answer == reply
    assert d.pending_lookup(t) == (LOCAL if reply == LOCAL else None)
    assert d.release(t) is None
    assert len(r.calls) == 1


def test_case_G08_merge_recheck_and_revoke(q, env):
    d, t, r, p = env
    assert d.open(replace(t, stage="卷内滚动"), None, 5) is None
    p[0] = replace(p[0], queries=0)
    assert d.open(t, None, 5) is None
    p[0] = replace(p[0], queries=2)
    assert ask(d, t, r, SAMPLE) == SAMPLE
    assert d.open(replace(t, triggered_by="B03"), None, 7) == 5
    assert d.decide(t) == SAMPLE and d.release(t) is None
    r.frames.append(("W01", {"条目": [ALLOW]}))
    d.review(t, owner(d), 6)
    assert [x["locator"]["card"] for x in r.calls] == ["L04", "W01"]
    raw = d.release(t)
    assert d.release(t) == raw
    out = json.loads(raw)
    assert list(out) == [
        "眼前写法",
        "关系与处境",
        "需读范围",
        "回避条件",
        "匿名请求号",
        "用途凭证",
        "预算",
    ]
    assert out["用途凭证"] == "b" * 64 and out["预算"] == {"查询": 2, "选读": 3}
    assert all(
        v not in raw.decode() for v in ("限知", "旧台", "甲", "交还账册", "决定", "可发送", "开书")
    )
    assert d.release(replace(t, viewpoint="全知")) is None
    assert d.release(replace(t, purpose="主笔")) is None
    assert d.release(replace(t, stage="开卷")) is None
    old = p[0]
    p[0] = None
    assert d.release(t) is None
    p[0] = old
    packet = d.service.db.read(
        lambda c: c.execute("SELECT packet FROM send_reviews WHERE target_task=5").fetchone()[0]
    )
    assert d.reviewer.approval.revoke(packet) == 1
    assert d.release(t) is None


@pytest.mark.parametrize(
    "alter",
    [
        {"回避条件": "回避王 室，旧账"},
        {"眼前写法": "旧台！"},
        {"关系与处境": "禾姑", "需读范围": dict(起="娘出面", 止="离去", 粒度="场景")},
    ],
)
def test_case_G08_combined_leak_stays_local(env, alter):
    d, t, r, _ = env
    assert ask(d, t, r, SAMPLE | alter) == GO
    assert d.release(t) is None and len(r.calls) == 1


def test_case_G08_unapproved_cannot_leave(env):
    d, t, r, _ = env
    ask(d, t, r, SAMPLE)
    r.frames.append(
        (
            "W01",
            {
                "条目": [
                    dict(
                        决定="需改写",
                        范围="件1",
                        原句=[],
                        依据=[dict(材料别号="私有依据", 段号=1, 引句="沈禾")],
                        最小处置="消息缩小范围",
                        复查条件="排除身份推断",
                    )
                ]
            },
        )
    )
    assert d.review(t, owner(d), 6) == "需改写"
    assert d.release(t) is None


def test_case_G08_merge_pending_and_exposure_history(env):
    d, t, r, _ = env
    assert d.open(t, owner(d), 5) == 5
    duplicate = replace(t, triggered_by="B03")
    assert d.open(duplicate, None, 8) == 5
    r.frames.append(("L04", SAMPLE))
    assert d.decide(duplicate) == SAMPLE
    r.frames.append(("W01", {"条目": [ALLOW]}))
    d.review(t, owner(d), 6)
    assert d.release(t)
    another = replace(t, decision="拒绝")
    d.open(another, owner(d), 7)
    other = SAMPLE | {"眼前写法": "离开以后如何再见？"}
    r.frames.extend([("L04", other), ("W01", {"条目": [ALLOW]})])
    assert d.decide(another) == other
    assert d.review(another, owner(d), 8) == "可发送"
    assert SAMPLE["眼前写法"] in json.dumps(r.calls[-1]["body"], ensure_ascii=False)
    assert d.release(another)
    assert d.release(t) is None


def test_case_G08_writer_and_nonvisible_materials(env):
    d, t, r, _ = env
    with pytest.raises(ValueError, match="private_writer_request"):
        replace(t, purpose="主笔", choice=replace(t.choice, scope="private"))
    with pytest.raises(PermissionError, match="outside_scope"):
        d.open(replace(t, choice=replace(t.choice, moment=7)), None, 5)
    assert not r.calls


def test_case_G08_mixed_decision_has_no_handoff(env):
    d, t, r, _ = env
    with pytest.raises(PermissionError, match="schema_error"):
        ask(d, t, r, SAMPLE | {"问题": "借了什么？"})
    assert d.release(t) is None
