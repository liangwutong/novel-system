"""Self-authored extracts. No network, cloud role or model is involved."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from novel.core.material import Domain, MaterialError, Span
from novel.core.rights import Action, Grant, Reader, RightsError, Rule, Selection, Use, Window
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage

pytestmark = pytest.mark.offline
NOW = datetime(2026, 12, 15, tzinfo=UTC)
EVIDENCE = sha256(b"local source contract").hexdigest()


def permit(manifest, action):
    assert action in (Action.READ, Action.RETAIN, Action.PARSE)
    return manifest.evidence


@pytest.fixture
def book(tmp_path):
    from novel.library.ingest import Chapter, Manifest, ingest

    data = {
        "first": "臺上。臺上。\r\n“第Ａ號🙂，\r\n回來！”\r\n作者附言".encode("utf-8-sig"),
        "second": "他抬眼。\r\r广告".encode("gb18030"),
        "third": "臺下。".encode(),
        "last": "门开了。\n后记\n".encode(),
    }
    marks = {1: ((4, "note"),), 2: ((3, "ad"),), 4: ((2, "postscript"),)}
    chapters = tuple(
        Chapter(
            i,
            key,
            sha256(body).hexdigest(),
            f"第{i}章",
            encoding="gb18030" if i == 2 else "utf-8",
            marks=marks.get(i, ()),
        )
        for i, (key, body) in enumerate(data.items(), 1)
    )
    manifest = Manifest(
        "旧台",
        "手稿",
        1,
        "组甲",
        "批甲",
        "自拟",
        "按登记撤回",
        EVIDENCE,
        True,
        4,
        chapters,
        genres=("玄幻", "悬疑"),
    )

    def store(key):
        return LocalMaterialStore(tmp_path / "pack", key, external=True)

    def run(doc=manifest, files=data, check=permit):
        return ingest(doc, files, store, check)

    return manifest, data, run, store


def local(tmp_path, prepared):
    grant = Grant(
        "permit",
        1,
        prepared.version,
        "人",
        "工程",
        "编目",
        NOW,
        NOW + timedelta(days=1),
        EVIDENCE,
        tuple(
            Rule(a, w)
            for w in prepared.sections
            for a in (Action.READ, Action.SEARCH, Action.PARSE, Action.RETAIN)
        ),
    )
    ledger = LocalLedger(tmp_path / "ledger")
    ledger.issue(grant)
    reader = Reader(
        LocalPackage(tmp_path / "pack", (prepared.pin,)), ledger, "人", "工程", lambda: NOW
    )
    return reader, ledger, grant


def test_case_C02_ordered_reimport_exact_roundtrip(book, tmp_path):
    manifest, data, run, _ = book
    item = run()
    files = {p: p.stat().st_ino for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    assert run(files=dict(reversed(tuple(data.items())))) == item
    assert files == {p: p.stat().st_ino for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    c = item.edition.catalog
    assert item.version == item.pin.sha256 == c.fingerprint
    assert c.original.source.domain == Domain.EXTERNAL
    assert item.edition.group == manifest.group
    assert [(p.volume, p.chapter, p.ordinal) for p in c.lines] == [
        (None, i, n) for i, count in enumerate([4, 3, 1, 2], 1) for n in range(1, count + 1)
    ]
    assert item.gaps == () and item.sections == (Window(1, 0, 10, 2),)
    reader, _, grant = local(tmp_path, item)
    use = Use("人", "工程", "编目", Action.READ)

    def at(w):
        return reader.prepare(use, (Selection(grant, w),)).citations[0]

    first = at(Window(1, 0, 1, 2))
    repeat = at(Window(1, 3, 1, 5))
    assert first.quote == repeat.quote == "臺上" and first.spans != repeat.spans
    citation = at(Window(2, 4, 3, 2))
    assert citation.quote == "🙂，\r\n回來"
    assert citation.spans == (Span(2, 4, 6), Span(3, 0, 2))
    assert at(Window(4, 0, 5, 2)).quote == "作者附言\n他抬"
    assert at(Window(5, 0, 7, 2)).quote == "他抬眼。\r\r广告"
    for loc, text in ((item.locations[0], "臺上。臺上。"), (item.locations[4], "他抬眼。")):
        assert data[loc.key][loc.start : loc.end].decode(loc.encoding) == text
    assert item.locations[0].start == 3


def test_case_C02_search_inverse_and_revocation(book, tmp_path):
    _, _, run, _ = book
    item = run()
    reader, ledger, grant = local(tmp_path, item)
    use = Use("人", "工程", "编目", Action.SEARCH)
    sel = Selection(grant, item.sections[0])
    chunks = item.search(reader, use, sel, fold={"臺": "台", "號": "号", "來": "来"})
    assert [x.text for x in chunks] == ["台上台上第A号🙂回来", "他抬眼", "台下门开了"]
    assert [chunks[0].window(i, i + 2) for i in (0, 2)] == [Window(1, 0, 1, 2), Window(1, 3, 1, 5)]
    assert chunks[0].window(5, 10) == Window(2, 2, 3, 2)
    assert chunks[-1].window(1, 3) == Window(8, 1, 9, 1)
    partial = item.search(reader, use, Selection(grant, Window(2, 3, 3, 1)))
    assert partial[0].window(0, 2) == Window(2, 3, 2, 5)
    with pytest.raises(RightsError):
        chunks[0].window(-1, 3)
    with pytest.raises(RightsError):
        item.search(reader, replace(use, mode=Action.READ), sel)
    with pytest.raises(RightsError):
        item.search(reader, replace(use, mode=Action.COMPARE), sel)
    ledger.revoke(grant)
    with pytest.raises(RightsError):
        item.search(reader, use, sel)


def test_case_C02_missing_chapter_is_not_borrowed(book, tmp_path):
    manifest, files, run, _ = book
    whole = run()
    item = run(replace(manifest, revision=2), {k: v for k, v in files.items() if k != "second"})
    assert item.version != whole.version
    assert [(g.first, g.last, g.reason, g.before) for g in item.gaps] == [(2, 2, "missing", 5)]
    assert item.sections == (Window(1, 0, 4, 4), Window(5, 0, 7, 2))
    package = LocalPackage(tmp_path / "pack", (item.pin,))
    assert package.read(item.version, Window(5, 0, 5, 2)).quote == "臺下"
    with pytest.raises(RightsError, match="source_gap"):
        package.read(item.version, Window(3, 0, 5, 2))
    with pytest.raises(RightsError):
        package.read(whole.version, Window(3, 0, 5, 2))


def test_case_C02_quarantine_inversions_suspect_and_gaps(book):
    manifest, files, run, _ = book
    a, b, c, d = (replace(x, volume=(1 if x.number < 3 else 2)) for x in manifest.chapters)
    conflict = run(replace(manifest, chapters=(a, c, b, d)))
    assert {x.chapter for x in conflict.edition.catalog.lines} == {1, 4}
    assert {g.reason for g in conflict.gaps} == {"order"}
    assert len(conflict.sections) == 2
    suspect = replace(c, marks=((1, "suspect"),))
    reduced = run(
        replace(manifest, chapters=(a, b, suspect), total=4),
        {k: v for k, v in files.items() if k != "last"},
    )
    assert {p.chapter for p in reduced.edition.catalog.lines} == {1, 2}
    assert [(g.first, g.last, g.reason, g.before) for g in reduced.gaps] == [
        (3, 3, "suspect", None),
        (4, 4, "missing", None),
    ]
    with pytest.raises(RightsError):
        run(replace(manifest, chapters=(a, b, c, manifest.chapters[3])))


def test_case_C02_invalid_inputs_do_not_publish(book, tmp_path):
    manifest, files, run, _ = book
    with pytest.raises(RightsError):
        run(replace(manifest, complete=False))
    with pytest.raises(RightsError):
        run(files=files | {"third": b"mutated"})
    with pytest.raises(RightsError):
        run(files=files | {"unregistered": b"unapproved"})
    bad = b"\xff"
    with pytest.raises(RightsError):
        run(
            replace(
                manifest, chapters=(replace(manifest.chapters[0], sha256=sha256(bad).hexdigest()),)
            ),
            {"first": bad},
        )
    with pytest.raises(RightsError):
        run(check=lambda doc, action: doc.evidence if action != Action.RETAIN else None)
    assert not (tmp_path / "pack").exists()


def test_case_C02_proposal_original_integrity_and_authority(book, tmp_path):
    manifest, data, run, store = book
    item = run()
    isolated = run(replace(manifest, evidence="a" * 64))
    assert isolated.edition.catalog.original.address != item.edition.catalog.original.address
    _, _, grant = local(tmp_path, item)
    builder, publisher = Mock(), Mock()
    builder.stage.return_value = item.version
    publisher.approve.return_value = grant.fingerprint
    with pytest.raises(RightsError):
        item.publish(builder, publisher, replace(grant, evidence="a" * 64))
    builder.stage.assert_not_called()
    assert item.publish(builder, publisher, grant) == grant.fingerprint
    edition, approved, original, text = publisher.approve.call_args.args
    assert edition == item.edition and approved == grant
    with ZipFile(BytesIO(original)) as pack:
        assert [pack.read(f"items/{i}") for i in range(1, 5)] == list(data.values())
    assert (
        text.decode()
        == "臺上。臺上。\r\n“第Ａ號🙂，\r\n回來！”\r\n作者附言\n他抬眼。\r\r广告\n臺下。\n门开了。\n后记\n"
    )
    c = edition.catalog
    assert store(c.original.source.owner_id).read(c.original) == original
    damaged = tmp_path / "pack" / c.text.address
    damaged.chmod(0o600)
    damaged.write_bytes(b"broken")
    with pytest.raises((RightsError, MaterialError)):
        item.publish(builder, publisher, grant)
    assert publisher.approve.call_count == 1


def test_case_C02_reopen_from_pins_and_recheck_during_publication(book, tmp_path):
    from novel.library.ingest import reopen

    manifest, files, run, store = book
    doc = replace(manifest, revision=2)
    pack = run(doc, {k: v for k, v in files.items() if k != "second"})
    before = {p: p.stat().st_ino for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    scope = EVIDENCE

    def check(doc, action):
        return scope

    fresh = reopen(doc, pack.edition, pack.pin, store, check)
    assert fresh == pack
    assert before == {p: p.stat().st_ino for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    with pytest.raises(RightsError):
        reopen(replace(doc, group="冒用"), pack.edition, pack.pin, store, check)
    with pytest.raises(RightsError):
        reopen(doc, pack.edition, run().pin, store, check)
    reader, _, grant = local(tmp_path, fresh)
    part = fresh.search(
        reader, Use("人", "工程", "编目", Action.SEARCH), Selection(grant, fresh.sections[1])
    )
    assert [c.text for c in part] == ["臺下门开了"]
    builder, publisher = Mock(), Mock()

    def withdraw(edition):
        nonlocal scope
        scope = "f" * 64
        return pack.version

    builder.stage.side_effect = withdraw
    with pytest.raises(RightsError, match="source_changed"):
        fresh.publish(builder, publisher, grant)
    publisher.approve.assert_not_called()
    with pytest.raises(RightsError):
        reopen(doc, pack.edition, pack.pin, store, check)


def test_case_C02_cr_lf_boundary_and_duplicate_number(book, tmp_path):
    manifest, files, run, _ = book
    a, b, c, d = manifest.chapters
    x, y = b"ABC\r", b"\nYZ"
    doc = replace(
        manifest,
        chapters=(
            replace(a, sha256=sha256(x).hexdigest(), marks=()),
            replace(b, sha256=sha256(y).hexdigest(), marks=()),
            c,
            replace(d, number=3),
        ),
    )
    item = run(doc, files | {"first": x, "second": y})
    assert {p.chapter for p in item.edition.catalog.lines} == {1, 2}
    assert [(g.first, g.last, g.reason) for g in item.gaps] == [(3, 3, "order"), (4, 4, "missing")]
    reader, _, grant = local(tmp_path, item)
    result = item.search(
        reader, Use("人", "工程", "编目", Action.SEARCH), Selection(grant, item.sections[0])
    )
    assert result[0].text == "ABCYZ"
    assert result[0].window(2, 4) == Window(1, 2, 3, 1)


def test_case_C02_nonbody_only_chapter_is_isolated_and_compare_does_not_fold(book, tmp_path):
    from novel.library.ingest import comparison_char

    manifest, _, run, _ = book
    a, b, c, d = manifest.chapters
    only_ad = run(replace(manifest, chapters=(a, b, replace(c, marks=((1, "ad"),)), d)))
    assert [(g.first, g.last, g.reason, g.before) for g in only_ad.gaps] == [(3, 3, "suspect", 8)]
    reader, _, grant = local(tmp_path, only_ad)
    assert "".join(map(comparison_char, "Ａ１　臺︰，！🙂")) == "A1臺🙂"
    assert comparison_char("￣") == "¯"
    with pytest.raises(RightsError, match="invalid_fold"):
        only_ad.search(
            reader,
            Use("人", "工程", "编目", Action.COMPARE),
            Selection(grant, only_ad.sections[0]),
            fold={"臺": "台"},
        )
