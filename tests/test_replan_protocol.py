"""F01. Conditions using the same person are still separate, versioned obligations."""

from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, Request, Source, TextVersion, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import Reply, ReplySchema
from novel.planning.actions import Action
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.storage.material import LocalMaterialStore
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def _ranges(spans):
    return [dict(章号=i, 起段=a, 止段=z) for i, a, z in spans]


def answer(case, changes=None):
    """One replay answer from signed input positions, without consulting the validator."""
    rows = []
    for line in case.lines:
        citations = []
        for q in line.proof:
            n, whole = next(
                (n, m)
                for n, m in enumerate(case.initial, 1)
                if q.source == m.source and q.spans[0].paragraph == m.spans[0].paragraph
            )
            citations.append(
                dict(
                    材料编号=f"M{n}",
                    章号=q.source.local_id,
                    段号=q.spans[0].paragraph,
                    引句=q.quote if whole.quote.count(q.quote) == 1 else whole.quote,
                )
            )
        op = dict(目的="履行约定", 所守要求=list(line.requirements), 影响="后续仍查当事人是否在场")
        new = (changes or {}).get(line.key)
        if new is not None:
            op.update(类型="替换", 新行动=new.model_dump() if isinstance(new, Action) else new)
        elif line.status == "前提失效":
            op.update(类型="复核", 复核项="另查取得凭据的办法")
        elif line.status in ("定稿冲突", "记忆误读"):
            op.update(类型="更正", 更正处="核对原见证人")
        elif line.status == "待证":
            op.update(类型="待查", 已查=_ranges(line.searched), 待查=_ranges(line.missing))
        elif line.status == "已锁硬期限无法兑现":
            q = next(q for i, _, _, q in case.mandates if i in line.requirements)
            op.update(类型="停止", 原话=q.quote, 锁定范围=_ranges(line.searched))
        else:
            op.update(类型="保留")
        rows.append(
            dict(
                待写项=line.number,
                原版=line.version,
                前提=list(line.reasons),
                判定=line.status,
                章段与引句=citations,
                处置=op,
            )
        )
    return dict(逐项核对=rows, 下一章能否依原案开始="否", 理由="尚未核清下一步行动的前提。")


@pytest.fixture
def plan(tmp_path):
    from novel.planning.replan import protocol as p
    from novel.planning.replan.model import Case, Line

    store = LocalMaterialStore(tmp_path, "本书")

    def source(domain, *lines):
        src = Source(domain, "本书", 1, 1)
        b = "\n".join(lines).encode()
        return TextVersion.load(store, *(store.put(src, k, b) for k in (Kind.ORIGINAL, Kind.TEXT)))

    lines = (
        "许川说：“我不入船行，这一趟倒可以给你作证。”",
        "门外有人连叫两声，许哥，许哥。",
        "许川已在名册上按过手印。",
    )
    chapter = source(Domain.FINAL, *lines)
    saved = tuple(chapter.excerpt(n, 0, n, len(t)) for n, t in enumerate(lines, 1))
    instruction = "沈禾须亲自查账。"
    mandate = source(Domain.COMMISSION, instruction).excerpt(1, 0, 1, len(instruction))
    action = Action.model_validate(step("查账"))
    row = Line(
        7,
        2,
        action,
        3,
        ("须入船行",),
        "前提失效",
        (chapter.locate(1, "我不入船行").unique(),),
        (3,),
        ((8, 2),),
        True,
    )
    kept = replace(
        row,
        version=8,
        editable=False,
        reasons=("只需临时作证",),
        status="仍可用",
        proof=(chapter.locate(1, "这一趟倒可以给你作证").unique(),),
        neighbors=((7, 2),),
    )
    case = Case(
        Versions("本书", "锁后", 1, 1, 2, 3, 1, 5, 1),
        "26",
        33,
        (row, kept),
        ((3, 1, 3, mandate),),
        saved[:1],
        saved[1:],
    )
    new = action.model_dump()
    new["行动"]["描述"] = "改在公证处出示账本，仍由沈禾亲查"
    return p, case, new


def test_case_N10_distinct_commitments_per_version_and_authorized_reread(plan):
    p, c, new = plan
    key = RoundKey("F01")
    schema = ReplySchema(key, p.Answer)
    a = p.Answer.model_validate(answer(c, {(7, 2): new}))
    for extra in ((), c.reserve):
        compiled = compile_prompt(
            Request("本书", "planning", 34, "重排", c.snapshot, {}, parent=c.root),
            key,
            p.blocks(c, extra),
            receiver=Receiver("F01", "deepseek", "cn", 0, False, False),
            purpose="planning",
            moment=0,
            cutoff=1,
            output_format=schema.output_format,
        )
        assert not compiled.tools
        assert all(t in compiled.user for t in ("M1", "须入船行", "临时作证", "须亲自", "查账"))
        assert (c.reserve[0].quote in compiled.user) == bool(extra)
        assert all(b.scope == "private" for b in compiled.manifest if b.slot == "原句")
        result = schema.receive(
            compiled,
            Reply(a.model_dump_json(), "stop"),
            check=lambda r, extra=extra: bool(p.validate(c, r, extra)),
        )
        assert result.value == a
        assert p.validate(c, a, extra) == (*c.lines[0].proof, *c.lines[1].proof)
    response = a.model_dump()
    refs = response["逐项核对"][0]["章段与引句"]
    refs.append(dict(材料编号="M2", 章号=1, 段号=2, 引句="门外有人"))
    with pytest.raises(ValueError):
        p.validate(c, p.Answer.model_validate(response))
    assert p.validate(c, p.Answer.model_validate(response), c.reserve)[1].quote == "门外有人"
    refs[-1]["引句"] = "许哥"
    with pytest.raises(ValueError):
        p.validate(c, p.Answer.model_validate(response), c.reserve)


def test_case_N10_reject_wrong_authority_stale_evidence_and_omissions(plan):
    p, c, new = plan
    ok = answer(c, {(7, 2): new})

    def reject(body):
        with pytest.raises(ValueError):
            p.validate(c, p.Answer.model_validate(body))

    for field, value in [
        ("执行者", ["实体2"]),
        ("对象", []),
        ("最迟核对处", "第5章"),
        ("依据", ["拟议"]),
        ("行动", dict(简称="另起", 描述="取得账册")),
        ("可改范围", dict(new["可改范围"], 执行者=True)),
        ("预期结果", [dict(new["预期结果"][0], 受众=[])]),
    ]:
        reject(answer(c, {(7, 2): dict(new, **{field: value})}))
    reject(answer(c, {(8, 2): new}))
    rows = ok["逐项核对"]
    reject(dict(ok, 逐项核对=rows[:1]))
    reject(dict(ok, 逐项核对=[rows[0], rows[0]]))
    for update in (
        dict(原版=9),
        dict(前提=rows[1]["前提"]),
        dict(判定="仍可用"),
        dict(章段与引句=rows[1]["章段与引句"]),
        dict(章段与引句=[]),
        dict(处置=dict(rows[0]["处置"], 所守要求=[])),
    ):
        reject(dict(ok, 逐项核对=[dict(rows[0], **update), rows[1]]))
    for diff in (dict(材料编号="M2"), dict(段号=2), dict(章号=2), dict(引句="入船行")):
        body = deepcopy(ok)
        body["逐项核对"][0]["章段与引句"][0].update(diff)
        reject(body)
    wrong = replace(c.initial[0], source=Source(Domain.FINAL, "旁书", 1, 1))
    with pytest.raises(ValueError):
        p.blocks(replace(c, initial=(wrong,)))


def test_case_N10_missing_conflict_readonly_and_missed_deadline(plan):
    p, c, new = plan
    a, b = c.lines

    def single(status, **values):
        row = replace(b, status=status, **values)
        return replace(c, lines=(row,))

    for case in (
        single("未到期", proof=()),
        single("记忆误读"),
        single("前提失效"),
        single("待证", proof=(), searched=((1, 1, 1),), missing=((1, 2, 2),)),
        single("定稿冲突", proof=(*a.proof, *b.proof)),
        replace(
            single("已锁硬期限无法兑现", proof=(), deadline=1, searched=((1, 1, 2),)),
            mandates=((3, 1, 1, c.mandates[0][3]),),
        ),
    ):
        msg = answer(case)
        p.validate(case, p.Answer.model_validate(msg))
        with pytest.raises(ValueError):
            p.validate(case, p.Answer.model_validate(answer(case, {b.key: new})))
        item = msg["逐项核对"][0]
        if item["判定"] == "待证":
            item["处置"]["待查"] = []
        elif item["判定"] == "定稿冲突":
            item["章段与引句"].pop()
        elif item["判定"] == "已锁硬期限无法兑现":
            item["处置"]["锁定范围"][0]["止段"] = 1
        else:
            continue
        with pytest.raises(ValueError):
            p.validate(case, p.Answer.model_validate(msg))


def test_case_N10_withdrawal_needs_explicit_permission_and_impact(plan):
    p, c, _ = plan
    row = replace(c.lines[0], requirements=(), cancelled_allowed=True)
    case = replace(c, lines=(row,))
    msg = answer(case)
    op = msg["逐项核对"][0]["处置"]
    op.pop("复核项")
    op.update(类型="撤销", 撤销理由="原为附带行动")
    a = p.Answer.model_validate(msg)
    p.validate(case, a)
    with pytest.raises(ValueError):
        p.validate(replace(case, lines=(replace(row, cancelled_allowed=False),)), a)
    op["影响"] = " "
    with pytest.raises(ValueError):
        p.Answer.model_validate(msg)


def test_case_N10_new_doubt_is_not_an_edit_or_permission_to_continue(plan):
    p, c, new = plan
    line = replace(c.lines[0], event_ids=(11,))
    case = replace(c, lines=(line,))
    msg = answer(case)
    item = msg["逐项核对"][0]
    item["判定"] = "记忆误读"
    op = item["处置"]
    op.pop("复核项")
    op.update(类型="更正", 更正处="只拒绝加入船行，是否当成了拒绝作证？")
    a = p.Answer.model_validate(msg)
    assert p.validate(case, a) == line.proof
    (d,) = p.referrals(case, a)
    assert (d.reason, d.events, d.ranges, d.question) == ("误认", (11,), ((1, 1, 1),), op["更正处"])
    with pytest.raises(ValueError):
        p.validate(case, p.Answer.model_validate(dict(msg, 下一章能否依原案开始="是")))
    item["处置"] = answer(case, {line.key: new})["逐项核对"][0]["处置"]
    with pytest.raises(ValueError):
        p.validate(case, p.Answer.model_validate(msg))


def test_case_N10_conflict_needs_distinct_positions_and_verified_event_pair(plan):
    p, c, _ = plan
    a, b = c.lines
    pair = replace(a, proof=a.proof + b.proof, event_ids=(11, 12))
    case = replace(c, lines=(pair,))
    message = answer(replace(c, lines=(replace(pair, status="定稿冲突"),)))
    value = p.Answer.model_validate(message)
    (d,) = p.referrals(case, value)
    assert (d.reason, d.events, d.ranges) == ("冲突", (11, 12), ((1, 1, 1),))
    for ids in ((), (11, 11), (11, 0)):
        pending = replace(case, lines=(replace(pair, event_ids=ids),))
        assert p.referrals(pending, value) == ()
    marks = message["逐项核对"][0]["章段与引句"]
    marks[0]["引句"] = c.initial[0].quote
    with pytest.raises(ValueError):
        p.validate(case, p.Answer.model_validate(message))
    marks[1] = dict(材料编号="M2", 章号=1, 段号=2, 引句="门外有人")
    assert p.referrals(case, p.Answer.model_validate(message), c.reserve) == ()


def test_case_N10_unsent_gap_between_events_keeps_conflict_pending(plan):

    p, c, _ = plan
    first = c.initial[0]
    second, third = c.reserve
    row = replace(c.lines[0], proof=(*c.lines[0].proof, third), event_ids=(11, 12))
    scope = replace(c, lines=(row,), initial=(first, third), reserve=(second,))
    value = p.Answer.model_validate(
        answer(replace(scope, lines=(replace(row, status="定稿冲突"),)))
    )
    assert p.referrals(scope, value) == ()
    (d,) = p.referrals(scope, value, scope.reserve)
    assert d.ranges == ((1, 1, 3),)
