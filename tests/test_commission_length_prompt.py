"""D02/D03. Distinct scopes preserve original evidence without adding hard constraints."""

import pytest

from novel.book import extract, resolve
from novel.book.extract.results import Candidate
from novel.book.resolve import materials
from tests import test_commission_extract as reader
from tests import test_commission_resolve as names

pytestmark = pytest.mark.offline
LINE = "全书最多两万字，每章不少于1800字。"


@pytest.fixture
def length_input(monkeypatch, request):
    monkeypatch.setattr(reader, "FIRST", LINE)
    return request.getfixturevalue("original")


original = reader.source


def read(case):
    _, service, store, _ = case
    rows = service.db.read(lambda c: extract.read(c, service.book, store))
    from tests.test_length_verification import prefer

    items = [prefer(1, LINE, "全书", "全书最多两万字"), prefer(2, LINE, "每章", "每章不少于1800字")]
    out = extract.Extract.model_validate(
        dict(条目=items, 段落覆盖=[dict(段号=1, 条目序号=[1, 2])], 待回查=[])
    )
    anchors = extract.verify(out, rows, (1,))
    return (
        service.book,
        rows,
        {item.局部序号: Candidate(1, item, anchors[item.局部序号]) for item in out.条目},
    )


def test_case_D02_separate_length_terms_preserve_the_complete_source(length_input):
    book, rows, items = read(length_input)
    _, blocks = extract.pack(rows, (1,), book)
    for phrase in ("偏好", "预期篇幅", "发展阶段", "叙事方式", "不编造"):
        assert phrase in blocks[0].text
    assert [b.text for b in blocks if b.slot == "责任段" and b.text == LINE] == [LINE]
    assert items[1].evidence == items[2].evidence
    assert not items[2].item.关联事项 and items[2].item.原称与内容.内容 == "每章不少于1800字"


def test_case_D03_length_terms_keep_their_own_scope(length_input):
    book, rows, items = read(length_input)
    blocks = materials.pack(book, materials.Inputs(rows, items, (), (), ()), (1, 2))
    assert "篇幅偏好" in blocks[0].text and "不建立" in blocks[0].text
    groups = []
    for i, scope in enumerate(("全书", "每章"), 1):
        record = names.person(i, scope, category="规则"), 1, LINE
        groups.append(names.group([record]))
    answer = resolve.Proposal.model_validate(names.proposal(*groups))
    assert resolve.verify(answer, items) == ()
