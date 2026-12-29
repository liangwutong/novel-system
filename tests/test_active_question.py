"""G08. One real book pipeline, isolated replies and an anonymous handoff only after W01."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.database import book_database, catalog_database
from novel.core.material import RecordRef, Request
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import Gateway
from novel.gateway.dispatch.authority import Authority
from novel.learning.question import Desk, Permit, Topic
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from ops.story_gateway import assemble, standard_roles
from tests.test_active_intake import commission as commission
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW
from tests.test_learning_question import GO, LOCAL, SAMPLE
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


@pytest.fixture
def study(commission, monkeypatch, active_evidence):
    cfg, rt, submit = commission
    book = submit(target_chars=1_500_000)["book_id"]
    roles = tuple(
        r
        for r in standard_roles(Receiver("L04", "deepseek", "cn", 3600, True, True))
        if r.schema.key in (RoundKey("L04"), RoundKey("W01"))
    )
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(model, limits, limits) for model in (FLASH, PRO))
    permit = [Permit("b" * 64, 2, 3)]
    plans = [("P08", {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}), ("W01", {"条目": [ALLOW]})]
    sent = []
    send = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.request.book_id != book:
            # Only the anonymous selector may continue this handoff in a separate workbook.
            assert job.schema.key.card == "L05" and job.request.book_id.startswith("learning_")
            assert book not in packet.compiled.user
        elif job.purpose != "probe":
            active_evidence(packet.compiled, packet.wire)
            assert packet.compiled.tools == () and "B03" not in packet.compiled.template.parts
            assert packet.compiled.usage.window == 65536
            sent.append(packet.compiled)
        return send(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            env = json.loads(raw)
            card, answer = plans.pop(0)
            assert card == env["locator"]["card"]
            body = json.loads(env["body"])
            assert body["model"] == (FLASH if card == "W01" else PRO)
            assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "high"
            assert body["max_tokens"] == 12288 and body["response_format"] == {
                "type": "json_object"
            }
            assert body["stream"] is False and "tools" not in body
            frame = event(body["model"], encode(answer).decode(), "stop", stream=False, usage=METER)
            return (encode(frame | {"id": "synthetic-" + fingerprint}),)

    with book_database(cfg, book) as db, catalog_database(cfg) as catalog:
        svc = LeaseService(db, rt)
        account = Accounting(Ledger(catalog, rt), policies)
        story = assemble(cfg, svc, Authority(lambda *_: "c" * 64), account, roles, replay=Tape())
        story.probe("L04", send=True)
        story.probe("W01", send=True)
        desk = Desk(
            story.gateway,
            story.gateway,
            lambda _: permit[0],
            story.receivers["L04"],
            story.receivers["W01"],
            plan_profile=story.profiles["L04"],
            review_profile=story.profiles["W01"],
        )
        head = story.gateway.committer.current()
        request = Request(book, "plan", 19, "首案", head, {})

        def start(c):
            graph.create(c, book, request.run_id, head.snapshot_id)
            graph.add(
                c,
                book,
                request.run_id,
                (graph.Task(19, "check", head.snapshot_id, "交接", "初拟"),),
            )

        db.write(start)

        def claim():
            return svc.claim(
                19, "父项", LogicalKey(f"{book}.task", request.run_id, "root", "turn", "main", 19)
            )

        def block(slot, text, n):
            return Block(slot, text, RecordRef(book, "任务", n, 1))

        topic = Topic(
            request,
            "交接",
            "开书",
            "规划",
            "沈禾限知",
            1,
            0,
            0,
            block("任务", "归还账册", 1),
            (block("本书依据", "二人同船。", 2),),
            block("可变处", "归还或拒收。", 3),
            block("外查限制", "只读交接前后。", 4),
            ("沈禾", "渡口旧闻", "王室旧账"),
        )
        yield desk, topic, claim, plans, sent, permit
        assert not plans and story.gateway.committer.current() == head
        assert account.ledger.balance(book).held == 0


def test_case_G08_active_private_question_and_approved_handoff(study):
    desk, t, claim, replies, sent, permit = study
    assert desk.open(replace(t, stage="卷内滚动"), None, 20) is None
    assert desk.open(t, claim(), 20) == 20
    duplicate = replace(t, triggered_by="P04", parent=replace(t.parent, request_id="主动请求"))
    assert desk.open(duplicate, None, 21) == 20
    replies.append(("L04", SAMPLE))
    planned = desk.decide(duplicate)
    assert desk.decide(t) == planned == SAMPLE | {"眼前写法": "长篇整体。" + SAMPLE["眼前写法"]}
    assert all(b.text in sent[0].user for b in t.blocks)
    assert "长篇整体" in sent[0].user
    assert "细分方向" in sent[0].user and "跨题材" in sent[0].user
    assert "题材〔" in sent[0].user and "直接继续" in sent[0].user
    assert desk.release(t) is None
    replies.append(("W01", {"条目": [ALLOW]}))
    assert desk.review(t, claim(), 22) == "可发送"
    data = desk.release(duplicate)
    assert data == desk.release(t)
    assert [p.template.key.card for p in sent] == ["L04", "W01"]
    assert [b.text.encode() for b in sent[1].manifest if b.slot == "完整拟发件"] == [data]
    fields = json.loads(data)
    assert len(fields.pop("匿名请求号")) == 32
    assert fields == {k: v for k, v in planned.items() if k != "决定"} | {
        "用途凭证": permit[0].token,
        "预算": permit[0].budget,
    }
    assert not any(
        word in data.decode()
        for word in (*t.restricted, t.parent.book_id, "1500000", "归还账册", "首案")
    )
    for changed in (dict(viewpoint="全知"), dict(stage="开卷"), dict(purpose="主笔")):
        assert desk.release(replace(t, **changed)) is None
    permit[0] = None
    assert desk.release(t) is None


def test_case_G08_writer_prefers_own_voice_and_may_decline(study):
    desk, t, claim, replies, sent, _ = study
    target = replace(t, stage="执笔", purpose="主笔", triggered_by="W03")
    replies.append(("L04", GO))
    assert desk.open(target, claim(), 20) == 20
    assert desk.decide(target) == GO and desk.release(target) is None
    assert len(sent) == 1 and "本书连续正文" in sent[0].user and "主笔不必读" in sent[0].user
    assert "核心设定如何" not in sent[0].user


def test_case_G08_reopen_preexisting_question_preserves_its_frozen_bytes(study, monkeypatch):
    from novel.learning import question

    desk, t, claim, replies, sent, _ = study
    with monkeypatch.context() as older:
        older.setattr(question, "_focus", lambda _: "")
        assert desk.open(t, claim(), 20) == 20
    replies.append(("L04", GO))
    assert desk.decide(t) == GO and len(sent) == 1
    assert "题材〔" not in sent[0].user and "长篇整体" in sent[0].user


def test_case_G08_active_leaks_and_pending_lookup(study):
    desk, t, claim, replies, sent, _ = study
    for i, (result, expected) in enumerate(
        (
            (SAMPLE | {"回避条件": "不提王 室，旧账。"}, GO),
            (SAMPLE | {"眼前写法": "《渡口旧闻》"}, GO),
            (LOCAL, LOCAL),
        ),
        20,
    ):
        local = replace(t, decision=f"开放项{i}")
        replies.append(("L04", result))
        assert desk.open(local, claim(), i) == i
        assert desk.decide(local) == expected
        assert desk.pending_lookup(local) == (LOCAL if expected == LOCAL else None)
        assert desk.release(local) is None
    assert [p.template.key.card for p in sent] == ["L04"] * 3

    # A clean literal scan cannot authorize material with an implicit disclosure.
    denied = replace(t, decision="仍可推断")
    replies.append(("L04", SAMPLE))
    assert desk.open(denied, claim(), 23) == 23
    assert desk.decide(denied)["决定"] == "请求范例"
    decision = dict(
        决定="需改写",
        范围="件1",
        原句=[dict(材料别号="件1消息", 段号=1, 引句=SAMPLE["关系与处境"])],
        依据=[dict(材料别号="私有依据", 段号=1, 引句="王室旧账")],
        最小处置="隐去可识别的交接方式。",
        复查条件="不能从两方关系推出账册来源。",
    )
    replies.append(("W01", {"条目": [decision]}))
    assert desk.review(denied, claim(), 24) == "需改写"
    assert desk.release(denied) is None
    assert (
        desk.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM learning_questions WHERE released IS NOT NULL"
            ).fetchone()[0]
        )
        == 0
    )
