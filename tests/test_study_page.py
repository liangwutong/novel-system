"""Checked source spans are synthetic. No downloaded documents are available here."""

from hashlib import sha256

import pytest

from novel.core.rights import RightsError

pytestmark = pytest.mark.offline


def extract(piece):
    from ops.study_page import page_text

    head = "导航".encode()
    raw = head + piece.encode() + "广告".encode()
    return page_text(raw, sha256(raw).hexdigest(), len(head), len(raw) - 6)


def test_case_C02_reviewed_page_excludes_shell_keeps_semantics_and_positions():
    piece = (
        "<h1>夜</h1>\n<p>　甲&amp;乙<br />\n"
        '<span style="text-decoration: line-through;">不</span>在。</p>\n<hr />\n'
        '<p><span class="ruby">雨<span class="rt">音</span></span>。</p>'
    )
    item = extract(piece)
    assert item.text == "夜\n　甲&乙\n不在。\n\n雨音。"
    original = ("导航" + piece + "广告").encode()
    for mark in item.marks:
        if mark.kind == "strike":
            assert original[mark.start : mark.end].decode().endswith("不</span>")
            assert item.text[mark.left : mark.right] == "不"
    assert [mark.kind for mark in item.marks] == [
        "h1",
        "p",
        "br",
        "strike",
        "hr",
        "p",
        "ruby",
        "rt",
    ]
    assert item.text == extract(piece).text


def test_case_C02_reviewed_page_binding_and_bad_source():
    from ops.study_page import page_text

    for piece in (
        "<p>甲</p><script>乙</script>",
        "<p>甲",
        "<p>\ue001</p>",
        "<p>\ufffd</p>",
        '<p style="display:none">错</p>',
        "<p></p>",
        "<p>甲</p><p>乙</strong>",
    ):
        with pytest.raises(RightsError):
            extract(piece)
    with pytest.raises(RightsError, match="page_changed"):
        page_text(b"<p>x</p>", "1" * 64, 0, 8)


def test_case_C02_reviewed_single_paragraph_and_blank_lines():
    assert extract("<p>只一段。</p>").text == "只一段。"
    assert extract("<p>甲<br /><br />乙</p>").text == "甲\n\n乙"
    assert extract("<p>甲</p><p>甲</p>").text == "甲\n甲"


def test_case_C02_reviewed_page_does_not_mix_layout_with_story():
    assert extract("<blockquote>\n<p>甲</p>\n<p>乙</p>\n</blockquote>").text == "甲\n乙"
