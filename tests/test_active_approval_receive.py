"""T11/T12. Dispatch only the reviewed native bytes and consume only a complete W04 reply."""

import json
import sqlite3
from dataclasses import replace

import pytest

from novel.core.material import RecordRef
from novel.core.rights import RightsError, Selection, Window
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO
from novel.workflow import graph
from novel.writing import receive
from ops.story_gateway import Role, assemble, standard_roles
from tests import test_active_examples as examples
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW, DENY, SECRET
from tests.test_provider_response import DONE, event, sse

pytestmark = pytest.mark.offline
TEXT = "船一晃，账册滑回她脚边。\n“还没给钱呢。”"
TRIAL = RoundKey("W04", "trial")


@pytest.fixture
def book(tmp_path, monkeypatch, active_evidence):
    """Keep the standard synthetic probes. Pin each business reply before dispatch."""
    pending = []

    def roles(receivers):
        keys = {*examples.KEYS, RoundKey("W01"), RoundKey("W01", "combined")}
        yield from (role for role in standard_roles(receivers) if role.schema.key in keys)
        who = replace(receivers["deepseek"], role="W04")
        yield Role(ReplySchema(TRIAL), "writer", who, stream=True)

    def connect(*args, replay):
        class Tape:
            runtime = replay.runtime

            def __call__(self, raw, *, fingerprint, verified):
                if json.loads(raw)["context"]["purpose"] == "probe":
                    return replay(raw, fingerprint=fingerprint, verified=verified)
                packet, frames, effect = pending.pop(0)
                assert verified and fingerprint == packet.frozen.fingerprint
                assert raw == packet.frozen.data
                active_evidence(packet.compiled, packet.wire)
                if effect:
                    effect()
                return frames

        return assemble(*args, replay=Tape())

    monkeypatch.setattr(examples, "assemble", connect)
    monkeypatch.setattr(examples, "standard_roles", roles)
    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True) as (
        story,
        create,
        ledger,
        _,
    ):
        story.probe("W01", send=True)
        story.probe("W04", send=True)

        def expect(job, frames, effect=None):
            assert not pending
            packet = story.gateway.prepare(job)
            pending.append((packet, frames, effect))
            return packet

        head = story.gateway.committer.current()
        yield story, create, ledger, expect
        assert not pending
        # No review, delivered draft, authorized read or failure publishes a chapter.
        assert story.gateway.committer.current() == head
        assert not story.gateway.service.db.read(
            lambda c: c.execute(
                """SELECT EXISTS (SELECT 1 FROM chapters)
                     OR EXISTS (SELECT 1 FROM chapter_locks)
                     OR EXISTS (SELECT 1 FROM sources WHERE domain != 'commission')
                     OR EXISTS (SELECT 1 FROM memory_records)"""
            ).fetchone()[0]
        )


def claim(gateway, job):
    req = job.request
    key = LogicalKey(
        f"{req.book_id}.task", req.run_id, "root", "turn", req.branch or "main", req.task_id
    )
    return gateway.service.claim(req.task_id, "执行", key)


def decide(book, review, choices=(ALLOW,), effect=None):
    story, _, _, expect = book
    gw = story.gateway
    text = json.dumps({"条目": choices}, ensure_ascii=False)
    frame = event(FLASH, text, "stop", stream=False, usage=METER)
    frame["id"] = f"review-{review.job.request.task_id}"
    packet = expect(review.job, (json.dumps(frame).encode(),), effect)
    assert packet.frozen.fingerprint == review.expected
    body = json.loads(packet.wire.body)
    assert body["model"] == FLASH and body["reasoning_effort"] == "high"
    assert body["response_format"] == {"type": "json_object"} and not packet.wire.stream
    for _, target in review.job.review_items:
        for msg in json.loads(target.wire.body)["messages"]:
            assert msg["content"] in packet.compiled.user
    return review.submit(gw, claim(gw, review.job))


@pytest.mark.parametrize("key", examples.KEYS)
def test_case_T11_active_approval_rebind_each_target(book, key):
    story, create, _, _ = book
    gw = story.gateway
    base, ext = create(key)
    first = story.bind(replace(base, external=ext))
    packet = gw.prepare(first)
    assert packet.wire.route.model == PRO and "L08" in packet.compiled.template.parts
    decide(book, examples.review(story, first))
    gw.approval.require(first, packet)
    grant = ext.selections[0].grant
    swapped = replace(ext, selections=(Selection(grant, Window(3, 0, 3, 4)),))
    for change in (swapped, None):
        other = story.bind(replace(base, external=change))
        updated = gw.prepare(other)
        assert packet.frozen != updated.frozen
        with pytest.raises(PermissionError, match="missing_approval"):
            gw.approval.require(other, updated)
    plain = story.bind(base)
    decide(book, examples.review(story, plain, 17))
    gw.approval.require(plain, gw.prepare(plain))
    with pytest.raises(PermissionError, match="missing_approval"):
        gw.approval.require(first, packet)


@pytest.mark.parametrize("ordered", [True, False])
def test_case_T11_active_approval_joint_disclosure(book, ordered):
    story, create, _, _ = book
    gw = story.gateway
    base, _ = create(RoundKey("W04"))

    def item(n, detail):
        req = replace(base.request, task_id=n, request_id=f"拟发{n}")
        blocks = tuple(replace(b, text=detail) if b.slot == "叙述" else b for b in base.blocks)
        return story.bind(replace(base, request=req, blocks=blocks))

    a, b = item(17, "师兄是那年唯一得授刀谱的人。"), item(19, "称许川为师兄。")
    req = replace(base.request, task_id=18, request_id="合审")
    ref = RecordRef(req.book_id, "限制", 1, 1)
    review = gw.approval.prepare(
        gw,
        req,
        (a, b),
        limits=Block("限制", "不得合看推知身份。", ref),
        basis=Block("私有依据", SECRET, ref, "private"),
        profile=story.profiles["W01", "combined"],
    )
    assert SECRET not in gw.prepare(a).compiled.user
    assert gw.prepare(b).compiled.user.splitlines()[3] == "称许川为师兄。"
    if ordered:
        result = decide(book, review, (ALLOW, DENY))
        assert [r.category.partition("_")[0] for r in result.receipt.outputs] == [
            "可发送",
            "需改写",
        ]
        gw.approval.require(a, gw.prepare(a))
    else:
        with pytest.raises(PermissionError, match="schema_error") as error:
            decide(book, review, (DENY, ALLOW))
        assert error.value.diagnostic == "review_scope"
        with pytest.raises(PermissionError, match="missing_approval"):
            gw.approval.require(a, gw.prepare(a))
    with pytest.raises(PermissionError, match="missing_approval"):
        gw.approval.require(b, gw.prepare(b))


def test_case_T11_active_approval_revoked_in_review(book):
    story, create, ledger, _ = book
    base, ext = create(RoundKey("W04"))
    job = story.bind(replace(base, external=ext))
    gw = story.gateway
    packet = gw.prepare(job)
    with pytest.raises(PermissionError, match="revoked"):
        decide(
            book, examples.review(story, job), effect=lambda: ledger.revoke(ext.selections[0].grant)
        )
    with pytest.raises(PermissionError, match="missing_approval"):
        gw.approval.require(job, packet)
    assert gw.service.latest(job.request.task_id) is None


def scene(book, *, trial=False):
    story, create, _, _ = book
    base, ext = create(RoundKey("W04"))
    gw = story.gateway
    req = replace(base.request, branch="渡口", task_id=20, request_id="执笔")
    task = graph.Task(
        20, "trial" if trial else "write", req.expected.snapshot_id, "渡口", "交账", chapter=1
    )
    gw.service.db.write(lambda c: graph.add(c, req.book_id, req.run_id, (task,)))
    scope = receive.Scene(1, 1, 1, 150, 400, "登船", "开价", "账册退回", "动作自定", trial)
    blocks = tuple(b for b in base.blocks if b.slot != "任务")
    ref = RecordRef(req.book_id, "现场", 8, 1)
    blocks += (Block("规则", "先款后货。", ref), Block("本书原段", "船靠岸了。", ref))

    def draft(external):
        key = scope.key
        template = load_registry().resolve(key, external=external is not None)
        return receive.prepare(
            gw,
            req,
            scope,
            blocks=blocks,
            receiver=base.receiver,
            reviewer=base.reviewer,
            viewpoint=base.viewpoint,
            cutoff=base.cutoff,
            moment=base.moment,
            external=external,
            profile=story.profiles[key, template.digest],
        )

    return draft, ext


def prose(text=TEXT, finish="stop", meter=METER):
    start = sse(event(PRO, text[:3]))
    if finish is None:
        return (start,)
    return start, sse(event(PRO, text[3:])), sse(event(PRO, "", finish, usage=meter)), DONE


@pytest.mark.parametrize("case", ["main", "withdraw", "trial"])
def test_case_T12_active_approved_draft_or_trial(book, case):
    story, _, ledger, expect = book
    gw = story.gateway
    trial = case == "trial"
    build, ext = scene(book, trial=trial)
    draft = build(None if trial else ext)
    decide(book, examples.review(story, draft.job))
    lease = claim(gw, draft.job)
    if case == "withdraw":
        ledger.revoke(ext.selections[0].grant)
        with pytest.raises(RightsError):
            draft.submit(gw, lease)
        draft = build(None)
        with pytest.raises(PermissionError, match="missing_approval"):
            draft.submit(gw, lease)
        assert gw.service.latest(20) is None
        decide(book, examples.review(story, draft.job, 17))
    packet = expect(draft.job, prose())
    attached = case == "main"
    tags = ["阅读问题", "外部范例"] if attached else []
    assert [b.slot for b in packet.compiled.manifest] == [
        "任务",
        "叙述",
        "现场",
        "规则",
        *tags,
        "本书原段",
        "接缝",
    ]
    assert packet.compiled.user.endswith("本书材料接缝")
    assert (
        ("L08" in packet.compiled.template.parts) == ("灯亮。" in packet.compiled.user) == attached
    )
    assert (
        packet.wire.stream
        and packet.wire.route.model == PRO
        and packet.wire.route.reasoning == "off"
    )
    head = gw.committer.current()
    delivery = draft.submit(gw, lease)
    assert draft.submit(gw, lease) == delivery
    assert delivery.fingerprint == packet.frozen.fingerprint == draft.fingerprint
    record = gw.service.db.read(lambda c: c.execute("SELECT * FROM writing_candidates").fetchone())
    assert record["mode"] == ("trial" if trial else "main")
    assert record["chars"] == receive.count(TEXT) < draft.scene.minimum
    assert json.loads(record["origins"])["reading"] == (
        packet.compiled.reading.fingerprint if attached else None
    )
    assert "灯亮。" not in record["origins"]
    saved = journal.load(gw.service.db, gw.service.latest(20))
    assert saved.status == "accepted" and saved.result.reply.content == TEXT
    assert saved.result.usage.total_tokens == METER["total_tokens"]
    if trial:
        assert draft.read_trial(gw, delivery) == TEXT
        assert delivery.receipt.outputs[0].category == "试稿"
        with pytest.raises(sqlite3.IntegrityError, match="isolated_trial"):
            gw.service.db.write(
                lambda c: graph.add(
                    c,
                    head.book_id,
                    "planning",
                    (graph.Task(21, "check", head.snapshot_id, "后继", "错误"),),
                    (graph.Edge(21, 20),),
                )
            )
    else:
        assert delivery.receipt.outputs[0].category == "待核稿"
        with pytest.raises(PermissionError, match="trial_scope"):
            draft.read_trial(gw, delivery)


@pytest.mark.parametrize(
    ("status", "frames"),
    [
        ("schema_error", prose("正文：\n" + TEXT)),
        ("truncated", prose(finish="length")),
        ("interrupted", prose(finish=None)),
        ("missing_usage", prose(meter=None)),
        ("revoked", prose()),
    ],
)
def test_case_T12_active_incomplete_or_revoked(book, status, frames):
    story, _, ledger, expect = book
    gw = story.gateway
    build, ext = scene(book)
    draft = build(ext)
    decide(book, examples.review(story, draft.job))

    def withdraw():
        ledger.revoke(ext.selections[0].grant)

    expect(draft.job, frames, withdraw if status == "revoked" else None)
    with pytest.raises(PermissionError, match=status):
        draft.submit(gw, claim(gw, draft.job))
    call = gw.service.latest(20)
    saved = journal.load(gw.service.db, call)
    assert saved.status == status
    if status == "revoked":
        assert saved.result.reply is None
    if status in ("interrupted", "truncated"):
        assert call.state == "fragment" and saved.result.reply.content in (TEXT[:3], TEXT)
    assert (
        gw.service.db.read(
            lambda c: c.execute("SELECT count(*) FROM writing_candidates").fetchone()[0]
        )
        == 0
    )
