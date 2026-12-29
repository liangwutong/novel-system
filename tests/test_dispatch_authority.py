"""T05. Recheck the exact recipients and U12 sources at both gateway boundaries."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Selection
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, External, compile_prompt
from tests.test_rights import MID, REVIEW, USE, bundle, grant, reader
from tests.test_rights import WRITER as U12_WRITER

pytestmark = pytest.mark.offline
WRITER = replace(U12_WRITER, provider="deepseek")
REQUEST = Request("项目", "批次", 1, "发件", Versions("项目", "快照", 1, 0, 1, 1, 1, 1, 1), {})


@pytest.fixture
def api():
    from novel.gateway.dispatch import authority

    return authority


def prompt(receiver=WRITER, external=None):
    key = RoundKey(receiver.role)
    blocks = tuple(
        Block(slot, f"本书第{i}条", RecordRef(REQUEST.book_id, "任务", i, 1))
        for i, slot in enumerate(load_registry().rounds[key].required, 1)
    )
    return compile_prompt(
        REQUEST,
        key,
        blocks,
        receiver=receiver,
        purpose=USE.purpose,
        cutoff=0,
        moment=1,
        external=external,
    )


def test_case_T05_onsite_intersection_and_revision(api):
    compiled = prompt()
    versions = {
        (b, recipient): f"{i:064x}"
        for i, b in enumerate(compiled.manifest, 1)
        for recipient in (WRITER, REVIEW)
    }

    def lookup(request, block, receiver, purpose):
        assert request == REQUEST and purpose == USE.purpose
        return versions.get((block, receiver))

    check = api.Authority(lookup).check
    direct = check(REQUEST, compiled)
    assert direct == tuple(versions[b, WRITER] for b in compiled.manifest)
    before = check(REQUEST, compiled, reviewer=REVIEW)
    assert before != direct and len(before) == len(direct)
    last = compiled.manifest[-1], REVIEW
    versions[last] = "b" * 64
    after = check(REQUEST, compiled, reviewer=REVIEW)
    assert before[:-1] == after[:-1] and before[-1] != after[-1]
    del versions[last]
    with pytest.raises(api.Denied):
        check(REQUEST, compiled, reviewer=REVIEW)
    assert check(REQUEST, compiled) == direct
    with pytest.raises(api.Denied):
        check(REQUEST, replace(compiled, receiver=replace(WRITER, cache=False)))


def test_case_T05_no_implicit_grant_or_sensitive_error(api):
    compiled = prompt()
    for invalid in (None, False, "", "A" * 64, "a" * 65, "凭证原件"):
        with pytest.raises(api.Denied, match="^permission_denied$"):
            api.Authority(lambda *_, result=invalid: result).check(REQUEST, compiled)

    def restricted(*args):
        raise PermissionError("凭证原件")

    with pytest.raises(api.Denied, match="^permission_denied$"):
        api.Authority(restricted).check(REQUEST, compiled)

    def offline(*args):
        raise OSError("凭证原件")

    with pytest.raises(api.Denied, match="^permission_unavailable$"):
        api.Authority(offline).check(REQUEST, compiled)


def test_case_T05_mixed_identity_or_reviewer_recursion(api):
    check = api.Authority(lambda *_: "a" * 64).check
    compiled = prompt()
    first, *rest = compiled.manifest
    other = replace(first, source=replace(first.source, book_id="他书"))
    for request, packet, reviewer in (
        (replace(REQUEST, run_id="另一批"), compiled, None),
        (REQUEST, replace(compiled, manifest=(other, *rest)), None),
        (REQUEST, replace(compiled, user=compiled.user + "多出的字"), None),
        (REQUEST, replace(compiled, receiver=REVIEW), None),
        (REQUEST, compiled, WRITER),
        (REQUEST, compiled, replace(REVIEW, provider="kimi")),
        (REQUEST, prompt(REVIEW), REVIEW),
    ):
        with pytest.raises(api.Denied):
            check(request, packet, reviewer=reviewer)
    assert check(REQUEST, prompt(REVIEW))


@pytest.mark.usefixtures("archived_plan")
def test_case_T05_real_reading_rechecked_at_both_boundaries(api, tmp_path, monkeypatch):
    index, pin = bundle(tmp_path / "pack")
    service, ledger = reader(tmp_path, (pin,))
    permit = grant(index)
    ledger.issue(permit)
    ext = External(service, USE, (Selection(permit, MID),))
    packet = prompt(U12_WRITER, external=ext)

    def lookup(request, block, receiver, purpose):
        assert block.scope != "external"
        return "a" * 64

    check = api.Authority(lookup, service).check
    pins = check(REQUEST, packet, reviewer=REVIEW)
    assert len(pins) == len(packet.manifest)
    assert pins[[b.scope for b in packet.manifest].index("external")] == permit.fingerprint
    # Same visible quotation under a fabricated edition must still fail U12 reread.
    other = replace(packet.reading.citations[0], original_sha256="f" * 64)
    forged = replace(
        packet,
        reading=replace(packet.reading, citations=(other,)),
        manifest=tuple(
            replace(b, source=other) if b.scope == "external" else b for b in packet.manifest
        ),
    )
    for current, item, review in (
        (service, forged, REVIEW),
        (None, packet, REVIEW),
        (service, packet, None),
        (service, packet, replace(REVIEW, region="other")),
        (service, replace(packet, reading=None), REVIEW),
        (service, replace(packet, receiver=replace(U12_WRITER, logs=True)), REVIEW),
        (service, replace(packet, purpose="另用"), REVIEW),
        (replace(service, subject="其他主体"), packet, REVIEW),
        (replace(service, now=lambda: permit.until), packet, REVIEW),
    ):
        with pytest.raises(api.Denied):
            api.Authority(lookup, current).check(REQUEST, item, reviewer=review)
    with monkeypatch.context() as patch:
        patch.setattr(type(service.package), "read", lambda *_: pytest.fail("read original"))
        confirm = api.Authority(lookup, service).confirm
        confirm(REQUEST, packet, pins, reviewer=REVIEW)
        with pytest.raises(api.Denied):
            confirm(REQUEST, packet, pins, reviewer=replace(REVIEW, logs=False))
        expired = replace(service, now=lambda: permit.until)
        with pytest.raises(api.Denied):
            api.Authority(lookup, expired).confirm(REQUEST, packet, pins, reviewer=REVIEW)
        ledger.revoke(permit)
        with pytest.raises(api.Denied):
            confirm(REQUEST, packet, pins, reviewer=REVIEW)
    with pytest.raises(api.Denied):
        check(REQUEST, packet, reviewer=REVIEW)


def test_case_T05_confirm_only_dynamic_permissions(api, monkeypatch):
    key = RoundKey("B03", "P05")
    compiled = compile_prompt(
        REQUEST,
        key,
        tuple(
            Block(slot, slot, RecordRef("项目", "任务", i, 1))
            for i, slot in enumerate(("任务", "可见依据", "回执和余额"), 1)
        ),
        receiver=replace(WRITER, role="B03"),
        purpose="取证",
        cutoff=0,
        moment=0,
        tools=("查本书",),
    )
    version = "a" * 64
    calls = []

    def lookup(request, block, receiver, purpose):
        calls.append(block.slot)
        return version

    authority = api.Authority(lookup)
    expected = authority.check(REQUEST, compiled)
    assert "操作" in calls
    calls.clear()
    monkeypatch.setattr(api, "allows", lambda *_: pytest.fail("read static registry"))
    authority.confirm(REQUEST, compiled, expected)
    assert calls == ["任务", "可见依据", "回执和余额"]
    for changed in (None, (), expected[:-1], (*expected, expected[0])):
        with pytest.raises(api.Denied):
            authority.confirm(REQUEST, compiled, changed)
    for changed in ("b" * 64, None):
        version = changed
        with pytest.raises(api.Denied):
            authority.confirm(REQUEST, compiled, expected)
