"""U10. Local retrieval locates examples without creating new use grants or exporting text."""

import json
from types import SimpleNamespace

import pytest

from novel.core.rights import RightsError
from ops import study_packages as books
from ops.study_windows import Need, reread, search, selection
from tests.test_study_packages import site as site

pytestmark = pytest.mark.offline


class Local:
    version = "offline"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def encode(self, texts):
        return [(1.0,)] * len(texts)

    def score(self, question, pairs):
        return SimpleNamespace(
            items=[SimpleNamespace(logit=float("海客" in t), quote_end=len(t)) for _, t in pairs]
        )


@pytest.fixture
def pair(site, monkeypatch):
    root, ledger, create, check = site
    names = ("渡灯", "海客")
    monkeypatch.setattr(books, "FIRST", {s: (s + "来源", s + "作者", 2) for s in names})
    a, b = (create(s, outbound=False) for s in names)
    check("双", a, b)
    return books.reviewed(root, "双", a.grant.subject, local_only=True), ledger


def test_case_U10_study_windows_source_chapter_and_adjacent_reread(pair, monkeypatch):
    sources, ledger = pair
    needs = {
        "出场": Need("旅人初至", "来到", "山下"),
        "结尾": Need("失去照明", "灯", "灭"),
        "空": Need("下雪", "雪", "灯"),
    }
    result = search(sources, needs, encoder=Local, reranker=Local)
    assert "山下" not in json.dumps(result, ensure_ascii=False)
    assert not result["actions"]["空"]
    b, a = result["actions"]["出场"]
    assert b["work"] == "海客" and b["chapter"] == 1 and b["chapters"] == [1, 2]
    assert a["work"] == "渡灯" and result["actions"]["结尾"][0]["chapter"] == 2
    src = sources[1]
    assert reread(src, b).quote == "海客来到山下。"
    assert reread(src, b, "chapter_text").quote == "海客来到山下。"
    assert reread(src, b, "sequence").quote == "海客来到山下。\n灯灭了。"
    with pytest.raises(RightsError):
        selection(src, a)
    with pytest.raises(RightsError):
        selection(src, b | {"source_id": "另一个版本"})
    with pytest.raises(RightsError):
        reread(src, b | {"passage": b["passage"] | {"sha256": "0" * 64}})
    catalog = src.reader.package.directory(b["version"])
    expected = selection(src, b, "sequence")
    with monkeypatch.context() as patch:
        patch.setattr(src.reader.package, "directory", lambda *_: pytest.fail("decoded twice"))
        assert selection(src, b, "sequence", catalog=catalog) == expected
        with pytest.raises(RightsError):
            selection(src, a, "sequence", catalog=catalog)
    ledger.revoke(src.selection.grant)
    with pytest.raises(RightsError):
        reread(src, b)
    with pytest.raises(RightsError):
        search(sources, needs, encoder=Local, reranker=Local)


def test_case_U10_study_windows_exact_crlf_and_non_initial_paragraphs():
    from hashlib import sha256

    from ops.study_windows import _lines, _range

    sample = "入夜。\r\n\r\n客人问路。\r\n只见一点微光。\r\n天亮了。"
    lines = _lines(sample)
    full = _range(lines, 2, 0, 4)
    middle = _range(lines, 2, 2, 3)
    assert len(lines) == 5 and full["sha256"] == sha256(sample.encode()).hexdigest()
    quote = "客人问路。\r\n只见一点微光。"
    assert middle == {
        "first": 4,
        "start": 0,
        "last": 5,
        "end": len("只见一点微光。"),
        "chars": len(quote),
        "sha256": sha256(quote.encode()).hexdigest(),
    }
