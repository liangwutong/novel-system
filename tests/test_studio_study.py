"""Offline checks on synthetic TXT. Keep private sources out of test logs."""

from hashlib import sha256

import pytest

from ops.studio.study import StudyLibrary

pytestmark = pytest.mark.offline


def test_case_T05_studio_txt_reopens_exact_scoped_hits_and_chapter_neighbors(tmp_path):
    library = StudyLibrary(tmp_path, tmp_path / "private")
    contents = [
        "大雨过后到了港口。\r\n新船仍未下水。",
        "他的工牌不见了。\r\n柜台压着一张补办工牌的单子。",
        "新船已经下水。\r\n他在舷梯边停下。",
        "一周之后。",
    ]
    raw = "\r\n".join(f"第{i}章 开港\r\n{line}" for i, line in enumerate(contents, 1))
    book = library.import_txt("测试用自拟港口", raw.encode("utf-8-sig"), "自拟")
    assert book["local_only"] and book["chapters"] == 4
    assert book["source"] == "personal"
    assert library.import_txt("另一标题", raw) == book
    assert library.catalog()["books"] == [book]
    extra = library.import_txt("另一本", "前面那条船，工牌没留下。")
    assert not library.search("不存在的词组", [book["id"]])["hits"]
    assert not library.search("工牌", [])["hits"]
    hits = library.search("工牌", [book["id"]])["hits"]
    assert len(hits) == 1 and hits[0]["book_id"] != extra["id"]
    hit = hits[0]
    assert hit["heading"] == "第2章 开港"
    assert hit["chapter"] == 2
    reopened = StudyLibrary(tmp_path, tmp_path / "private")
    for span, expected in [
        ("passage", contents[1]),
        ("chapter", contents[1]),
        ("sequence", "\r\n".join(contents[:3])),
    ]:
        read = reopened.read(hit["id"], span)
        assert read["text"] == expected
        assert read["sha256"] == sha256(expected.encode()).hexdigest()
        assert read["local_only"] and read["span"] == span
    assert len(library.search("工牌")["hits"]) == 2
    assert len(library.search("工牌", limit=1)["hits"]) == 1
    assert not (tmp_path / ".local").exists()


def test_case_T05_studio_import_limits_version_and_coordinates(tmp_path):
    library = StudyLibrary(tmp_path, tmp_path / "private")
    for bad in ["", "   ", "\x00请勿读取", b"\xff", None]:
        with pytest.raises(ValueError):
            library.import_txt("自拟", bad)
    with pytest.raises(ValueError):
        library.import_txt("../other", "小节")
    library.import_txt("一篇", "第一章 收据\n筷子旁边是给女儿留的饭。")
    hit = library.search("生活")["hits"][0]
    for locator in ["../", hit["id"] + "a", None]:
        with pytest.raises(ValueError):
            library.read(locator)
    for ids in [None, "bad", [1], ["unknown"]]:
        with pytest.raises(ValueError):
            library.search("饭" if ids is not None else " ", ids)
    with pytest.raises(ValueError):
        library.read(hit["id"], "bad")
    files = list((tmp_path / "private" / "study").glob("*.txt"))
    assert len(files) == 1 and files[0].stat().st_mode & 0o077 == 0
    files[0].write_text("替换后的另一篇")
    with pytest.raises(ValueError):
        library.read(hit["id"])
    assert not library.catalog()["books"]


def test_case_T05_studio_long_unheaded_paragraph_and_heading_search(tmp_path):
    library = StudyLibrary(tmp_path, tmp_path / "private")
    long_text = "今天走出很远。" * 800 + "忽然听见风笛响。"
    personal = library.import_txt("无章节短篇", long_text)
    assert personal["chapters"] == 1
    hit = library.search("风笛")["hits"][0]
    fragment = library.read(hit["id"])
    assert "风笛" in fragment["text"] and len(fragment["text"]) < 2000
    assert library.read(hit["id"], "chapter")["text"] == long_text
    library.import_txt("自拟两章", "第一章 测试\n过了桥。\n第二章 铜锣湾\n到了。")
    assert library.search("铜锣湾")["hits"][0]["chapter"] == 2


def test_case_T05_studio_no_symlink_sources_and_explicit_encoding(tmp_path):
    library = StudyLibrary(tmp_path, tmp_path / "private")
    encoded = "第一章 留言\n旧钟停在三点。".encode("gb18030")
    with pytest.raises(ValueError):
        library.import_txt("习作", encoded)
    book = library.import_txt("习作", encoded, encoding="gb18030")
    hit = library.search("旧钟", [book["id"]])["hits"][0]
    location = tmp_path / "private" / "study" / (book["id"] + ".txt")
    other = location.rename(tmp_path / "outside")
    location.symlink_to(other)
    with pytest.raises(ValueError):
        library.read(hit["id"])
    assert not library.catalog()["books"]
    assert not library.search("旧钟")["hits"]


def test_case_T05_studio_overlapping_windows_do_not_cross_chapters(tmp_path):
    library = StudyLibrary(tmp_path, tmp_path / "private")
    lines = ["过河前的第一盏灯已经灭了。"] * 60
    lines[31] = "第二盏有钥匙。"
    raw = "第一章 这边\n" + "\n".join(lines) + "\n第二章 那边\n到了。"
    library.import_txt("路灯", raw)
    hit = library.search("钥匙")["hits"][0]
    fragment = library.read(hit["id"])
    assert fragment["text"] == "\n".join(lines[hit["first"] - 1 : hit["last"]])
    assert "钥匙" in fragment["text"] and "到了。" not in fragment["text"]
    assert library.read(hit["id"], "chapter")["text"] == "\n".join(lines)
    assert library.read(hit["id"], "sequence")["text"].endswith("到了。")
