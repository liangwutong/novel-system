"""T08. Two real local T05 receipts and an atomic migration. No remote service."""

import json
from dataclasses import asdict, replace

import pytest

from novel.core.material import RecordRef, Request
from novel.gateway.dispatch import Gateway
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, compile_prompt
from novel.storage.commit import Change, Committer, pending
from novel.workflow import graph
from tests.test_profile_registry import _deliver
from tests.test_profile_registry import station as station
from tests.transport import Replay
from tests.transport.test_dispatch import GRANT, KEY, PINS, vector
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import URLS, digest, encode

pytestmark = pytest.mark.offline
OLD = "1" * 64
NEW = "2" * 64


def _backup(station, run, planning, task=2):
    """Change reviewed fixture inputs and the independently specified provider fields."""
    from novel.gateway.profiles.probes import P07_BLOCKS, ChapterProbe
    from novel.prompts.routes import alternate

    r, p, writer = station
    prepare, _, service, _ = run
    client, job, *_ = prepare("W04")
    key = RoundKey("P07" if planning else "W04")
    route = alternate(key)
    schema = ReplySchema(key, ChapterProbe if planning else None, route=route)
    req = replace(job.request, task_id=task, request_id="备用")
    receiver = replace(p.receiver, role=key.card, provider=route.provider)
    blocks = (
        tuple(
            Block(label, text, RecordRef("甲", "材料", i, 1))
            for i, (label, text) in enumerate(P07_BLOCKS, 1)
        )
        if planning
        else job.blocks
    )
    compiled = compile_prompt(
        req,
        key,
        blocks,
        receiver=receiver,
        route=route,
        purpose="probe",
        cutoff=0,
        moment=2,
        output_format=schema.output_format,
    )
    probe = replace(
        p,
        route=route,
        version=route.model,
        key=key,
        receiver=receiver,
        endpoint=URLS[route.provider],
        account="synthetic-backup",
        template=compiled.template.digest,
        contract=digest(schema.output_format.encode()),
    )
    job = replace(job, request=req, receiver=receiver, profile=probe, schema=schema, blocks=blocks)
    *_, raw, _, _ = vector("W04")
    assert digest(raw) == PINS["W04"]
    bundle = json.loads(raw)
    event = bundle["events"][0]
    request = event["request"]
    request["locator"].update(card=key.card)
    request["context"].update(
        materials=[asdict(b) for b in compiled.manifest],
        permission=[GRANT] * len(compiled.manifest),
        prerequisites=req.fingerprint,
        receiver=asdict(receiver),
        template=probe.template,
        contract=probe.contract,
        url=probe.endpoint + "/chat/completions",
        compiled=compiled.fingerprint,
        profile=probe.fingerprint,
    )
    model = "kimi-k3.1-pro" if planning else "qwen4-max"
    wire = {
        "model": model,
        "messages": [
            {"role": "system", "content": compiled.system},
            {"role": "user", "content": compiled.user},
        ],
        **({"reasoning_effort": "high"} if planning else {"enable_thinking": False}),
        "max_completion_tokens": 16000,
        "stream": False,
    }
    if planning:
        wire["response_format"] = {
            "type": "json_schema",
            "json_schema": json.loads(schema.output_format),
        }
    raw = encode(wire, sort=False)
    request.update(body=raw.decode(), body_sha256=digest(raw))
    event["sha256"] = digest(encode(request))
    answer = '{"章号":1,"行动":"沈禾亲手将原账册交给许川。"}' if planning else "春雨"
    frame = json.loads(event["frames"][0])
    frame.update(model=model, id="backup")
    frame["choices"][0]["message"]["content"] = answer
    event["frames"] = [encode(frame).decode()]
    bundle["dependencies"].update(
        models=model,
        prompts=probe.template,
        protocol=probe.contract,
        materials=digest(encode(request["context"]["materials"])),
    )
    raw = encode(bundle)
    replay = Replay(service.runtime, raw, digest(raw), dependencies=bundle["dependencies"])
    gateway = Gateway(client.config, service, client.authority, replay, 100, registry=r)
    lease = service.claim(task, "探测", replace(KEY, item=task))
    r.freeze(probe, 1)
    packet = gateway.prepare(job)

    def write(c, v, accepted, ref):
        assert accepted.value == (ChapterProbe.model_validate_json(answer) if planning else answer)
        return Change(v, (RecordRef("甲", "核对", 2, 1),))

    delivery = gateway.dispatch(
        job, lease, expected=event["sha256"], check=lambda _: True, write=write
    )
    replay.finish()
    r.issue(probe, packet, delivery)
    return replace(probe, purpose="planning" if planning else "writer")


def _task(service, number):
    current = Committer(service.db, service.runtime).current()
    service.db.write(
        lambda c: graph.add(
            c, "甲", "离线", (graph.Task(number, "migration", current.snapshot_id, "切换", "核"),)
        )
    )
    lease = service.claim(number, "迁移", replace(KEY, item=number))
    return Request("甲", "离线", number, f"切换{number}", current, {}), lease


@pytest.mark.parametrize("planning", [True, False])
def test_case_T08_switch_and_rollback_at_one_boundary(station, run, planning):
    from novel.gateway.profiles.migration import Migration, Switch
    from novel.gateway.profiles.registry import ProfileError

    r, p, writer = station
    _, _, service, _ = run
    r.issue(p, *_deliver(station, run))
    r.freeze(writer, 1, authorization=OLD)
    target = _backup(station, run, planning)
    with pytest.raises(ProfileError):
        r.freeze(target, 1, authorization=NEW)
    original = writer
    if planning:
        template = load_registry().resolve(target.key)
        original = replace(
            target,
            route=template.route,
            version=template.route.model,
            template=template.digest,
            receiver=replace(target.receiver, provider="qwen"),
            endpoint=URLS["qwen"],
            account="planner",
        )
        r.freeze(original, 1, authorization=OLD)
    granted = {OLD, NEW}
    checked = []

    def exercise(change, scene, snapshot):
        checked.append(scene)
        return digest(encode([scene, change.after.fingerprint, snapshot.snapshot_id]))

    migration = Migration(r, permit=lambda _, pin: pin in granted, exercise=exercise)
    change = Switch(original, target, NEW)
    req, lease = _task(service, 3)

    def apply(reason):
        return migration.activate(req, lease, (change,), reason=reason)

    for cause in ["content", "rate_limited", "timeout", "genre"]:
        with pytest.raises(ProfileError):
            apply(cause)
    assert not checked
    granted.remove(NEW)
    with pytest.raises(ProfileError):
        apply("retired")
    granted.add(NEW)
    no = Migration(r, permit=lambda *_: True, exercise=lambda *_: None)
    with pytest.raises(ProfileError):
        no.activate(req, lease, (change,), reason="retired")
    assert r.require(writer, 1)
    result = apply("retired")
    count = len(checked)
    assert count >= 6 and result == apply("retired") and len(checked) == count
    assert result.actual.service == req.expected.service + 1 and result.actual.last_chapter == 0
    assert migration.resolve((original, target), 1) == target
    assert pending(service.db)[-1].kind == "rebuild"
    if planning:
        assert migration.resolve((writer,), 1) == writer and "downstream" in checked
    else:
        with pytest.raises(ProfileError):
            r.require(writer, 1)
        rev, claim = _task(service, 4)

        def revert():
            return migration.rollback(rev, claim, (Switch(target, writer, OLD),))

        granted.remove(OLD)
        with pytest.raises(ProfileError):
            revert()
        assert migration.resolve((target, writer), 1) == target
        granted.add(OLD)
        assert revert().actual.service == result.actual.service + 1
        assert migration.resolve((target, writer), 1) == writer


def test_case_T08_after_lock_revoke_unused_review_keep_history_and_last_fence(
    station, run, tmp_path
):
    from novel.core.material import Domain, Kind, Source
    from novel.core.runtime import Phase
    from novel.gateway.approval import Approvals
    from novel.gateway.profiles.migration import Migration, Switch
    from novel.gateway.profiles.registry import ProfileError
    from novel.storage.material import LocalMaterialStore
    from novel.storage.sqlite.sources import register
    from tests.test_gateway_approval import PINS as approvals_pins
    from tests.test_gateway_approval import A, bundle, review

    r, _, writer = station
    prepare, clock, service, _ = run
    client, job, lease, *_ = prepare("W04")
    data, deps = bundle("single")
    replay = Replay(service.runtime, data, approvals_pins["single"], dependencies=deps)
    approvals = Approvals(service)
    gateway = Gateway(client.config, service, client.authority, replay, 100, approval=approvals)
    review((gateway, approvals), A).submit(gateway, lease)
    replay.finish()

    def revoked():
        return service.db.read(
            lambda c: c.execute("SELECT revoked FROM send_reviews").fetchone()[0]
        )

    assert not revoked()
    service.db.write(
        lambda c: graph.add(c, "甲", "离线", (graph.Task(5, "check", "s1", "探测", "验证"),))
    )
    backup = _backup(station, run, False, 5)
    r.freeze(writer, 1, authorization=OLD)
    store = LocalMaterialStore(tmp_path / "locked", "甲")
    text = "沈禾刚把账册藏好。\n“沈先生。”".encode()
    pair = tuple(
        store.put(Source(Domain.FINAL, "甲", 1, 1), kind, text)
        for kind in (Kind.ORIGINAL, Kind.TEXT)
    )

    def write(c, v):
        register(c, store, *pair)
        return Change(
            replace(v, snapshot_id="locked", last_chapter=1), (RecordRef("甲", "定稿", 1, 1),)
        )

    commit = Committer(service.db, service.runtime)
    locked = commit.lock(
        replace(
            job.request, task_id=7, request_id="定稿", payload={"final": [1, 1, pair[1].sha256]}
        ),
        guard=lambda _: True,
        write=write,
    )
    req, lease = _task(service, 6)
    checked = set()

    def exercise(m, case, snapshot):
        assert snapshot == locked.actual
        if case == "last_two_paragraphs":
            assert store.read(pair[1]) == text
        checked.add(case)
        return digest(encode([m.after.fingerprint, case, snapshot.snapshot_id]))

    active = True

    def expire(event):
        nonlocal active
        if event.phase == Phase.BEFORE_COMMIT:
            active = False

    clock.pause = expire
    migration = Migration(r, permit=lambda *_: active, exercise=exercise)

    def perform():
        return migration.activate(req, lease, (Switch(writer, backup, NEW),), reason="persistent")

    with pytest.raises(ProfileError, match="role_authorization"):
        perform()
    assert not revoked() and commit.current() == locked.actual
    active = True
    clock.pause = lambda _: None
    receipt = perform()
    assert receipt.actual.last_chapter == 1 and revoked()
    assert {"last_two_paragraphs", "continuation", "delayed_name", "read_through"} <= checked
    assert migration.resolve((writer, backup), 2) == backup
    with pytest.raises(ProfileError):
        migration.resolve((writer, backup), 1)
    assert store.read(pair[1]) == text and commit.snapshot("locked") == locked.actual
    assert service.db.read(lambda c: graph.current(c, "甲", 2)["state"]) == "stale"


def test_case_T08_resume_blocks_previous_probe_until_new_evidence(station, run):
    from novel.gateway.profiles.migration import Migration
    from novel.gateway.profiles.registry import ProfileError

    r, p, writer = station
    prior = _deliver(station, run)
    r.issue(p, *prior)
    r.freeze(writer, 1, authorization=OLD)
    m = Migration(r, permit=lambda *_: True, exercise=None)
    assert m.resolve((writer,), 1) == writer
    with pytest.raises(ProfileError, match="probe_retired"):
        m.retest("resume", (p,), send=lambda _: prior)
    with pytest.raises(ProfileError, match="probe_required"):
        m.resolve((writer,), 1)
