"""N10. F01 can request an extra locked passage, never a wider task."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, Request, Source, TextVersion, Versions
from novel.core.rights import Receiver
from novel.gateway.tools.protocol import Proceed, Read, Return
from novel.planning.split.protocol import Look, options
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import compile_prompt
from novel.storage.material import LocalMaterialStore

pytestmark = pytest.mark.offline


@pytest.fixture
def case(tmp_path):
    from novel.planning.replan.model import Case

    store = LocalMaterialStore(tmp_path, "渡船")
    data = "沈禾摇头，摇头说不做长工。\n只肯临时帮一晚。\n码头上有人唱歌。\n沈禾已换班。".encode()
    src = Source(Domain.FINAL, "渡船", 1, 1)
    text = TextVersion.load(store, *(store.put(src, k, data) for k in (Kind.ORIGINAL, Kind.TEXT)))
    a, b, _, d = (text.excerpt(p.number, 0, p.number, p.end - p.start) for p in text.paragraphs)
    return Case(
        Versions("渡船", "锁后", 1, 1, 2, 3, 1, 2, 1),
        "7",
        17,
        (),
        (),
        (a,),
        (b, d),
        "沈禾",
        "沈禾会临时帮忙吗？",
        2,
    )


def read(case, begin=0, end=1, alias="M1"):
    return Read(
        决定="回读原段",
        条目=[
            dict(
                材料编号=alias,
                起段偏移=begin,
                止段偏移=end,
                疑点=case.question,
                用途="确认帮忙范围",
            )
        ],
    )


def look(case, **kw):
    task = dict(
        决定="查本书", 对象=case.subject, 具体问题=case.question, 已有线索="M1", 用途="核实经过"
    )
    return Look(**(task | kw))


def test_case_N10_no_future_proof_sent_and_no_scope_expansion_on_restore(case):
    from novel.planning.replan import lookup

    blocks, tools, models = lookup.build(case)
    assert tools == ("查本书", "回读原段") and models == options(tools)
    key = RoundKey("B03", "F01")
    compiled = compile_prompt(
        Request("渡船", "planning", 18, "补查", case.snapshot, {}),
        key,
        blocks,
        receiver=Receiver("B03", load_registry().rounds[key].route.provider, "cn", 0, False, False),
        purpose="planning",
        cutoff=1,
        moment=case.moment,
        tools=tools,
    )
    assert (
        case.subject in compiled.user and "M1" in compiled.user and case.question in compiled.user
    )
    assert case.initial[0].quote in compiled.user and not any(
        q.quote in compiled.user for q in case.reserve
    )
    assert lookup.resolve(case, read(case)) == case.reserve[:1]
    assert lookup.resolve(case, look(case)) == case.reserve[1:]
    assert lookup.resolve(case, read(case, end=0)) == ()
    assert lookup.resolve(case, Proceed(决定="继续")) == ()
    wide = replace(case, reserve=case.reserve[1:])
    assert lookup.build(wide)[1] == ("查本书",)
    with pytest.raises(ValueError):
        lookup.resolve(wide, read(case))
    assert lookup.resolve(replace(case, reserve=case.reserve[:1]), look(case)) == ()


def test_case_N10_no_extra_tool_subject_material_or_ambiguous_return(case):
    from novel.planning.replan import lookup

    def back(text):
        return Return(
            决定="退回", 受影响的事=case.question, 依据=[dict(材料编号="M1", 段号=1, 引句=text)]
        )

    assert lookup.resolve(case, back("不做长工")) == ()
    for value in (
        back("摇头"),
        back("临时帮一晚"),
        read(case, end=2),
        read(case, alias="M2"),
        look(case, 对象="许川"),
        look(case, 具体问题="今晚在何处"),
        look(case, 已有线索="换班"),
    ):
        with pytest.raises(ValueError):
            lookup.resolve(case, value)


def test_case_N10_only_prefetched_locked_originals_can_enter_the_window(case):
    from novel.planning.replan import lookup

    q = case.reserve[0]
    for src in (
        replace(q.source, domain=Domain.EXTERNAL),
        replace(q.source, owner_id="旁书"),
        replace(q.source, local_id=2),
        replace(q.source, revision=2),
    ):
        with pytest.raises(ValueError):
            lookup.build(replace(case, reserve=(replace(q, source=src),)))
    for wrong in (
        replace(case, subject=""),
        replace(case, question=" "),
        replace(case, reserve=()),
        replace(case, initial=()),
        replace(case, reserve=case.initial),
    ):
        with pytest.raises(ValueError):
            lookup.resolve(wrong, read(case))
