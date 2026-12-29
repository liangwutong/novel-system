"""N03. B03 consults a fixed, cropped local window. The decision itself cannot reveal it."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, Request, Source, TextVersion, Versions
from novel.core.rights import Receiver
from novel.gateway.tools.protocol import Proceed, Read, Return
from novel.planning.split.protocol import Look, options
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.storage.material import LocalMaterialStore

pytestmark = pytest.mark.offline


@pytest.fixture
def window(tmp_path):
    from novel.verify.semantic.model import Case, Concern
    from novel.verify.semantic.protocol import Answer

    store = LocalMaterialStore(tmp_path, "书")

    def text(src, *lines):
        data = "\n".join(lines).encode()
        return TextVersion.load(
            store, *(store.put(src, k, data) for k in (Kind.ORIGINAL, Kind.TEXT))
        )

    old = text(Source(Domain.FINAL, "书", 1, 1), "沈禾进了门。", "忘了捎信。", "沈禾曾有回信。")
    new = text(
        Source(Domain.CANDIDATE, "书", 12, 1, "乙"),
        "沈禾停步。",
        "船夫催他，催他。",
        "密语。沈禾递上回信。另有私信。",
        "另一岸也有人。",
    )
    a, b = old.locate(1, "沈禾进了门。").unique(), new.locate(2, "船夫催他，催他。").unique()
    reserve = (
        old.locate(3, "沈禾曾有回信。").unique(),
        new.locate(1, "沈禾停步。").unique(),
        new.locate(3, "沈禾递上回信。").unique(),
    )
    c = Case(
        Versions("书", "快照", 1, 1, 2, 3, 1, 2, 1),
        Concern("未完事项", "沈禾答应的信送了吗", "沈禾", "行动", "未完", 1),
        "沈禾",
        2,
        (2, 3, reserve[-1].spans[0].end),
        new.locate(2, "船夫").unique(),
        (a, b),
        reserve,
        "此前答应送信",
        12,
        "乙",
        11,
        "b" * 64,
    )
    first = Answer(
        问题=c.concern.question,
        所查范围=["M1", "M2"],
        前引=[dict(材料编号="M2", 段号=2, 引句="船夫")],
        后引=[],
        可证结论="待证",
        仍未定=["是否递信"],
        建议="待查",
        适用的人="沈禾",
        时点=2,
        层次="履行",
    )
    return c, first


def read(alias="M2", start=0, end=1):
    return Read(
        决定="回读原段",
        条目=[dict(材料编号=alias, 起段偏移=start, 止段偏移=end, 疑点="是否递信", 用途="确认回应")],
    )


def look(who="沈禾", question="是否递信", hint=""):
    return Look(决定="查本书", 对象=who, 具体问题=question, 已有线索=hint, 用途="确认回应")


def test_case_N03_lookup_sends_only_initial_exact_ranges_and_admits_only_new_citations(window):
    from novel.verify.semantic import lookup

    case, first = window
    blocks, tools, models = lookup.build(case, first)
    assert tools == ("查本书", "回读原段") and models == options(tools)
    request = Request("书", "planning", 14, "复查", case.snapshot, {}, branch="乙")
    compiled = compile_prompt(
        request,
        RoundKey("B03", "V06"),
        blocks,
        receiver=Receiver("B03", "deepseek", "cn", 0, False, False),
        purpose="review",
        cutoff=1,
        moment=2,
        tools=tools,
    )
    assert "是否递信" in compiled.user and "M2" in compiled.user
    assert all(q.quote in compiled.user for q in case.initial)
    assert all(q.quote not in compiled.user for q in case.reserve)
    assert lookup.resolve(case, first, read(start=-1)) == case.reserve[1:]
    assert lookup.resolve(case, first, read(start=1)) == case.reserve[-1:]
    assert lookup.resolve(case, first, read(end=0)) == ()
    assert lookup.resolve(case, first, Proceed(决定="继续")) == ()


def test_case_N03_lookup_sparse_reserve_same_question_no_hit_and_disallowed_scope(window):
    from novel.verify.semantic import lookup

    c, f = window
    remote = replace(c, reserve=c.reserve[:1])
    assert lookup.build(remote, f)[1] == ("查本书",)
    assert lookup.resolve(remote, f, look()) == remote.reserve
    no_hit = replace(remote, concern=replace(remote.concern, person="船夫"))
    assert lookup.resolve(no_hit, f.model_copy(update={"适用的人": "船夫"}), look("船夫")) == ()
    assert lookup.resolve(c, f, look(question=c.concern.question)) == c.reserve
    assert lookup.build(replace(c, reserve=()), f)[1] == ()
    assert lookup.resolve(replace(c, reserve=()), f, Proceed(决定="继续")) == ()
    for value in (
        look("船夫"),
        look(question="查所有人"),
        look(hint="未发暗记"),
        read("M3"),
        read("M1", 0, 2),
        read("M2", 1, 0),
        read("M2", -1, 2),
        read("M2", 0, 2),
    ):
        with pytest.raises(ValueError):
            lookup.resolve(c, f, value)


def test_case_N03_lookup_return_verifies_only_unique_cited_words_sent_before(window):
    from novel.verify.semantic import lookup

    c, f = window

    def back(text, label="M2", p=2):
        return Return(
            决定="退回", 受影响的事=f.问题, 依据=[dict(材料编号=label, 段号=p, 引句=text)]
        )

    assert lookup.resolve(c, f, back("船夫")) == ()
    for q in (back("催他"), back("船夫", p=1), back("船夫递信"), back("沈禾递上回信", "M5", 3)):
        with pytest.raises(ValueError):
            lookup.resolve(c, f, q)


def test_case_N03_lookup_no_other_branch_later_time_or_swapped_revision(window):
    from novel.verify.semantic import lookup

    c, f = window
    q = c.reserve[-1]
    for invalid in (
        replace(q, source=replace(q.source, branch="甲")),
        replace(q, source=replace(q.source, owner_id="他书")),
        replace(q, source=replace(q.source, revision=2)),
        replace(q, original_sha256="a" * 64),
    ):
        with pytest.raises(ValueError):
            lookup.resolve(replace(c, reserve=(invalid,)), f, read())
    with pytest.raises(ValueError):
        lookup.build(replace(c, cutoff=(2, 3, c.cutoff[-1] - 1)), f)
