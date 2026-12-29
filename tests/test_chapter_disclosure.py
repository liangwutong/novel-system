"""D12. Concrete listeners on an opening assertion cannot be switched by P07."""

import pytest

from novel.gateway.dispatch import DispatchError
from tests import test_planning_book as book
from tests import test_planning_chapter as chapter
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_chapter import prepared as prepared
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


@pytest.fixture
def hearing(request, monkeypatch):
    # Feed the existing publication path a fact authorised from chapter one.
    item, person = book.item, book.person

    def initial(n, *args, **kw):
        if n == 1 and kw.get("day") == "开篇前":
            kw["public"] = "第1章"
        return item(n, *args, **kw)

    def identity(i, *args, **kw):
        data = person(i, *args, **kw)
        if i == 1:
            data["听者"] = "沈禾"
        return data

    monkeypatch.setattr(book, "item", initial)
    monkeypatch.setattr(book, "person", identity)
    return request.getfixturevalue("prepared")


@pytest.mark.parametrize("other", [False, True])
def test_case_D12_first_disclosure_keeps_explicit_listener(hearing, other):
    data = chapter.proposal(hearing)
    scene = data["场次与候选材料编号"][0]
    listeners = ["实体1"]
    if other:
        listeners.append("拟议人物:许川")
    scene["新消息"] = [dict(来源="M1", 听者=listeners, 可说范围="沈禾持有原账册。")]
    if other:
        with pytest.raises(DispatchError, match="schema_error"):
            chapter.send(hearing, "P07", data)
    else:
        assert chapter.send(hearing, "P07", data).status() == "review"
