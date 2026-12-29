"""Single TXT through real C02, on self-written local fixtures only."""

import hashlib
import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from novel.core.rights import Action, RightsError, Selection, Use
from novel.library.ingest import reopen
from novel.storage.material import LocalMaterialStore
from ops.study_txt import ingest_txt, main, split_txt
from tests.test_library_ingest import EVIDENCE, local, permit

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("encoding", ["utf-8", "gb18030"])
@pytest.mark.parametrize("last", ["一", "3"])
def test_case_C02_single_txt_volume_numbers_archive_and_coordinates(tmp_path, last, encoding):
    text = (
        "第一卷 海\r\n第一章 上船\r\n海风吹过。\r\n\r\n"
        "第２章 还钱\n他说第一章结束了。\r第二卷 山\n"
        f"第{last}章 送客\n　　雷声在山外。"
    )
    raw = text.encode("utf-8-sig" if encoding == "utf-8" else encoding)

    def store(key):
        return LocalMaterialStore(tmp_path / "pack", key, external=True)

    seen = []

    def check(manifest, action):
        seen.append(action)
        return permit(manifest, action)

    kwargs = dict(
        work_id="自拟一",
        source_id="本地",
        revision=1,
        group="同源甲",
        batch="批甲",
        holder="自拟",
        withdrawal="原渠道",
        evidence=EVIDENCE,
        complete=True,
    )
    prepared = ingest_txt(raw, total=3, encoding=encoding, store=store, check=check, **kwargs)
    assert not prepared.gaps
    assert set(seen) == {Action.READ, Action.RETAIN, Action.PARSE}
    assert [(c.volume, c.number) for c in prepared.manifest.chapters] == [(1, 1), (1, 2), (2, 3)]
    catalog = prepared.edition.catalog
    saved = store(catalog.original.source.owner_id)
    with ZipFile(BytesIO(saved.read(catalog.original))) as z:
        assert b"".join(z.read(f"items/{n}") for n in range(1, 4)) == raw
    assert reopen(prepared.manifest, prepared.edition, prepared.pin, store, permit) == prepared
    assert prepared.locations[0].kind == "body"
    assert (
        raw[prepared.locations[0].start : prepared.locations[0].end].decode(encoding)
        == "海风吹过。"
    )
    assert prepared.locations[-1].kind == "body"
    for row, line in zip(prepared.locations, catalog.lines, strict=True):
        offset = int(row.key.rsplit(":", 1)[1])
        original = raw[offset + row.start : offset + row.end].decode(encoding)
        assert hashlib.sha256(original.encode()).hexdigest() == line.sha256

    reader, ledger, grant = local(tmp_path, prepared)
    use = Use("人", "工程", "编目", Action.SEARCH)
    selection = Selection(grant, prepared.sections[0])
    hits = prepared.search(reader, use, selection)
    assert [chunk.text for chunk in hits] == ["海风吹过他说第一章结束了雷声在山外"]
    hit = Selection(grant, hits[0].window(12, 14))
    assert reader.prepare(use, (hit,)).citations[0].quote == "雷声"
    from novel.library.scenes.windows import partition, source

    lines, _ = source(reader.prepare(use, (selection,)), prepared)
    batches = tuple(partition(prepared, lines, limit=512, neighbor=8))
    assert [batch.chapter for batch in batches] == [1, 2, 3]
    assert len({batch.group for batch in batches}) == 1
    assert batches[0].readable.last == batches[1].responsibility.first
    ledger.revoke(grant)
    with pytest.raises(RightsError):
        prepared.search(reader, use, selection)

    def denied(*_):
        raise RightsError("source_denied")

    with pytest.raises(RightsError, match="source_denied"):
        ingest_txt(raw, total=3, encoding=encoding, store=None, check=denied, **kwargs)


def test_case_C02_headerless_and_scan_report_do_not_leak_text(tmp_path, capsys):
    p = tmp_path / "book.txt"
    raw = "手边的空碗。\n\n一\n他出去了。\n二\n天亮了。".encode()
    p.write_bytes(raw)
    main([str(p), "--expected", "1"])
    report = capsys.readouterr().out
    assert json.loads(report)["chapters"] == 1 and "空碗" not in report
    assert p.read_bytes() == raw
    (short,) = split_txt(raw, expected=1)
    assert not short.title and not short.marks
    ch = split_txt("第001章\n海\n第二章：风\n山\n".encode(), expected=2)
    assert [x.volume for x in ch] == [None, None]
    (single,) = split_txt("第一回他进城，没人认识他。\n又下雨了。".encode(), expected=1)
    assert single.title is None
    body = "".join(
        f"第{x}章 章名\n第{i}条记录\n"
        for i, x in enumerate(("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一"))
    )
    assert len(split_txt(body.encode(), expected=11)) == 11


@pytest.mark.parametrize(
    "source,expected,reason",
    [
        ("第一章 山\n路\n第三章 河\n河", 2, "chapter_order"),
        ("第二章 山\n路\n第一章 河\n河", 2, "chapter_order"),
        ("第一章 山\n路\n第一章 河\n河", 2, "chapter_order"),
        ("第一章 山\n路\n第二章 河\n路", 2, "duplicate_body"),
        ("第一卷 山\n第一章 山\n风\n第三卷 水\n第一章 河\n路", 2, "volume_order"),
        ("第一章 山\n\n第二章 河\n路", 2, "empty_chapter"),
        ("第一章 山\n河\n", 2, "chapter_count"),
        ("第一章 山\n河\n第二章 河\n未\ue000", 2, "suspect_text"),
        ("正文\n第一章 山\n河", 1, "unassigned_prefix"),
        ("第一章 山\n河\n第二章 河\nhttps://ad.example", 2, "review_line"),
        ("一\n某日\n二\n春", 2, "chapter_count"),
        ("第一章 正文\n风\n完本感言\n谢谢。", 1, "review_line"),
        ("第一章 正文\n风\n番外一 日出\n雨", 1, "review_line"),
        ("第一章 正文\n风\n第二卷 山", 1, "volume_order"),
        ("第一卷 海\n第一章 海\n风\n第二卷 山", 1, "empty_volume"),
    ],
)
def test_case_C02_txt_gap_and_noise_are_not_silently_fixed(source, expected, reason):
    with pytest.raises(RightsError, match=reason):
        split_txt(source.encode(), expected=expected)


def test_case_C02_txt_strict_encoding():
    with pytest.raises(RightsError, match="invalid_encoding"):
        split_txt(b"\xff", expected=1)


def test_case_C02_only_a_prefix_can_be_a_heading():
    from novel.library.ingest import Chapter, Manifest
    from novel.library.ingest.directory import parse

    raw = "首句。\n中段。\n末句。".encode()
    chapter = Chapter(1, "自拟", hashlib.sha256(raw).hexdigest(), "第一章", marks=((2, "heading"),))
    doc = Manifest("自拟", "原件", 1, "同源", "批", "自拟", "撤回", EVIDENCE, True, 1, (chapter,))
    with pytest.raises(RightsError, match="misplaced_heading"):
        parse(doc, {"自拟": raw})
