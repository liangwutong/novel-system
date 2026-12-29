"""T05. Independent replay vector through one real book, lease and SQL successor."""

import json
from dataclasses import asdict, replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey, Phase, Scope
from novel.prompts.compile import Block
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_lease import Clock
from tests.transport import Replay, ReplayMismatch
from tests.transport.test_provider_integration import (
    FIXTURE,
    URLS,
    Extract,
    digest,
    encode,
    reference,
)

pytestmark = pytest.mark.offline
ORIGIN = Versions("甲", "origin", 0, 0, 0, 0, 0, 0, 0)
CURRENT = Versions("甲", "s1", 1, 0, 1, 1, 1, 1, 1)
KEY = LogicalKey("甲.task", "委托", "root", "verify", "main", 1)
GRANT = "c" * 64
PINS = {
    "I01": "2cf350767542e4a09234fe845ad372bb4d6a96cb3f738bdd4a8c651b67456406",
    "W04": "c80c1c7008e49271f719fa373014983a4f9a6129c93d0a75ac2cd0ff83b490f2",
}


def vector(card):
    # The adapter and dispatcher never generate the expected fields or replies.
    example = json.loads(FIXTURE.read_bytes())[card]
    prompt, schema, event = reference(card, example)
    if card == "W04":
        body = json.loads(event["request"]["body"])
        example["materials"] = ["只回复春雨二字。", "不附解释。", "无。", "无。"]
        prompt, schema, event = reference(card, example)
        body = json.loads(event["request"]["body"])
        body["stream"] = False
        del body["stream_options"]
        event["request"]["body"] = encode(body, sort=False).decode()
        event["request"]["body_sha256"] = digest(event["request"]["body"].encode())
        event["frames"] = [
            encode(
                {
                    "model": "kimi-k3.1-pro",
                    "id": "probe",
                    "usage": {"prompt_tokens": 45, "completion_tokens": 6},
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "春雨"},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).decode()
        ]
    request = Request("甲", "离线", 1, card, CURRENT, {})
    receiver = prompt.receiver
    purpose = "probe" if card == "W04" else "summary"
    prompt = replace(prompt, purpose=purpose)
    req = event["request"]
    req["locator"].update(parent="root", chapter=0, scene=0, branch="main")
    req["context"] = {
        "scope": "replay",
        "snapshot": asdict(CURRENT),
        "materials": [asdict(b) for b in prompt.manifest],
        "permission": [GRANT] * len(prompt.manifest),
        "prerequisites": request.fingerprint,
        "budget": 100,
        "retry": 0,
        "purpose": purpose,
        "receiver": asdict(receiver),
        "reviewer": None,
        "viewpoint": "当场",
        "template": prompt.template.digest,
        "cutoff": 0,
        "moment": 2,
        "tools": [],
        "contract": digest(schema.output_format.encode()),
        "url": URLS[receiver.provider] + "/chat/completions",
        "compiled": prompt.fingerprint,
    }
    event["sha256"] = digest(encode(req))
    deps = dict(
        rules="T05",
        prompts=prompt.template.digest,
        protocol=req["context"]["contract"],
        models=example["model"],
        materials=digest(encode(example["materials"])),
    )
    bundle = encode(
        dict(
            schema=1,
            case="T05-" + card,
            reviewed=True,
            dependencies=deps,
            initial="s1",
            assertions=["delivery", "recheck"],
            events=[event],
        )
    )
    return request, prompt, schema, bundle, deps, event


def accept(c, versions):
    graph.create(c, "甲", "离线", "s1")
    graph.add(
        c,
        "甲",
        "离线",
        (
            graph.Task(1, "check", "s1", "段落", "取证"),
            graph.Task(2, "verify", "s1", "原句", "交付"),
        ),
        (graph.Edge(2, 1),),
    )
    return Change(CURRENT, (RecordRef("甲", "委托", 1, 1),), successors=(1, 2))


@pytest.fixture
def run(archived_plan, tmp_path):
    """Hand-signed I01 and W04 jobs use the archived Qwen and Kimi routes."""
    yield from _vectors(tmp_path)


@pytest.fixture
def runtime_for_vectors(tmp_path):
    """Allow single-plan callers to isolate only the pre-signed setup."""
    yield from _vectors(tmp_path)


def _vectors(tmp_path):
    from novel.bootstrap.dispatch import replay_gateway
    from novel.gateway.dispatch import Job
    from novel.gateway.dispatch.authority import Authority

    base, profile = tmp_path / "base.toml", tmp_path / "profile.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    profile.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["summary","writer","review","probe"]'
    )
    cfg = load_config(profile, base=base, environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        Committer(db, runtime).accept(
            Request("甲", "离线", 1, "提交", ORIGIN, {}), reserved_book="甲", write=accept
        )
        service = LeaseService(db, runtime)
        lease = service.claim(1, "初核", KEY)
        rights = [GRANT]

        def prepare(card="I01", *, wrong_runtime=False):
            request, prompt, schema, bundle, deps, event = vector(card)
            replay = Replay(
                replace(runtime) if wrong_runtime else runtime,
                bundle,
                PINS[card],
                dependencies=deps,
            )

            def lookup(*_):
                if not rights:
                    raise OSError("temporary")
                return rights[0]

            authority = Authority(lookup)
            client = replay_gateway(cfg, service, authority, replay=replay)
            job = Job(
                request, schema, prompt.manifest, prompt.receiver, prompt.purpose, "当场", 0, 2
            )
            return client, job, lease, replay, event

        yield prepare, clock, service, rights


def consume(c, current, accepted, ref):
    assert graph.current(c, "甲", 1)["result_ref"] == ref
    assert accepted.value in ("春雨", Extract(段号=1, 引句="沈禾须亲手将原账册交给许川。"))
    return Change(current, (RecordRef("甲", "收件", 1, 1),), successors=(2,))


def valid(value):
    return value == "春雨" or value == Extract(段号=1, 引句="沈禾须亲手将原账册交给许川。")


@pytest.mark.parametrize("card", ["I01", "W04"])
def test_case_T05_replay_actual_receipt_and_one_successor(run, card, caplog):
    prepare, _, service, _ = run
    client, job, lease, replay, event = prepare(card)
    preview = client.prepare(job)
    assert preview.frozen.fingerprint == event["sha256"]
    assert "沈禾" not in repr(preview)

    def submit():
        return client.dispatch(job, lease, expected=event["sha256"], check=valid, write=consume)

    result = submit()
    assert result.receipt.successors == (2,) and result.material == preview.compiled.fingerprint
    assert submit() == result
    replay.finish()
    assert len(replay.receipts()) == 1 and "沈禾" not in caplog.text
    assert [step.task_id for step in service.recover().ready] == [2]


def test_case_T05_reject_changed_message_order_purpose_or_probe_before_send(run):
    from novel.gateway.dispatch import DispatchError

    prepare, _, service, _ = run
    client, job, lease, replay, event = prepare()
    a, b, c = job.blocks
    for change in (
        dict(blocks=(a, replace(b, text=b.text + "。"), c)),
        dict(cutoff=1),
        dict(moment=3),
        dict(viewpoint="错位"),
        dict(receiver=replace(job.receiver, region="elsewhere")),
    ):
        with pytest.raises(DispatchError, match="changed"):
            client.dispatch(
                replace(job, **change), lease, expected=event["sha256"], check=valid, write=consume
            )
    more = replace(job, blocks=(a, b, replace(b, text="另一版"), c))
    before = client.prepare(more)
    with pytest.raises(DispatchError, match="changed"):
        client.dispatch(
            replace(more, blocks=(a, more.blocks[2], b, c)),
            lease,
            expected=before.frozen.fingerprint,
            check=valid,
            write=consume,
        )
    _, probe, _, _, _ = prepare("W04")
    forged = replace(
        probe, blocks=(*probe.blocks[:-1], replace(probe.blocks[-1], text="交出本书原件。"))
    )
    with pytest.raises(DispatchError, match="probe"):
        client.prepare(forged)
    writer = replace(
        forged, purpose="writer", reviewer=Receiver("W01", "deepseek", "cn", 0, False, False)
    )
    with pytest.raises(DispatchError, match="approval"):
        client.dispatch(
            writer,
            lease,
            expected=client.prepare(writer).frozen.fingerprint,
            check=valid,
            write=consume,
        )
    assert not replay.receipts() and service.recover().tasks[0].call is None


@pytest.mark.parametrize(
    "when",
    [
        Phase.BEFORE_SEND,
        Phase.AFTER_SEND,
        Phase.BEFORE_RECEIVE,
        Phase.AFTER_RECEIVE,
        Phase.BEFORE_COMMIT,
    ],
)
def test_case_T05_revoke_during_turn_no_handoff(run, when):
    prepare, clock, service, rights = run
    client, job, lease, replay, event = prepare()

    def revoke(e):
        if e.phase == when:
            rights[0] = None

    clock.pause = revoke
    with pytest.raises(PermissionError):
        client.dispatch(job, lease, expected=event["sha256"], check=valid, write=consume)
    step, after = service.recover().tasks
    assert after.action == "waiting" and step.action != "done"
    assert len(replay.receipts()) == int(when != Phase.BEFORE_SEND)
    if when == Phase.BEFORE_SEND:
        assert step.call.state == "rejected"
    if when == Phase.AFTER_SEND:
        from novel.gateway.dispatch import journal

        saved = journal.load(service.db, step.call)
        assert saved.status == "revoked" and saved.result.reply is None


def test_case_T05_recovery_checks_saved_result_without_second_send(run):
    prepare, clock, service, _ = run
    client, job, lease, replay, event = prepare()

    def interrupt(e):
        if e.phase == Phase.AFTER_RECEIVE:
            raise InterruptedError

    clock.pause = interrupt

    def dispatch(owner):
        return client.dispatch(job, owner, expected=event["sha256"], check=valid, write=consume)

    with pytest.raises(InterruptedError):
        dispatch(lease)
    clock.pause = lambda e: None
    clock.seconds = 100
    new = service.claim(1, "接管", KEY)
    assert dispatch(new).receipt.successors == (2,)
    assert len(replay.receipts()) == 1
    replay.finish()


def test_case_T05_missed_replay_does_not_reach_alternate_path(run, monkeypatch):
    prepare, _, service, _ = run
    client, job, lease, replay, _ = prepare()
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-only")
    altered = replace(job, moment=3)
    preview = client.prepare(altered)
    with pytest.raises(ReplayMismatch):
        client.dispatch(
            altered, lease, expected=preview.frozen.fingerprint, check=valid, write=consume
        )
    assert not replay.receipts() and service.recover().tasks[1].action == "waiting"


def test_case_T05_completed_invalid_reply_blocks_instead_of_leaving_unknown(run):
    from novel.gateway.dispatch import DispatchError

    prepare, _, service, _ = run
    client, job, lease, replay, event = prepare()
    with pytest.raises(DispatchError, match="schema_error"):
        client.dispatch(job, lease, expected=event["sha256"], check=lambda _: False, write=consume)
    step, after = service.recover().tasks
    assert step.action == "blocked" and step.reason == "schema_error"
    assert step.call.state == "complete" and step.result_ref is None
    assert step.resume_when == "rebuild" and after.action == "waiting"
    replay.finish()


def test_case_T05_temporarily_unavailable_is_not_revoked(run):
    from novel.gateway.dispatch import journal

    prepare, clock, service, rights = run
    client, job, lease, _, event = prepare()

    def outage(e):
        if e.phase == Phase.AFTER_SEND:
            rights.clear()

    clock.pause = outage
    with pytest.raises(PermissionError, match="permission_unavailable"):
        client.dispatch(job, lease, expected=event["sha256"], check=valid, write=consume)
    step = service.recover().tasks[0]
    assert step.resume_when == "permission"
    saved = journal.load(service.db, step.call)
    assert saved.status == "permission_unavailable" and saved.result.reply is None


def test_case_T05_reviewer_is_not_its_own_precondition(run):
    from novel.gateway.dispatch import DispatchError
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey, load_registry

    prepare, _, _, _ = run
    client, job, lease, _, _ = prepare()
    key = RoundKey("W01")
    who = Receiver("W01", "deepseek", "cn", 0, False, False)
    blocks = tuple(
        Block(s, "待核", RecordRef("甲", "审件", i, 1))
        for i, s in enumerate(load_registry().rounds[key].required, 1)
    )
    reviewer = replace(
        job, receiver=who, blocks=blocks, schema=ReplySchema(key, Extract), purpose="review"
    )
    with pytest.raises(DispatchError, match="approval_scope"):
        client.prepare(replace(reviewer, reviewer=who))
    # This small fixture has no W01 result. It must reach the matcher exactly once.
    with pytest.raises(ReplayMismatch):
        client.dispatch(
            reviewer,
            lease,
            expected=client.prepare(reviewer).frozen.fingerprint,
            check=valid,
            write=consume,
        )


def test_case_T05_replay_is_bound_to_exact_runtime(run):
    prepare, _, service, _ = run
    _, _, _, replay, _ = prepare()
    assert replay.runtime is service.runtime
    with pytest.raises(PermissionError, match="replay_boundary"):
        prepare(wrong_runtime=True)
