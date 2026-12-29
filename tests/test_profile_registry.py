"""T10: intentionally local; the only response is the reviewed W04 replay."""

import json
from dataclasses import replace

import pytest

from tests.transport import Replay
from tests.transport.test_dispatch import PINS, consume, valid, vector
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import URLS, digest, encode

pytestmark = pytest.mark.offline


@pytest.fixture
def station(run):
    from novel.gateway.profiles.registry import Profile, Registry

    _, _, service, _ = run
    _, prompt, schema, *_ = vector("W04")
    p = Profile(
        service.runtime.scope,
        service.book,
        schema.key,
        prompt.template.route,
        prompt.receiver,
        URLS["kimi"],
        "synthetic-account",
        "probe",
        prompt.template.digest,
        digest(schema.output_format.encode()),
        "kimi-k3.1-pro",
    )
    return Registry(service), p, replace(p, purpose="writer")


def test_case_T10_scope_and_role_freeze(station):
    r, p, business = station
    with pytest.raises(PermissionError):
        r.freeze(business, 1)
    with pytest.raises(PermissionError):
        r.freeze(p, 2)
    with pytest.raises(PermissionError):
        r.freeze(replace(p, scope=replace(p.scope, subject="other")), 1)
    with pytest.raises(PermissionError):
        r.freeze(replace(p, book_id="乙"), 1)
    with pytest.raises(PermissionError):
        r.freeze(replace(p, credential_ref="unavailable"), 1)
    with pytest.raises(PermissionError):
        r.freeze(replace(p, version="unexpected"), 1)
    r.freeze(p, 1)
    r.freeze(p, 1)
    assert r.require(p, 0) is None
    r.freeze(business, 1, authorization="a" * 64)
    with pytest.raises(PermissionError):
        r.require(business, 1)
    for change in (
        dict(route=replace(p.route, model="changed"), version="changed"),
        dict(account="secondary"),
        dict(stream=True),
        dict(template="b" * 64),
        dict(contract="b" * 64),
        dict(receiver=replace(p.receiver, region="elsewhere")),
    ):
        changed = replace(p, **change)
        with pytest.raises(PermissionError):
            r.freeze(changed, 1)
        with pytest.raises(PermissionError):
            r.require(changed, 1)
    assert p.account not in repr(p)


@pytest.fixture
def proof(station, run):
    return _deliver(station, run)


def _deliver(station, run, *, wrong=False, accounting=None):
    from novel.core.material import RecordRef
    from novel.gateway.dispatch import Gateway
    from novel.storage.commit import Change

    r, p, business = station
    prepare, _, service, _ = run
    client, job, lease, _, _ = prepare("W04")
    _, _, _, bundle, deps, _ = vector("W04")
    assert digest(bundle) == PINS["W04"]
    data = json.loads(bundle)
    event = data["events"][0]
    event["request"]["context"]["profile"] = p.fingerprint
    event["sha256"] = digest(encode(event["request"]))
    check, write = valid, consume
    if wrong:
        event["frames"][0] = event["frames"][0].replace("春雨", "秋风")

        def check(_):
            return True

        def write(c, current, accepted, ref):
            assert accepted.value == "秋风"
            return Change(current, (RecordRef("甲", "收件", 1, 1),), successors=(2,))

    expected = encode(data)
    replay = Replay(service.runtime, expected, digest(expected), dependencies=deps)
    gateway = Gateway(
        client.config, service, client.authority, replay, 100, registry=r, accounting=accounting
    )
    job = replace(job, profile=p)
    r.freeze(p, 1)
    packet = gateway.prepare(job)
    assert p.account.encode() not in packet.frozen.data

    def send():
        return gateway.dispatch(job, lease, expected=event["sha256"], check=check, write=write)

    delivery = send()
    if not wrong:
        assert send() == delivery
        assert len(replay.receipts()) == 1
    replay.finish()
    return packet, delivery


def test_case_T10_verified_probe_is_not_a_business_authorization(station, proof, run):
    r, p, business = station
    packet, delivery = proof
    for fake in (
        replace(delivery, receipt=replace(delivery.receipt, receipt_id="1")),
        replace(delivery, fingerprint="f" * 64),
        replace(delivery, material="f" * 64),
    ):
        with pytest.raises(PermissionError):
            r.issue(p, packet, fake)
    with pytest.raises(PermissionError):
        r.issue(business, packet, delivery)
    with pytest.raises(PermissionError):
        r.issue(p, replace(packet, permissions=()), delivery)
    with pytest.raises(PermissionError):
        r.validate(p, replace(packet, wire=replace(packet.wire, stream=True)))
    cap = r.issue(p, packet, delivery)
    with pytest.raises(PermissionError):
        r.require(business, 1)
    r.freeze(business, 1, authorization="a" * 64)
    _, clock, service, _ = run
    other = type(r)(service)
    assert service.db.read(lambda c: other.require(business, 1, connection=c)) == cap
    clock.seconds += 86399
    assert other.issue(p, packet, delivery) == cap
    clock.seconds += 1
    with pytest.raises(PermissionError):
        r.require(business, 1)
    with pytest.raises(PermissionError):
        r.issue(p, packet, delivery)


@pytest.mark.parametrize(
    "reason", ["book", "volume", "resume", "daily", "drift", "parameters", "revoked"]
)
def test_case_T10_old_delivery_cannot_reactivate(station, proof, reason):
    r, p, business = station
    r.freeze(business, 1, authorization="a" * 64)
    r.issue(p, *proof)
    r.invalidate(business, reason)
    with pytest.raises(PermissionError):
        r.require(business, 1)
    with pytest.raises(PermissionError):
        r.issue(p, *proof)


def test_case_T10_consecutive_failures(station, proof):
    r, p, business = station
    r.freeze(business, 1, authorization="a" * 64)
    cap = r.issue(p, *proof)
    r.miss(business, "prior")
    r.hit(business)
    r.miss(business, "first")
    r.miss(business, "first")
    assert r.require(business, 1) == cap
    r.miss(business, "second")
    with pytest.raises(PermissionError):
        r.require(business, 1)


def test_case_T10_w04_two_approved_variants_one_route(station, proof):
    from novel.prompts import load_registry

    r, probe, local = station
    template = load_registry().resolve(local.key, external=True)
    external = replace(local, template=template.digest)
    with pytest.raises(PermissionError):
        r.freeze(external, 1, authorization="b" * 64)
    r.freeze(local, 1, authorization="a" * 64)
    for candidate in (
        replace(external, stream=True),
        replace(external, contract="c" * 64),
        replace(external, account="other"),
        replace(external, template="d" * 64),
    ):
        with pytest.raises(PermissionError):
            r.freeze(candidate, 1, authorization="b" * 64)
    r.freeze(external, 1, authorization="b" * 64)
    cap = r.issue(probe, *proof)
    assert local.fingerprint != external.fingerprint
    assert r.require(local, 1) == r.require(external, 1) == cap
    with pytest.raises(PermissionError):
        r.freeze(external, 1, authorization="c" * 64)


def test_case_T10_passing_business_callback_cannot_validate_wrong_probe(station, run):
    r, p, _ = station
    packet, delivery = _deliver(station, run, wrong=True)
    with pytest.raises(PermissionError, match="probe_response"):
        r.issue(p, packet, delivery)


@pytest.mark.parametrize("mode", ["trial", "continue"])
def test_case_T10_w04_subrounds_keep_separate_approved_templates(station, proof, mode):
    from novel.prompts import RoundKey, load_registry

    r, p, writer = station
    key = RoundKey("W04", mode)
    templates = load_registry()
    local = replace(writer, key=key, template=templates.resolve(key).digest)
    ext = replace(local, template=templates.resolve(key, external=True).digest)
    r.freeze(local, 1, authorization="d" * 64)
    r.freeze(ext, 1, authorization="e" * 64)
    assert r.issue(p, *proof) == r.require(ext, 1)


def test_case_T10_service_capability_does_not_cross_endpoint_or_mode(station, proof):
    r, p, writer = station
    r.issue(p, *proof)
    _, compiled, schema, *_ = vector("I01")
    check = compiled.template
    qwen = replace(
        p,
        key=check.key,
        route=check.route,
        receiver=compiled.receiver,
        contract=digest(schema.output_format.encode()),
        endpoint=URLS["qwen"],
        purpose="summary",
        template=check.digest,
        version=check.route.model,
    )
    for candidate in (qwen, replace(writer, stream=True)):
        r.freeze(candidate, 1, authorization="f" * 64)
        with pytest.raises(PermissionError, match="probe_required"):
            r.require(candidate, 1)
