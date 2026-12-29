"""U12 accepts named material only. Fixtures are original and no network is used."""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

from novel.core.material import Domain, Kind, Source, TextVersion
from novel.core.rights import (
    Action,
    Artifact,
    Catalog,
    Grant,
    Reader,
    Receiver,
    RightsError,
    Rule,
    Selection,
    Use,
    Window,
    authorize,
)
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage, ManagedCopies

pytestmark = pytest.mark.offline
NOW = datetime(2026, 12, 14, tzinfo=UTC)
ACTOR = "replay:uid:501"
TEXT = "小桥外。\r\n😀灯亮。\n甲停步。\n乙回头。\n收伞。"
FULL = Window(1, 0, 5, 3)
MID = Window(2, 1, 4, 2)
WRITER = Receiver("W04", "kimi", "cn", 300, True, False)
REVIEW = Receiver("W01", "deepseek", "cn", 3600, False, True)
CHECK = Receiver("L07", "deepseek", "cn", 3600, False, True)
USE = Use(ACTOR, "项目", "场景学习", Action.EXAMPLE, WRITER, REVIEW)
RULES = (
    Rule(Action.READ, FULL),
    Rule(Action.DISPLAY, MID, WRITER),
    Rule(Action.SEND, MID, WRITER),
    Rule(Action.RETAIN, MID, WRITER),
    Rule(Action.JOINT, MID, REVIEW),
    Rule(Action.SEND, MID, REVIEW),
    Rule(Action.RETAIN, MID, REVIEW),
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def bundle(root, owner="版甲", origin="出处甲", revision=1):
    store = LocalMaterialStore(root, owner, external=True)
    src = Source(Domain.EXTERNAL, owner, 1, revision)
    raw = store.put(src, Kind.ORIGINAL, b"\xef\xbb\xbf" + TEXT.encode())
    text = store.put(src, Kind.TEXT, TEXT.encode())
    v = TextVersion.load(store, raw, text)
    index = Catalog.build(
        "作品", origin, revision, v, ((1, 1, 1), (1, 1, 2), (1, 2, 1), (2, 3, 1), (2, 3, 2))
    )
    pin = store.put(replace(src, local_id=2), Kind.ORIGINAL, index.to_bytes())
    return index, pin


def test_directory_digest_stays_local_to_frozen_edition(tmp_path, monkeypatch):
    catalog, pin = bundle(tmp_path)
    encode = Catalog.to_bytes
    calls = []

    def counted(self):
        calls.append(self.revision)
        return encode(self)

    monkeypatch.setattr(Catalog, "to_bytes", counted)
    assert catalog.fingerprint == catalog.fingerprint == pin.sha256
    assert calls == [1]
    assert sha(encode(catalog)) == pin.sha256
    fresh = replace(catalog, revision=2)
    assert fresh.fingerprint == sha(encode(fresh)) != catalog.fingerprint
    assert calls == [1, 2]


def grant(index, name="许可甲"):
    return Grant(
        name,
        1,
        index.fingerprint,
        ACTOR,
        "项目",
        "场景学习",
        NOW,
        NOW + timedelta(days=1),
        sha(b"terms"),
        RULES,
    )


def reader(tmp_path, pins):
    pack = LocalPackage(tmp_path / "pack", pins)
    ledger = LocalLedger(tmp_path / "registry")
    return Reader(pack, ledger, ACTOR, "项目", lambda: NOW), ledger


@pytest.fixture
def case(tmp_path):
    index, pin = bundle(tmp_path / "pack")
    service, ledger = reader(tmp_path, (pin,))
    g = grant(index)
    ledger.issue(g)
    return service, ledger, g, index, pin


def test_case_U12_catalog_and_recheck(case, tmp_path):
    service, _, g, index, pin = case
    assert index.fingerprint == pin.sha256
    before = {p: p.read_bytes() for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    selection = (Selection(g, MID),)
    reading = service.prepare(USE, selection)
    quote = reading.citations[0]
    assert quote.quote == "灯亮。\n甲停步。\n乙回"
    assert quote.sha256 == sha(quote.quote.encode())
    assert quote.text_sha256 == index.text.sha256
    assert "灯亮" not in repr(reading)
    assert service.recheck(reading, reading.fingerprint, USE) == reading
    assert before == {p: p.read_bytes() for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    assert all(
        b"\xe7\x81\xaf" not in p.read_bytes()
        for p in (tmp_path / "registry").rglob("*")
        if p.is_file()
    )


@pytest.mark.parametrize("removed", range(len(RULES)))
def test_case_U12_approval_requires_every_scope(case, removed):
    _, _, g, _, _ = case
    with pytest.raises(RightsError):
        authorize(replace(g, rules=RULES[:removed] + RULES[removed + 1 :]), USE, MID, NOW)


def test_case_U12_principal_route_and_clock(case):
    service, _, g, _, _ = case
    for use in (
        replace(USE, subject="someone"),
        replace(USE, project="另一本"),
        replace(USE, purpose="审校"),
        replace(USE, receiver=replace(WRITER, role="P01")),
        replace(USE, receiver=replace(WRITER, cache=False)),
        replace(USE, reviewer=replace(REVIEW, region="other")),
        replace(USE, reviewer=replace(REVIEW, provider="other")),
        replace(USE, reviewer=replace(REVIEW, logs=False)),
    ):
        with pytest.raises(RightsError):
            service.prepare(use, (Selection(g, MID),))
    for at in (NOW - timedelta(microseconds=1), g.until, NOW.replace(tzinfo=None)):
        with pytest.raises(RightsError):
            authorize(g, USE, MID, at)
    with pytest.raises(RightsError):
        replace(USE, reviewer=None)
    with pytest.raises(RightsError):
        replace(USE, reviewer=CHECK)


def test_case_U12_equal_text_is_not_a_grant(tmp_path):
    index, pin = bundle(tmp_path / "pack")
    other, other_pin = bundle(tmp_path / "pack", "版乙", "出处乙")
    assert index.text.sha256 == other.text.sha256 and pin.sha256 != other_pin.sha256
    service, registry = reader(tmp_path, (pin, other_pin))
    g = grant(index)
    registry.issue(g)
    for new in (
        replace(g, catalog=other.fingerprint),
        replace(g, revision=2),
        replace(g, name="未核"),
    ):
        with pytest.raises(RightsError):
            service.prepare(USE, (Selection(g, MID), Selection(new, MID)))
    wrong, _ = reader(tmp_path, (other_pin,))
    with pytest.raises(RightsError):
        wrong.prepare(USE, (Selection(g, MID),))


def test_case_U12_purpose_revocation_is_independent(case, tmp_path):
    service, ledger, g, index, pin = case
    comparison = Use(ACTOR, "项目", "比对", Action.COMPARE, CHECK)
    joint = replace(
        grant(index, "比对许可"),
        purpose="比对",
        rules=(
            Rule(Action.READ, FULL),
            *(
                Rule(action, FULL, CHECK)
                for action in (Action.COMPARE, Action.JOINT, Action.SEND, Action.RETAIN)
            ),
        ),
    )
    ledger.issue(joint)
    first = service.prepare(USE, (Selection(g, MID),))
    ledger.revoke(g)
    fresh, ledger2 = reader(tmp_path, (pin,))
    for s in (fresh, service):
        with pytest.raises(RightsError):
            s.recheck(first, first.fingerprint, USE)
        assert s.prepare(comparison, (Selection(joint, FULL),)).citations[0].quote == TEXT
        with pytest.raises(RightsError):
            s.prepare(USE, (Selection(joint, MID),))
    with pytest.raises(RightsError):
        ledger2.issue(g)
    next_grant = replace(g, revision=2)
    ledger2.issue(next_grant)
    fresh.prepare(USE, (Selection(next_grant, MID),))
    with pytest.raises(RightsError):
        fresh.recheck(first, first.fingerprint, USE)


def test_case_U12_bounds_reorder_and_content(case):
    service, ledger, g, _, _ = case
    one, two = Selection(g, Window(2, 1, 2, 3)), Selection(g, Window(4, 0, 4, 2))
    reading = service.prepare(USE, (one, two))
    for changed in (
        replace(reading, selections=(two, one)),
        replace(reading, citations=tuple(reversed(reading.citations))),
        replace(reading, citations=(reading.citations[0],) * 2),
    ):
        with pytest.raises(RightsError):
            service.recheck(changed, reading.fingerprint, USE)
    with pytest.raises(RightsError):
        service.recheck(reading, reading.fingerprint, replace(USE, purpose="他用"))
    for bounds in [Window(2, 0, 4, 1), Window(2, 1, 4, 3), Window(1, 0, 6, 1), Window(2, 99, 3, 1)]:
        with pytest.raises(RightsError):
            service.prepare(USE, (Selection(g, bounds),))


def test_case_U12_revoked_during_read(case, tmp_path):
    service, ledger, g, _, pin = case

    class RevokingPackage:
        def read(self, catalog, bounds):
            quote = LocalPackage(tmp_path / "pack", (pin,)).read(catalog, bounds)
            ledger.revoke(g)
            return quote

    interrupted = Reader(RevokingPackage(), ledger, ACTOR, "项目", lambda: NOW)
    with pytest.raises(RightsError):
        interrupted.prepare(USE, (Selection(g, MID),))


def test_case_U12_interval_coverage_and_missing_material(case):
    _, _, g, index, _ = case
    partial = replace(
        g,
        rules=(
            Rule(Action.READ, Window(1, 0, 2, 4)),
            Rule(Action.READ, Window(3, 0, 5, 2)),
            *RULES[1:],
        ),
    )
    with pytest.raises(RightsError):
        authorize(partial, USE, MID, NOW)
    with pytest.raises(RightsError):
        authorize(g, USE, MID, g.until - timedelta(seconds=3599))
    for bounds in (Window(2, 1, 6, 1), Window(2, 0, 3, 100)):
        with pytest.raises(RightsError):
            index.check_window(bounds)
    lines = index.lines
    with pytest.raises(RightsError):
        replace(index, lines=lines[:2] + lines[3:])
    with pytest.raises(RightsError):
        replace(index, lines=(lines[1], lines[0], *lines[2:]))


def test_case_U12_gap_and_neighbor_mismatch(case, tmp_path):
    _, _, _, index, _ = case
    store = LocalMaterialStore(tmp_path / "pack", "版甲", external=True)
    version = TextVersion.load(store, index.original, index.text)
    lines = index.lines
    gap = replace(index, lines=(*lines[:2], replace(lines[2], gap_before=True), *lines[3:]))
    with pytest.raises(RightsError, match="source_gap"):
        gap.extract(version, MID)
    assert gap.extract(version, Window(3, 0, 3, 3)).quote == "甲停步"
    for pos in (0, 1, 4):
        damaged = list(lines)
        damaged[pos] = replace(lines[pos], sha256=sha(b"wrong"))
        with pytest.raises(RightsError, match="wrong_paragraph"):
            replace(index, lines=tuple(damaged)).extract(version, MID)


def test_case_U12_no_local_or_endpoint_widening(case):
    service, ledger, g, index, pin = case
    local = replace(USE, mode=Action.READ, receiver=None, reviewer=None)
    assert service.prepare(local, (Selection(g, FULL),)).citations[0].quote == TEXT
    for mode in (
        Action.RETAIN,
        Action.DISPLAY,
        Action.PARSE,
        Action.EMBED,
        Action.SEARCH,
        Action.COMPARE,
    ):
        with pytest.raises(RightsError):
            service.prepare(replace(local, mode=mode), (Selection(g, FULL),))
    with pytest.raises(RightsError):
        replace(USE, mode=Action.COMPARE, reviewer=None)


def test_case_U12_expiry_after_open(case):
    service, ledger, g, index, pin = case
    clock = iter((NOW, g.until))
    with pytest.raises(RightsError, match="not_current"):
        replace(service, now=clock.__next__).prepare(USE, (Selection(g, MID),))


def test_case_U12_warm_offsets_are_bound_to_this_instance_and_window(case, monkeypatch):
    service, _, g, _, pin = case
    package = service.package
    assert package.directory(g.catalog) is package.directory(g.catalog)
    calls = []
    extract = Catalog.extract

    def counted(directory, version, bounds):
        calls.append(bounds)
        return extract(directory, version, bounds)

    monkeypatch.setattr(Catalog, "extract", counted)
    local = replace(USE, mode=Action.READ, receiver=None, reviewer=None)
    # Intentionally include CRLF, a non-BMP character and two distinct partial windows.
    bounds = (FULL, MID, Window(2, 0, 4, 1))
    reading = service.prepare(local, tuple(Selection(g, b) for b in bounds))
    assert reading.citations[0].quote == TEXT
    assert service.recheck(reading, reading.fingerprint, local) == reading
    assert calls == list(bounds)
    other = LocalPackage(package.root, (pin,))
    assert other.read(g.catalog, MID) == reading.citations[1]
    assert calls == [*bounds, MID]


@pytest.mark.parametrize("object_name", ("directory", "original", "text"))
def test_case_U12_release_tampering(case, tmp_path, object_name):
    service, _, g, index, pin = case
    selection = Selection(g, MID)
    ready = service.prepare(USE, (selection,))
    assert service.recheck(ready, ready.fingerprint, USE) == ready
    stored = {"directory": pin, "original": index.original, "text": index.text}[object_name]
    path = tmp_path / "pack" / stored.address
    good = path.read_bytes()
    path.chmod(0o600)
    path.write_bytes(good[:-1] + b" ")  # Same size, outside the selected text.
    assert path.stat().st_size == stored.size
    code = "invalid_directory" if stored == pin else "invalid_original"
    with pytest.raises(RightsError, match=code):
        service.recheck(ready, ready.fingerprint, USE)
    path.write_bytes(good)
    assert service.recheck(ready, ready.fingerprint, USE) == ready


def test_case_U12_cleanup_before_and_after_interrupt(tmp_path, case):
    service, ledger, g, index, pin = case
    folder = tmp_path / "copies"
    folder.mkdir()
    copies = ManagedCopies(folder)
    item = Artifact("cache", sha(b"entry"), sha(b"old"))
    backup = Artifact("backup", sha(b"backup"), sha(b"private"))
    g = replace(g, name="可本机留存", rules=(*RULES, Rule(Action.RETAIN, MID)))
    ledger.issue(g)
    use = Use(ACTOR, "项目", g.purpose, Action.RETAIN)
    for entry, data in ((item, b"old"), (backup, b"private")):
        ledger.track(g, entry)
        ledger.publish(
            Selection(g, MID),
            entry,
            use=use,
            now=lambda: NOW,
            commit=partial((folder / f"{entry.kind}-{entry.key}").write_bytes, data),
        )
    (folder / f"backup-{backup.key}").write_bytes(b"changed")
    with pytest.raises(RightsError):
        ledger.clean(g, copies)
    reading = service.prepare(USE, (Selection(g, MID),))
    assert ledger.revoke(g).readings == (reading.fingerprint,)
    with pytest.raises(RightsError, match="copy_changed"):
        ledger.clean(g, copies)
    restored = LocalLedger(tmp_path / "registry")
    assert restored.receipt(g).pending == (backup,)
    assert restored.receipt(g).confirmed == (item,)
    with pytest.raises(RightsError):
        restored.issue(replace(g, revision=2))
    changed = folder / f"backup-{backup.key}"
    assert changed.read_bytes() == b"changed"
    changed.write_bytes(b"private")
    copies.remove(backup)  # Simulate a crash between unlink and acknowledgement.
    assert restored.clean(g, copies).confirmed == (item, backup)
    assert restored.clean(g, copies).pending == ()
    assert (tmp_path / "pack" / index.original.address).is_file()
    assert not list(folder.iterdir())


def test_case_U12_no_false_cleanup_for_external_owner(tmp_path, case):
    _, ledger, g, _, _ = case
    other = Artifact("original", sha(b"foreign"), sha(b"bytes"))
    ledger.track(g, other)
    ledger.revoke(g)
    with pytest.raises(RightsError):
        ledger.clean(g, ManagedCopies(tmp_path))

    class Incomplete:
        def remove(self, item):
            pass

        def absent(self, item):
            return False

    with pytest.raises(RightsError):
        ledger.clean(g, Incomplete())
    assert ledger.receipt(g).pending == (other,)


def test_case_U12_ledger_unavailable_never_uses_cached_read(case, tmp_path):
    service, _, g, _, _ = case
    ready = service.prepare(USE, (Selection(g, MID),))
    path = tmp_path / "registry" / "permissions.json"
    good = path.read_bytes()
    path.write_bytes(b"{}")
    with pytest.raises(RightsError):
        service.recheck(ready, ready.fingerprint, USE)
    path.unlink()
    with pytest.raises(RightsError):
        service.recheck(ready, ready.fingerprint, USE)
    copy = tmp_path / "other"
    copy.write_bytes(good)
    path.symlink_to(copy)
    with pytest.raises(RightsError):
        service.recheck(ready, ready.fingerprint, USE)


def test_case_U12_reject_omitted_citation(case):
    service, _, g, _, _ = case
    current = service.prepare(USE, (Selection(g, MID),))
    with pytest.raises(RightsError):
        service.recheck(replace(current, citations=()), current.fingerprint, USE)


def test_case_U12_compiler_cannot_request_bare_send():
    for mode in (Action.SEND, Action.JOINT):
        with pytest.raises(RightsError):
            Use(ACTOR, "项目", "场景学习", mode)
    with pytest.raises(RightsError):
        Rule(Action.EXAMPLE, MID, WRITER)


def test_case_U12_equal_bytes_different_origin_on_same_edition(case, tmp_path):
    service, ledger, g, index, pin = case
    source = replace(index, source_id="其他来源")
    assert source.fingerprint != index.fingerprint and source.text == index.text
    store = LocalMaterialStore(tmp_path / "pack", "版甲", external=True)
    alternate = store.put(replace(pin.source, local_id=9), Kind.ORIGINAL, source.to_bytes())
    alt, _ = reader(tmp_path, (alternate, pin))
    with pytest.raises(RightsError):
        alt.prepare(USE, (Selection(replace(g, catalog=alternate.sha256), MID),))


def test_case_U12_missing_registered_right_prevents_package_access(case):
    service, ledger, g, index, pin = case

    class MustNotRead:
        def read(self, *args):
            pytest.fail("package read before all permission checks")

    invalid = replace(g, name="另份未登记")
    with pytest.raises(RightsError):
        replace(service, package=MustNotRead()).prepare(
            USE, (Selection(g, MID), Selection(invalid, MID))
        )


def test_case_U12_no_copy_removal_through_a_link(tmp_path, case):
    _, ledger, g, _, _ = case
    copies = tmp_path / "copies"
    copies.mkdir()
    item = Artifact("derived", sha(b"candidate"), sha(b"ok"))
    ledger.track(g, item)
    ledger.revoke(g)
    external = tmp_path / "other"
    external.write_bytes(b"ok")
    (copies / f"derived-{item.key}").symlink_to(external)
    with pytest.raises(RightsError):
        ledger.clean(g, ManagedCopies(copies))
    assert external.read_bytes() == b"ok"
    assert ledger.receipt(g).pending == (item,)


def test_case_U12_role_specific_example_permissions(case):
    _, _, g, _, _ = case
    for role in ("P01", "P03", "P05", "P07", "W04"):
        receiver = replace(WRITER, role=role)
        rules = tuple(
            replace(rule, receiver=receiver) if rule.receiver == WRITER else rule for rule in RULES
        )
        authorize(replace(g, rules=rules), replace(USE, receiver=receiver), MID, NOW)
    for role in ("A01", "V04", "L05", "L06", "W03", "W01", "L07", "unknown"):
        with pytest.raises(RightsError):
            replace(USE, receiver=replace(WRITER, role=role))


def test_case_U12_learning_read_is_not_a_writing_example(case):
    service, ledger, g, _, _ = case
    for role in ("L05", "L06"):
        endpoint = replace(WRITER, role=role)
        use = Use(ACTOR, "项目", role, Action.DISPLAY, endpoint)
        rules = (Rule(Action.READ, FULL),) + tuple(
            Rule(action, MID, endpoint) for action in (Action.DISPLAY, Action.SEND, Action.RETAIN)
        )
        read = replace(g, name=role, purpose=role, rules=rules)
        ledger.issue(read)
        assert (
            service.prepare(use, (Selection(read, MID),)).citations[0].quote
            == "灯亮。\n甲停步。\n乙回"
        )
        for rule in rules:
            with pytest.raises(RightsError):
                authorize(replace(read, rules=tuple(r for r in rules if r != rule)), use, MID, NOW)
    for endpoint in (WRITER, REVIEW, CHECK, replace(WRITER, role="V04")):
        with pytest.raises(RightsError):
            Use(ACTOR, "项目", "试图绕过合审", Action.DISPLAY, endpoint)


def test_case_U12_local_publication_after_cleanup_is_rejected(case, tmp_path):
    _, ledger, g, _, _ = case
    retention = replace(
        g, name="留存许可", rules=(Rule(Action.READ, FULL), Rule(Action.RETAIN, MID))
    )
    ledger.issue(retention)
    copies = ManagedCopies(tmp_path)
    use = Use(ACTOR, "项目", g.purpose, Action.RETAIN)
    item = Artifact("cache", sha(b"late"), sha(b"local"))
    file = tmp_path / f"{item.kind}-{item.key}"

    def publish(permit, clock=NOW, entry=item):
        ledger.publish(
            Selection(permit, MID),
            entry,
            use=use,
            now=lambda: clock,
            commit=lambda: (tmp_path / f"{entry.kind}-{entry.key}").write_bytes(b"local"),
        )

    with pytest.raises(RightsError, match="untracked_copy"):
        publish(retention)  # No cleanup registration yet.
    different = replace(item, key=sha(b"forbidden-copy"))
    ledger.track(g, different)
    with pytest.raises(RightsError, match="not_permitted"):
        publish(g, entry=different)  # Remote retention never authorizes a local copy.
    ledger.track(retention, item)
    with pytest.raises(RightsError, match="not_current"):
        publish(retention, retention.until)
    assert not file.exists()
    ledger.revoke(retention)
    assert ledger.clean(retention, copies).confirmed == (item,)
    with pytest.raises(RightsError, match="permission_inactive"):
        publish(retention)
    assert not file.exists()


def test_case_U12_remote_absence_before_final_receipt_is_pending(case):
    _, ledger, g, _, _ = case
    item = Artifact("remote", sha(b"request"), sha(b"material"))
    ledger.track(g, item)
    ledger.revoke(g)

    class Remote:
        settled = None

        def remove(self, item):
            return self.settled

        def absent(self, item):
            return True

    owner = Remote()
    with pytest.raises(RightsError, match="cleanup_pending"):
        ledger.clean(g, owner)
    assert ledger.receipt(g).pending == (item,)
    owner.settled = True
    assert ledger.clean(g, owner).confirmed == (item,)


def test_case_U12_uncapped_recipient_requires_separate_consent_per_span_and_role(tmp_path):
    writer = Receiver("W04", "deepseek", "cn", None, True, True)
    reviewer = replace(writer, role="W01")
    use = replace(USE, receiver=writer, reviewer=reviewer)
    rules = tuple(Rule(action, FULL, recipient) for action, recipient in use.needed())
    g = replace(grant(bundle(tmp_path)[0]), rules=rules)
    first = Rule(Action.PROVIDER_RETENTION, FULL, writer)
    second = Rule(Action.PROVIDER_RETENTION, MID, reviewer)
    for extra in [(), (first,), (second,)]:
        with pytest.raises(RightsError, match="external_retention"):
            authorize(replace(g, rules=rules + extra), use, MID, NOW)
    scoped = replace(g, rules=rules + (first, second))
    authorize(scoped, use, MID, NOW)
    with pytest.raises(RightsError, match="external_retention"):
        authorize(scoped, use, FULL, NOW)
    with pytest.raises(RightsError, match="not_permitted"):
        authorize(
            replace(scoped, rules=tuple(r for r in scoped.rules if r.action is not Action.SEND)),
            use,
            MID,
            NOW,
        )
    with pytest.raises(RightsError, match="not_current"):
        authorize(scoped, use, MID, scoped.until)
