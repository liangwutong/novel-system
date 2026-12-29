"""T05. Current gateway from a leased book to its one transactional successor."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request
from novel.core.rights import Receiver
from novel.core.runtime import Phase, Scope
from novel.gateway.approval.document import Verdicts
from novel.gateway.dispatch import DispatchError, Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import W04_BLOCKS, writer_probe
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO
from novel.storage.commit import Committer
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from tests.test_flash_wire import METER
from tests.test_gemini_wire import TEMPLATE
from tests.test_lease import Clock
from tests.test_provider_response import DONE, event, sse
from tests.transport import Replay, ReplayMismatch
from tests.transport.test_dispatch import CURRENT, GRANT, KEY, ORIGIN, accept, consume, valid
from tests.transport.test_provider_integration import Extract, digest, encode

pytestmark = pytest.mark.offline
QUOTE = "沈禾须亲手将原账册交给许川。"


def request(card):
    slots, model, purpose = {
        "I01": ((("委托版", "初稿"), ("责任段", QUOTE), ("邻段", "无。")), Extract, "summary"),
        "W04": (W04_BLOCKS, None, "probe"),
        "W01": (writer_probe(), Verdicts, "review"),
    }[card]
    return Job(
        Request("甲", "离线", 1, card, CURRENT, {}),
        ReplySchema(RoundKey(card), model),
        tuple(
            Block(s, t, RecordRef("甲", "材料", i, 1), "private" if s == "私有依据" else "visible")
            for i, (s, t) in enumerate(slots, 1)
        ),
        Receiver(card, "deepseek", "cn", 3600, True, True),
        purpose,
        "当场",
        0,
        2,
        stream=card == "W04",
    )


def frames(card, *, cut=False):
    if card == "W04":
        part = sse(event(PRO, "春雨"))
        return [part] if cut else [part, sse(event(PRO, "", "stop", usage=METER)), DONE]
    answer = (
        dict(段号=1, 引句=QUOTE) if card == "I01" else dict(条目=[dict(范围="件1", 决定="可发送")])
    )
    return [encode(event(FLASH, encode(answer).decode(), "stop", stream=False, usage=METER))]


def tape(runtime, packet, card, cut):
    # Freeze the approved inputs before any adversarial change. Replies are fixed by card.
    envelope = json.loads(packet.frozen.data)
    body = json.loads(envelope["body"])
    assert body["model"] == (PRO if card == "W04" else FLASH)
    assert body["messages"] == [
        dict(role="system", content=packet.compiled.system),
        dict(role="user", content=packet.compiled.user),
    ]
    assert body["thinking"]["type"] == ("disabled" if card == "W04" else "enabled")
    assert body.get("reasoning_effort") == {"W01": "high", "I01": "low"}.get(card)
    assert body.get("stream", False) == (card == "W04")
    assert envelope["context"]["url"] == "https://api.deepseek.com/chat/completions"
    deps = dict(
        rules="T05",
        prompts=envelope["context"]["template"],
        protocol=envelope["context"]["contract"],
        materials=packet.compiled.fingerprint,
        models=body["model"],
    )
    step = dict(
        name=card,
        request=envelope,
        sha256=packet.frozen.fingerprint,
        after=[],
        bindings={},
        frames=[f.decode() for f in frames(card, cut=cut)],
        output_marks=[],
        fault=None,
        evidence=False,
    )
    raw = encode(
        dict(
            schema=1,
            case="T05",
            reviewed=True,
            dependencies=deps,
            initial="s1",
            assertions=["delivery", "recheck"],
            events=[step],
        )
    )
    return Replay(runtime, raw, digest(raw), dependencies=deps)


@pytest.fixture
def book(tmp_path):
    cfg = load_config(TEMPLATE.with_name("deepseek.example.toml"), environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    with cfg.activate(), Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        Committer(db, runtime).accept(
            Request("甲", "离线", 1, "提交", ORIGIN, {}), reserved_book="甲", write=accept
        )
        service = LeaseService(db, runtime)
        lease = service.claim(1, "初核", KEY)
        grants = {"W04": GRANT, "W01": GRANT, "I01": GRANT}
        auth = Authority(lambda req, block, who, purpose: grants[who.role])

        class Closed:
            def __init__(self):
                self.runtime = runtime

            def __call__(self, *args, **kwargs):
                pytest.fail("unexpected dispatch during preparation")

        def prepare(card="I01", cut=False):
            job = request(card)
            packet = replay_gateway(cfg, service, auth, replay=Closed()).prepare(job)
            replay = tape(runtime, packet, card, cut)
            gw = replay_gateway(cfg, service, auth, replay=replay)
            return gw, job, lease, packet, replay

        yield prepare, service, clock, grants


def send(gw, job, lease, packet):
    return gw.dispatch(job, lease, expected=packet.frozen.fingerprint, check=valid, write=consume)


@pytest.mark.parametrize("card", ["I01", "W04"])
def test_case_T05_active_handoff(book, card, active_evidence, caplog):
    prepare, service, _, _ = book
    gw, job, lease, packet, replay = prepare(card)
    delivery = send(gw, job, lease, packet)
    assert send(gw, job, lease, packet) == delivery
    replay.finish()
    (receipt,) = replay.receipts()
    assert delivery.fingerprint == receipt.fingerprint == packet.frozen.fingerprint
    assert delivery.receipt.successors == (2,) and [s.task_id for s in service.recover().ready] == [
        2
    ]
    saved = journal.load(service.db, service.latest(1))
    assert saved.status == "accepted" and saved.key == RoundKey(card)
    assert saved.fingerprint == delivery.material == packet.compiled.fingerprint
    assert saved.result.usage.total_tokens == 76 and saved.result.usage.cached_tokens == 64
    assert QUOTE not in caplog.text and QUOTE not in repr(packet)
    active_evidence(packet.compiled, packet.wire)


def test_case_T05_active_approval_and_reader(book, active_evidence):
    prepare, service, _, grants = book
    gw, job, lease, packet, replay = prepare("W04")
    _, review, _, review_packet, _ = prepare("W01")
    active_evidence(review_packet.compiled, review_packet.wire)
    with pytest.raises(DispatchError, match="approval_scope"):
        gw.prepare(replace(review, reviewer=review.receiver))
    target = replace(job, purpose="writer", reviewer=review.receiver)
    with pytest.raises(DispatchError, match="missing_approval"):
        send(gw, target, lease, gw.prepare(target))
    with pytest.raises(DispatchError, match="writer_scope"):
        gw.prepare(replace(target, tools=("查本书",)))
    grants["W01"] = None
    with pytest.raises(PermissionError):
        gw.prepare(target)
    assert not replay.receipts() and service.latest(1) is None


@pytest.mark.parametrize("missing", [True, False])
def test_case_T05_active_no_fallback(book, missing):
    prepare, service, _, _ = book
    gw, job, lease, _, replay = prepare()
    changed = request("W04") if missing else replace(job, cutoff=1)
    with pytest.raises(ReplayMismatch):
        send(gw, changed, lease, gw.prepare(changed))
    assert not replay.receipts() and service.recover().tasks[1].action == "waiting"


def test_case_T05_active_interrupted(book):
    prepare, service, _, _ = book
    gw, job, lease, packet, replay = prepare("W04", cut=True)
    with pytest.raises(DispatchError, match="interrupted"):
        send(gw, job, lease, packet)
    saved = journal.load(service.db, service.latest(1))
    assert saved.status == "interrupted" and service.recover().tasks[1].action == "waiting"
    replay.finish()


def test_case_T05_active_snapshot_before_send(book):
    prepare, service, clock, _ = book
    gw, job, lease, packet, replay = prepare()

    def advance(c):
        c.execute("INSERT INTO book_snapshots VALUES ('甲','s2',1,0,1,1,1,1,1)")
        c.execute("UPDATE book_head SET snapshot_id='s2' WHERE book_id='甲'")

    def switch(e):
        if e.phase == Phase.BEFORE_SEND:
            service.db.write(advance)

    clock.pause = switch
    with pytest.raises(DispatchError, match="stale"):
        send(gw, job, lease, packet)
    assert not replay.receipts() and service.latest(1).state == "rejected"
    assert service.recover().tasks[1].action == "waiting"


def test_case_T05_active_same_label_different_scope(book):
    prepare, service, _, grants = book
    gw, job, lease, packet, replay = prepare()
    a, b, c = job.blocks
    for variant in (
        replace(job, request=replace(job.request, task_id=2)),
        replace(job, request=replace(job.request, run_id="另一次")),
        replace(job, receiver=replace(job.receiver, region="other")),
        replace(job, blocks=(a, replace(b, text=QUOTE + "。"), c)),
        replace(job, cutoff=1),
        replace(job, moment=3),
    ):
        with pytest.raises(DispatchError, match="request_changed"):
            send(gw, variant, lease, packet)
    enriched = replace(job, blocks=(a, b, replace(b, text="另一个段落"), c))
    ordered = gw.prepare(enriched)
    with pytest.raises(DispatchError, match="request_changed"):
        send(gw, replace(enriched, blocks=(a, enriched.blocks[2], b, c)), lease, ordered)
    other = replace(job.request, book_id="乙", expected=replace(CURRENT, book_id="乙"))
    with pytest.raises(DispatchError, match="scope"):
        gw.prepare(replace(job, request=other))
    grants["I01"] = "d" * 64
    with pytest.raises(DispatchError, match="request_changed"):
        send(gw, job, lease, packet)
    assert service.latest(1) is None and not replay.receipts()


@pytest.mark.parametrize("phase", [Phase.BEFORE_SEND, Phase.BEFORE_COMMIT])
def test_case_T05_active_revocation(book, phase):
    prepare, service, clock, grants = book
    gw, job, lease, packet, replay = prepare()

    def revoke(e):
        if e.phase == phase:
            grants["I01"] = None

    clock.pause = revoke
    with pytest.raises(PermissionError):
        send(gw, job, lease, packet)
    assert len(replay.receipts()) == int(phase == Phase.BEFORE_COMMIT)
    assert service.recover().tasks[1].action == "waiting"


def test_case_T05_active_restart(book):
    prepare, service, clock, _ = book
    gw, job, lease, packet, replay = prepare()

    def crash(e):
        if e.phase == Phase.AFTER_RECEIVE:
            raise InterruptedError

    clock.pause = crash
    with pytest.raises(InterruptedError):
        send(gw, job, lease, packet)
    clock.pause = lambda e: None
    clock.seconds = 100
    takeover = service.claim(1, "接管", KEY)
    assert send(gw, job, takeover, packet).receipt.successors == (2,)
    assert len(replay.receipts()) == 1
    replay.finish()
