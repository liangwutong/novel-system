"""C05. Self-authored local chapters and authorized C02 packages."""

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

import pytest

from novel.core.material import Domain, Kind, Source, TextVersion
from novel.core.rights import Action, Grant, Reader, RightsError, Rule, Selection, Use, Window
from novel.library.ingest import Chapter, Manifest, ingest
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage
from tests.test_library_ingest import EVIDENCE, NOW, permit

pytestmark = pytest.mark.offline
USE = Use("人", "工程", "核对", Action.COMPARE)
LINE = "渡口风停之前把青铜铃收好"


@pytest.fixture
def api():
    from novel.library import fingerprint

    return fingerprint


@pytest.fixture
def fixture(tmp_path):
    def local(text, chapter=2, book="本书"):
        objects = LocalMaterialStore(tmp_path / "book", book)
        src = (
            Source(Domain.FINAL, book, 1, 1)
            if chapter == 1
            else Source(Domain.CANDIDATE, book, chapter, 1, "甲案")
        )
        return TextVersion.load(
            objects,
            objects.put(src, Kind.ORIGINAL, text.encode()),
            objects.put(src, Kind.TEXT, text.encode()),
        )

    def package(*parts, missing=(), marks=None, revision=1, compare=True):
        files = {f"章{i}": s.encode() for i, s in enumerate(parts, 1)}
        entries = tuple(
            Chapter(i, k, sha256(data).hexdigest(), k, marks=(marks or {}).get(i, ()))
            for i, (k, data) in enumerate(files.items(), 1)
        )
        doc = Manifest(
            "渡口",
            "底本",
            revision,
            "组",
            "批",
            "自拟",
            "撤回",
            EVIDENCE,
            True,
            len(parts),
            entries,
        )
        for i in missing:
            del files[f"章{i}"]
        item = ingest(
            doc, files, lambda key: LocalMaterialStore(tmp_path / "ext", key, external=True), permit
        )
        actions = [Action.READ, Action.SEARCH]
        if compare:
            actions.append(Action.COMPARE)
        grant = Grant(
            f"比对{revision}",
            1,
            item.version,
            "人",
            "工程",
            "核对",
            NOW,
            NOW + timedelta(days=1),
            EVIDENCE,
            tuple(Rule(a, w) for w in item.sections for a in actions),
        )
        ledger = LocalLedger(tmp_path / "ledger")
        ledger.issue(grant)
        reader = Reader(
            LocalPackage(tmp_path / "ext", (item.pin,)), ledger, "人", "工程", lambda: NOW
        )
        full = Window(1, 0, len(item.locations), item.edition.catalog.lines[-1].length)
        return item, reader, Selection(grant, full), ledger

    return local, package


def test_case_C05_window_rightmost_position_and_collision(api, fixture):
    assert len(LINE) == 12
    assert list(api.fingerprints(LINE[:-1])) == []
    assert list(api.fingerprints(LINE + "吧啊", hash8=lambda _: 9)) == [(4, 9), (5, 9), (6, 9)]
    # Overlapping windows share their unique minimum and must not duplicate it.
    assert list(api.fingerprints(LINE + "吧啊", hash8=lambda s: 0 if s[0] == "风" else 7)) == [
        (2, 0)
    ]
    local, package = fixture
    item, reader, sel, _ = package("村头的黄狗趴在屋檐底下睡觉")
    assert api.compare(local(LINE), item, reader, USE, sel, hash8=lambda _: 0) == ()


@pytest.mark.parametrize("pieces", [(1, 11), (11, 1), (3, 2, 1, 4, 2)])
def test_case_C05_twelve_across_tiny_chapters_both_ways(api, fixture, pieces):
    local, package = fixture
    parts = []
    start = 0
    for n in pieces:
        parts.append("，".join(LINE[start : start + n]))
        start += n
    item, reader, sel, ledger = package(*parts)
    prior = local("山外。" + LINE[:11], 1)
    draft = local("！" + LINE[11:] + "。后来")
    (hit,) = api.compare(draft, item, reader, USE, sel, previous=prior)
    assert hit.size == 12 and hit.kind == "wording"
    assert [c.quote for c in hit.local] == [LINE[:11], LINE[11:]]
    assert hit.external.quote == "\n".join(parts)
    assert hit.reading.selections == (sel,) and hit.version == item.version
    assert hit.external.original_sha256 == item.edition.catalog.original.sha256
    assert hit.external.spans[0].paragraph == 1 and hit.external.spans[-1].paragraph == len(pieces)
    assert hit.local[-1].spans[0].start == 1
    ledger.revoke(sel.grant)
    with pytest.raises(RightsError):
        reader.recheck(hit.reading, hit.reading.fingerprint, USE)
    with pytest.raises(RightsError):
        api.compare(draft, item, reader, USE, sel, previous=prior)


def test_case_C05_exact_extension_distinct_anchors_and_punctuation(api, fixture):
    local, package = fixture
    original = "A" + LINE + "又过了好几夜直到月落"
    outside = "Ａ" + LINE + "又过了好几夜直到月落"
    item, reader, sel, _ = package("前文" + outside[:14], "。" + outside[14:] + "。后记")
    draft = local("🙂" + original + "。\r\n" + original + "。")
    hits = api.compare(draft, item, reader, USE, sel)
    assert len(hits) == 2
    assert {h.local[0].spans[0].paragraph for h in hits} == {1, 2}
    assert all(h.size == len(original) and h.local[0].quote == original for h in hits)
    assert all(h.external.quote == outside[:14] + "\n。" + outside[14:] for h in hits)
    assert all(h.reading.selections[0].bounds == Window(1, 2, 2, len(original) - 13) for h in hits)


@pytest.mark.parametrize("missing,marks", [((2,), {}), ((), {2: ((1, "ad"),)})])
def test_case_C05_no_bridge_over_missing_or_nonbody(api, fixture, missing, marks):
    local, package = fixture
    item, reader, sel, _ = package(LINE[:8], "！", LINE[8:], missing=missing, marks=marks)
    assert not api.compare(local(LINE), item, reader, USE, sel)


def test_case_C05_permission_scope_and_edition(api, fixture):
    local, package = fixture
    item, reader, sel, _ = package(LINE)
    draft = local(LINE)
    assert not api.compare(draft, item, reader, USE, replace(sel, bounds=Window(1, 1, 1, 12)))
    other, reader2, sel2, _ = package(LINE, revision=2, compare=False)
    for edition, client, usage, choice in (
        (other, reader, USE, sel),
        (other, reader2, USE, sel2),
        (item, reader, replace(USE, mode=Action.SEARCH), sel),
    ):
        with pytest.raises(RightsError):
            api.compare(draft, edition, client, usage, choice)


def test_case_C05_previous_alone_is_not_a_current_hit(api, fixture):
    local, package = fixture
    item, reader, sel, _ = package(LINE)
    assert not api.compare(local("后来。"), item, reader, USE, sel, previous=local(LINE, 1))
    with pytest.raises(ValueError):
        api.compare(local("后来。"), item, reader, USE, sel, previous=local("前一章", 1, "另书"))


def test_case_C05_dialogue_name_and_common_phrase_are_only_clues(api, fixture):
    local, package = fixture
    item, reader, sel, _ = package("“借水！”又道：“且慢。”暮浦小栈。")
    draft = local("暮浦小栈，沈禾道：「借水。」船主回道：“且慢！”")
    hits = api.compare(draft, item, reader, USE, sel, names=("暮浦小栈",), common=("且慢",))
    assert {(h.kind, h.external.quote) for h in hits} == {
        ("dialogue", "借水"),
        ("name", "暮浦小栈"),
        ("common", "且慢"),
    }


@pytest.mark.parametrize("prefix", [4, 15, 38])
def test_case_C05_late_minimum_in_window_extends_to_original_offsets(api, fixture, prefix):
    local, package = fixture
    # The shared eight-character seed only becomes the minimum after characters
    # on its right arrive. No later window can recover the position.
    item, reader, sel, _ = package("前" * prefix + LINE[:8], "后" * 16)

    def weight(t):
        return 0 if t.startswith("前") else 1 if t.startswith(LINE[0]) else 2

    (hit,) = api.compare(local(LINE), item, reader, USE, sel, hash8=weight)
    assert hit.external.quote == LINE[:8] and hit.size == 8


def test_case_C05_rolling_extension_and_separate_same_text_positions(api, fixture):
    local, package = fixture
    phrase = "南北" + LINE + "夜半回航"
    item, reader, sel, _ = package("前" * 32 + phrase[:9], phrase[9:] + "后" * 56 + phrase)
    hits = api.compare(local(phrase), item, reader, USE, sel)
    assert len(hits) == 2
    assert {h.external.quote for h in hits} == {phrase[:9] + "\n" + phrase[9:], phrase}
    assert all(h.size == len(phrase) and h.local[0].quote == phrase for h in hits)
    assert {h.external.spans[0].paragraph for h in hits} == {1, 2}


def test_case_C05_revoked_between_projection_and_exact_evidence(api, fixture):
    local, package = fixture
    item, reader, sel, ledger = package(LINE[:5], LINE[5:])
    windows = []

    class Witness:
        def read(self, catalog, bounds):
            windows.append(bounds)
            result = reader.package.read(catalog, bounds)
            if len(windows) == 3:
                ledger.revoke(sel.grant)
            return result

    with pytest.raises(RightsError):
        api.compare(local(LINE), item, replace(reader, package=Witness()), USE, sel)
    assert windows == [Window(1, 0, 1, 5), Window(2, 0, 2, 7), sel.bounds]


def test_case_C05_single_character_only_complete_dialogue_unless_named(api, fixture):
    local, package = fixture
    item, reader, sel, _ = package("门没开。灯火，开，已迟。\n答道：「开！」\n见过澜宫。")
    hits = api.compare(local("开口一问：“开？”他喊。澜"), item, reader, USE, sel, names=("澜",))
    assert [(h.kind, h.external.quote, h.external.spans[0].paragraph) for h in hits] == [
        ("common", "开", 2),
        ("name", "澜", 3),
    ]
    assert hits[0].local[0].spans[0].start == 6
    assert (
        api.compare(local("“开？”"), item, reader, USE, replace(sel, bounds=Window(2, 3, 2, 4)))
        == ()
    )
