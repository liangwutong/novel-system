"""N03. Retain the two readings at their real positions, including same-paragraph turns."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, Request, Source, TextVersion, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import Reply, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.storage.material import LocalMaterialStore

pytestmark = pytest.mark.offline


@pytest.fixture
def pair(tmp_path):
    from novel.verify.semantic import protocol as p
    from novel.verify.semantic.model import Case, Concern

    source = Source(Domain.CANDIDATE, "书一", 12, 1, "分支甲")
    store = LocalMaterialStore(tmp_path, "书一")
    lines = ("略。沈禾当众叫许川‘许先生’。", "关上门还是一句‘许兄’。", "许川应了两声，好，好。")
    content = "\n".join(lines).encode()
    version = TextVersion.load(
        store, *(store.put(source, k, content) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    q = tuple(version.excerpt(i, 2 if i == 1 else 0, i, len(t)) for i, t in enumerate(lines, 1))
    anchor = version.locate(1, "许先生").unique()
    case = Case(
        Versions("书一", "快照", 1, 1, 2, 3, 1, 5, 1),
        Concern("关系", "沈禾在不同场合怎样称呼许川？", "沈禾", "重要关系", "待辨", 1),
        "沈禾",
        4,
        (2, 3, len(lines[2])),
        anchor,
        q[:2],
        q[2:],
        "相识",
        12,
        "分支甲",
        10,
        "a" * 64,
    )
    return p, case, version


def answer(p, case):
    return p.Answer.model_validate(
        dict(
            问题=case.concern.question,
            所查范围=["M1", "M2"],
            前引=[dict(材料编号="M1", 段号=1, 引句="许先生")],
            后引=[dict(材料编号="M2", 段号=2, 引句="许兄")],
            可证结论="两种称呼随场合并存。",
            仍未定=[],
            建议="沿用",
            适用的人=case.concern.person,
            时点=case.moment,
            层次="当事人称谓",
        )
    )


def test_case_N03_send_two_separate_rounds_and_reopen_exact_citations(pair):
    p, case, v = pair
    a = answer(p, case)
    request = Request("书一", "planning", 31, "称谓核验", case.snapshot, {}, branch=case.branch)
    for mode, kwargs in (("main", {}), ("review", dict(first=a, extra=case.reserve))):
        key = RoundKey("V06", mode)
        schema = ReplySchema(key, p.Answer)
        blocks = p.blocks(case, **kwargs)
        compiled = compile_prompt(
            request,
            key,
            blocks,
            receiver=Receiver("V06", "deepseek", "cn", 0, False, False),
            purpose="review",
            moment=case.moment,
            cutoff=1,
            output_format=schema.output_format,
        )
        assert not compiled.tools
        assert [b.source for b in compiled.manifest if b.scope == "draft"] == list(
            case.initial + kwargs.get("extra", ())
        )
        message = compiled.user
        assert all(x in message for x in ("M1", "M2", "许兄", "许先生", case.concern.question))
        assert "略。" not in message
        if mode == "main":
            assert "首轮记录" not in message and case.reserve[0].quote not in message
            assert a.可证结论 not in message
            received = schema.receive(
                compiled,
                Reply(a.model_dump_json(), "stop"),
                check=lambda r: bool(p.validate(case, r)),
            )
            assert received.value == a
            assert p.validate(case, a) == (case.anchor, v.locate(2, "许兄").unique())
        else:
            assert "首轮记录" in message and a.可证结论 in message and "M3" in message
            assert case.reserve[0].quote in message
            with pytest.raises(ValueError):
                p.validate(case, a, extra=case.reserve)
            edited = a.model_copy(update=dict(所查范围=["M1", "M2", "M3"]))
            assert p.validate(case, edited, extra=case.reserve)[0] == case.anchor


def test_case_N03_missing_response_unseen_duplicate_or_swapped_evidence(pair):
    p, case, v = pair
    a = answer(p, case)
    before = a.前引[0]
    gap = a.model_copy(update=dict(后引=[], 建议="待查", 仍未定=["未见对方回应"], 可证结论="待证"))
    assert p.validate(case, gap) == (case.anchor,)
    for diff in (dict(仍未定=[]), dict(建议="纠正"), dict(可证结论="许川拒绝。")):
        with pytest.raises(ValueError):
            p.validate(case, gap.model_copy(update=diff))
    for diff in (
        dict(问题="换题"),
        dict(适用的人="别的听者"),
        dict(时点=5),
        dict(所查范围=["M2", "M1"]),
        dict(前引=[before.model_copy(update=dict(引句="略。"))]),
        dict(前引=[before.model_copy(update=dict(引句="沈禾"))]),
        dict(前引=a.后引, 后引=a.前引),
        dict(后引=[before]),
        dict(后引=[before.model_copy(update=dict(材料编号="M2"))]),
    ):
        with pytest.raises(ValueError):
            p.validate(case, a.model_copy(update=diff))
    duplicate = before.model_copy(update=dict(材料编号="M3", 段号=3, 引句="好"))
    with pytest.raises(ValueError):
        p.validate(
            case,
            a.model_copy(update=dict(所查范围=["M1", "M2", "M3"], 后引=[duplicate])),
            extra=case.reserve,
        )
    same = before.model_copy(update=dict(引句="沈禾当众"))
    assert p.validate(case, a.model_copy(update=dict(前引=[same], 后引=[before]))) == (
        v.locate(1, "沈禾当众").unique(),
        case.anchor,
    )
    with pytest.raises(ValueError):
        p.Answer.model_validate(dict(a.model_dump(), 后引=[], 意外字段="拒绝"))


def test_case_N03_unapproved_readback_and_cross_branch_do_not_compile(pair):
    p, case, v = pair
    for invalid in (
        replace(case, branch="分支乙"),
        replace(case, writer=13),
        replace(case, cutoff=(2, 2, 1)),
    ):
        with pytest.raises(ValueError):
            p.blocks(invalid)
    a = answer(p, case)
    for kwargs in (
        dict(first=a),
        dict(extra=case.reserve),
        dict(first=a, extra=case.initial),
        dict(first=a, extra=(v.excerpt(1, 0, 1, 2),)),
    ):
        with pytest.raises(ValueError):
            p.blocks(case, **kwargs)


def test_case_N03_locked_comparison_reopens_before_candidate_despite_later_number(pair, tmp_path):
    p, case, _ = pair
    store = LocalMaterialStore(tmp_path, "书一")
    source = Source(Domain.FINAL, "书一", 1, 1)
    data = "沈禾当众只叫许兄。".encode()
    v = TextVersion.load(store, *(store.put(source, k, data) for k in (Kind.ORIGINAL, Kind.TEXT)))
    old = v.locate(1, "沈禾当众只叫许兄。").unique()
    case = replace(case, initial=(case.initial[0], old))
    ans = answer(p, case)
    now = ans.前引[0]
    prior = now.model_copy(update=dict(材料编号="M2", 引句="许兄"))
    sole = ans.model_copy(update=dict(前引=[prior], 后引=[now]))
    assert p.validate(case, sole) == (v.locate(1, "许兄").unique(), case.anchor)
    assert "触发位置" in next(b.text for b in p.blocks(case) if b.slot == "边界")
    locked = replace(
        case,
        anchor=old,
        initial=(old,),
        reserve=(),
        writer=0,
        branch=None,
        parent=0,
        cutoff=(1, 1, len(old.quote)),
    )
    assert all(b.scope == "private" for b in p.blocks(locked))
    with pytest.raises(ValueError):
        p.blocks(replace(locked, initial=(old, case.initial[0])))
