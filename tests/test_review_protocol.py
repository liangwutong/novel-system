"""E03. Candidate evidence, correction replay and refusal to approve an unmet result."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from novel.core.material import Span
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.verify import extract
from tests import test_candidate_extract as pickup
from tests import test_transfer as transfer

pytestmark = pytest.mark.offline


def _quotes(packet, scope):
    """Return verbatim examples only for nonempty responsibility spans."""
    version = packet.aggregate.candidate.version
    return [
        pickup.quote(version.cite((span,)).quote, span.paragraph)
        for number in scope
        if (span := packet.coverage[number]).end > span.start
        and version.cite((span,)).quote.strip()
    ]


def reading(packet):
    return dict(覆盖=list(packet.coverage), 原句=_quotes(packet, packet.coverage), 疑点=[])


def comparison(packet, *, withdraw=None, major=False):
    decisions = []
    for issue in packet.issues:
        scope = list(issue.coverage)
        evidence = [dict(类型="依据", 编号=k) for k in issue.basis]
        if issue.changes:
            evidence.extend(dict(类型="变化", 编号=k) for k in issue.changes)
        quotes = _quotes(packet, scope)
        row = dict(
            项号=issue.id,
            范围=scope,
            原句=quotes,
            依据=evidence,
            理由="核对原段与所列逐项依据。",
            待查处=[],
            失效前提=[],
        )
        if issue.kind == "变化" and withdraw in issue.changes:
            tail = packet.changes[withdraw].source.spans[-1]
            which = next(
                k
                for k in scope
                if packet.coverage[k].paragraph == tail.paragraph
                and packet.coverage[k].start < tail.end <= packet.coverage[k].end
            )
            row.update(
                判定="更正记录",
                操作="撤销",
                变化序号=withdraw,
                责任段=which,
                应改处="只写了伸手，收件未经证实。",
                更正后=[],
            )
        elif issue.missing:
            row.update(
                判定="返修正文",
                原句=[],
                已查范围=scope,
                最小范围=[scope[-1]],
                欠缺条件="未见交接完成。",
                通过条件="由沈禾亲手将原账册交到许川手里，许川确已接收。",
            )
        else:
            row.update(判定="通过", 阅读疑点="无")
        decisions.append(row)
    return dict(覆盖=list(packet.coverage), 逐项裁定=decisions, 重大首次披露=major)


@pytest.fixture
def case(tmp_path):
    from novel.memory import transfer as t
    from novel.verify.review import judgment as j
    from novel.verify.review import protocol as p

    left = "许川伸手去接沈禾手里的原账册。"
    right = "沈禾没有松手。"
    chapter = transfer.page(
        tmp_path,
        t,
        [transfer.item(left), transfer.action(right, "沈禾", "原账册", "停住", "未交付")],
    )
    spans = (Span(1, 0, len(left)), Span(2, 0, len(right)))
    candidate = SimpleNamespace(
        writer=1, branch="甲", revision=1, text=left + "\n" + right, version=chapter.version
    )
    agg = extract.Aggregate(candidate, spans, chapter.changes, (), (), "a" * 64)
    assert len(agg.changes) == 2

    def issue(n, kind, scope, changes=(), missing=False):
        return SimpleNamespace(
            id=n,
            kind=kind,
            coverage=scope,
            basis=(n,),
            changes=changes,
            premises=(1,) if n == 1 else (),
            missing=missing,
            required=True,
            locked=False,
        )

    packet = SimpleNamespace(
        aggregate=agg,
        coverage={1: spans[0], 2: spans[1]},
        sources={"本稿": {1: left, 2: right}, "委托1": {3: "原账册须亲手交给许川。"}},
        changes=dict(enumerate(agg.changes, 1)),
        issues=(
            issue(1, "变化", (1,), (1,)),
            issue(2, "变化", (2,), (2,)),
            issue(3, "交接", (1, 2), missing=True),
        ),
        basis={1: "伸手", 2: "未交", 3: "须收原件"},
        premises={1: "接过后离去"},
        mode="compare",
    )
    return p, j, packet


def test_case_E03_independent_only_visible_verbatim_evidence(case):
    p, j, packet = case
    packet.mode = "independent"
    packet.issues = ()
    packet.basis = packet.premises = packet.changes = {}
    assert ReplySchema(RoundKey("V02", "independent"), p.Reading).output_format
    raw = reading(packet)
    raw["疑点"] = [dict(问题="确实交付了吗？", 引句=[raw["原句"][0]])]
    assert j.assess(packet, p.Reading.model_validate(raw)) is None
    with pytest.raises(ValueError):
        p.Reading.model_validate(dict(raw, 逐项裁定=[]))
    for damage in (
        dict(材料别号="委托1"),
        dict(段号=2),
        dict(引句="原账册已收到。"),
        dict(引句=" "),
    ):
        copy = deepcopy(raw)
        copy["疑点"][0]["引句"][0].update(damage)
        with pytest.raises(ValueError):
            j.assess(packet, p.Reading.model_validate(copy))


def test_case_E03_future_risk_needs_actual_evidence_and_its_own_number(case):
    from novel.planning.chapter.protocol import Later
    from novel.verify.review.checklist import agenda

    p, j, packet = case
    later = [
        Later(待写项="查渡船去向", 失效前提="无", 影响="决定走水路还是陆路"),
        Later(待写项="沈禾带原件离开", 失效前提="若许川接走原件", 影响="沈禾须取回原件"),
        Later(待写项="许川首次尝试接账", 失效前提="若许川已伸手去接", 影响="不得再写成首次"),
    ]
    proposal = SimpleNamespace(
        当章作用="交账", 场次与候选材料编号=[], 可选行动=[], 必要结果及依据=[], 后续保留事项=later
    )
    book = SimpleNamespace(proposal=SimpleNamespace(要求落实表=[]))
    position = SimpleNamespace(
        volume=SimpleNamespace(book=book), requirements=(), bans=(), preparations=()
    )
    plan = SimpleNamespace(proposal=proposal, position=position, chapter=1, start="沈禾持有原件")
    packet.issues, packet.basis, packet.premises = agenda(
        packet.aggregate,
        plan,
        SimpleNamespace(unresolved=()),
        {},
        {},
        None,
        (),
        "交账",
        selected={},
    )
    plain, possible, occurred = [x for x in packet.issues if x.kind == "前提"]
    assert plain.text == "核后文依赖是否受本稿影响。"
    for n, issue in enumerate((plain, possible, occurred), 1):
        assert issue.premises == (n,) and later[n - 1].失效前提 in packet.premises[n]
    assert possible.text == occurred.text
    assert "未来风险" in possible.text and "实发的本稿原句" in possible.text

    raw = comparison(packet)
    rows = raw["逐项裁定"]
    rows[possible.id - 1].update(理由="沈禾没有松手，原件尚未交出。")
    observed = rows[occurred.id - 1]
    observed.update(理由="许川已伸手去接，首次尝试已经发生。", 失效前提=[3])
    assert j.assess(packet, p.Comparison.model_validate(raw)) is None
    observed.update(失效前提=[2])
    with pytest.raises(ValueError, match="unknown_premise"):
        j.assess(packet, p.Comparison.model_validate(raw))
    observed.update(失效前提=[3], 原句=[pickup.quote("许川接走了原件。", 1)])
    with pytest.raises(ValueError, match="unresolved_quote"):
        j.assess(packet, p.Comparison.model_validate(raw))


def test_case_E03_order_scope_support_and_missing_handover(case):
    p, j, packet = case
    assert ReplySchema(RoundKey("V02", "compare"), p.Comparison).output_format
    raw = comparison(packet, major=True)

    def check(value):
        return j.assess(packet, p.Comparison.model_validate(value))

    assert check(raw) is None
    for damage in (
        dict(覆盖=[1]),
        dict(覆盖=[2, 1]),
        dict(覆盖=[1, 1, 2]),
        dict(逐项裁定=raw["逐项裁定"][:-1]),
    ):
        with pytest.raises(ValueError):
            check(dict(raw, **damage))
    for damage in (
        dict(项号=2),
        dict(项号=True),
        dict(范围=[2]),
        dict(原句=[]),
        dict(失效前提=[2]),
        dict(依据=[dict(类型="依据", 编号=1)]),
        dict(依据=[dict(类型="变化", 编号=2)]),
        dict(依据=[dict(类型="依据", 编号=99)]),
        dict(阅读疑点="文风"),
        dict(待查处=[dict(对象="书", 缺哪一步="交出")]),
    ):
        copy = deepcopy(raw)
        copy["逐项裁定"][0].update(damage)
        with pytest.raises(ValueError):
            check(copy)
    for damage in (dict(已查范围=[1]), dict(最小范围=[3]), dict(通过条件=" "), dict(最小范围=[])):
        copy = deepcopy(raw)
        copy["逐项裁定"][-1].update(damage)
        with pytest.raises(ValueError):
            check(copy)
    bad = deepcopy(raw)
    first = bad["逐项裁定"][0]
    last = bad["逐项裁定"][-1]
    bad["逐项裁定"][-1] = dict(first, 项号=3, 范围=[1, 2], 依据=last["依据"])
    with pytest.raises(ValueError):
        check(bad)
    first = raw["逐项裁定"][0]
    first["失效前提"] = [1]
    first["阅读疑点"] = "语气"
    extra = dict(first, 项号=4, 失效前提=[], 阅读疑点="指代")
    raw["逐项裁定"].append(extra)
    assert check(raw) is None
    crossed = deepcopy(raw)
    crossed["逐项裁定"][0]["原句"] = _quotes(packet, [2])
    with pytest.raises(ValueError, match="outside_responsibility"):
        check(crossed)
    extra["项号"] = 5
    with pytest.raises(ValueError):
        check(raw)


def test_case_E03_only_a_checked_omission_may_lack_a_repair_quote(case):
    p, j, packet = case
    raw = comparison(packet)
    repair = raw["逐项裁定"][-1]

    def assess():
        j.assess(packet, p.Comparison.model_validate(raw))

    assert repair["原句"] == [] and repair["最小范围"] == [2]
    assess()
    packet.issues[-1].missing = False
    with pytest.raises(ValueError, match="missing_quote"):
        assess()
    repair["原句"] = _quotes(packet, [2])
    assess()
    for outside in ([1], [1, 2]):
        repair["原句"] = _quotes(packet, outside)
        with pytest.raises(ValueError, match="outside_responsibility"):
            assess()
    repair["最小范围"] = [1, 2]
    assess()
    raw["逐项裁定"].append(dict(repair, 项号=4, 原句=[]))
    with pytest.raises(ValueError, match="missing_quote"):
        assess()


def test_case_E03_lookup_and_no_locked_deadline_on_first_chapter(case):
    p, j, packet = case
    raw = comparison(packet)
    old = raw["逐项裁定"].pop()
    base = {k: old[k] for k in ("项号", "范围", "依据", "理由", "失效前提")}
    user = dict(材料别号="委托1", 段号=3, 引句="原账册须亲手交给许川。")
    base["依据"].append(dict(类型="引句", **user))
    lookup = dict(
        base,
        判定="补查证据",
        原句=_quotes(packet, [1]),
        待查处=[dict(对象="许川", 缺哪一步="是否接收原件")],
    )
    raw["逐项裁定"].append(lookup)
    assert j.assess(packet, p.Comparison.model_validate(raw)) is None
    lookup["依据"][-1]["段号"] = 2
    with pytest.raises(ValueError):
        j.assess(packet, p.Comparison.model_validate(raw))
    lookup["依据"][-1]["段号"] = 3
    lookup["待查处"] = []
    with pytest.raises(ValueError):
        j.assess(packet, p.Comparison.model_validate(raw))
    raw["逐项裁定"][-1] = dict(
        base,
        判定="已锁硬期限无法补救",
        原句=[],
        待查处=[],
        用户原话=[user],
        锁定位置=1,
        查全范围=[1, 2],
    )
    value = p.Comparison.model_validate(raw)
    with pytest.raises(ValueError):
        j.assess(packet, value)


def test_case_E03_corrections_reverify_complete_v01_and_preserve_other_keys(case):
    p, j, packet = case
    raw = comparison(packet, withdraw=1)
    fix = raw["逐项裁定"][0]

    def replay():
        result = p.Comparison.model_validate(raw)
        j.assess(packet, result)
        return j.corrected(packet, result)

    assert replay() == (packet.changes[2],)
    fix.update(
        操作="替换",
        更正后=[transfer.action(packet.sources["本稿"][1], "许川", "原账册", "伸手", "未接收")],
    )
    changed, kept = replay()
    assert (
        changed.key == packet.changes[1].key
        and changed.item.种类 == "行动"
        and kept == packet.changes[2]
    )
    for damage in (
        dict(变化序号=2),
        dict(责任段=2),
        dict(更正后=[]),
        dict(更正后=[packet.changes[1].item.model_dump()]),
    ):
        wrong = deepcopy(raw)
        wrong["逐项裁定"][0].update(damage)
        with pytest.raises(ValueError):
            j.corrected(packet, p.Comparison.model_validate(wrong))
    fix["更正后"][0]["引句"] = [pickup.quote("不存在")]
    with pytest.raises(ValueError):
        replay()
    raw = comparison(packet)
    extra = dict(
        raw["逐项裁定"][1],
        项号=4,
        判定="更正记录",
        操作="增补",
        变化序号=0,
        责任段=2,
        应改处="补第二段收手。",
        更正后=[transfer.action(packet.sources["本稿"][2], "沈禾", "原账册", "停顿", "犹豫")],
    )
    extra["更正后"][0]["引句"] = [pickup.quote(packet.sources["本稿"][2], 2)]
    extra.pop("阅读疑点")
    raw["逐项裁定"].append(extra)
    assert len({r.key for r in replay()}) == 3
    extra["更正后"] = [packet.changes[2].item.model_dump()]
    with pytest.raises(ValueError):
        replay()
    old = raw["逐项裁定"][1]
    old.pop("阅读疑点")
    old.update(判定="更正记录", 操作="撤销", 变化序号=2, 责任段=2, 应改处="去除误提", 更正后=[])
    with pytest.raises(ValueError, match="duplicate_change"):
        replay()
    # Claiming receipt at a negated outcome must still pass through the V01 doubt filter.
    raw["逐项裁定"].pop()
    change = transfer.item(packet.sources["本稿"][2])
    change["引句"] = [pickup.quote(packet.sources["本稿"][2], 2)]
    old.update(操作="替换", 更正后=[change])
    with pytest.raises(ValueError, match="unverified_correction"):
        replay()


def test_case_E03_introduction_requires_the_verified_change_and_full_quotation(case):
    p, j, packet = case
    item = dict(类型="登场", 编号=1, 首次变化号=1, 原称="原账册", 类别="物件", 角色="对象")
    raw = comparison(packet)
    legacy = p.Comparison.model_validate(raw)
    assert not list(p.introductions(legacy))
    first = raw["逐项裁定"][0]
    first["依据"].append(item)
    value = p.Comparison.model_validate(raw)
    j.assess(packet, value)
    assert [x.model_dump() for x in p.introductions(value)] == [item]
    assert list(p.introductions(value.逐项裁定[0])) == list(p.introductions(value))
    for change in (
        dict(编号=2),
        dict(编号=999),
        dict(原称="账册"),
        dict(角色="主体"),
        dict(类别="地点"),
        dict(类别="人物"),
        dict(原称="许川", 角色="交出方", 类别="人物"),
    ):
        bad = deepcopy(raw)
        bad["逐项裁定"][0]["依据"][-1].update(change)
        with pytest.raises(ValueError):
            j.assess(packet, p.Comparison.model_validate(bad))
    for basis in ([first["依据"][0], item], [first["依据"][1], item]):
        bad = deepcopy(raw)
        bad["逐项裁定"][0]["依据"] = basis
        with pytest.raises(ValueError):
            j.assess(packet, p.Comparison.model_validate(bad))
    bad = deepcopy(raw)
    bad["逐项裁定"][0]["原句"] = [pickup.quote("原账册。")]
    with pytest.raises(ValueError):
        j.assess(packet, p.Comparison.model_validate(bad))
    bad = comparison(packet, withdraw=1)
    bad["逐项裁定"][0]["依据"].append(item)
    with pytest.raises(ValueError):
        j.assess(packet, p.Comparison.model_validate(bad))
    packet.issues[0].kind = "争议"
    with pytest.raises(ValueError):
        j.assess(packet, value)


def _one_change(packet, tmp_path, line, change):
    from novel.memory import transfer as t

    chapter = transfer.page(tmp_path, t, [change], book="山路")
    candidate = SimpleNamespace(version=chapter.version, text=line)
    span = Span(1, 0, len(line))
    packet.coverage = {1: span}
    packet.sources = {"本稿": {1: line}}
    packet.aggregate = extract.Aggregate(candidate, (span,), chapter.changes, (), (), "a" * 64)
    packet.changes = {1: chapter.changes[0]}
    packet.issues = packet.issues[:1]


@pytest.mark.parametrize("who", ["邱桥", "他", "待辨", "沈禾"])
def test_case_E03_introduction_requires_a_single_named_mention(case, tmp_path, who):
    p, j, packet = case
    line = f"沈禾作保，{who}把石印交到青石坊手里。"
    change = transfer.item(line, name="石印", giver=who, recipient="青石坊")
    change["附项"]["存放处"] = "待证"
    _one_change(packet, tmp_path, line, change)
    raw = comparison(packet)
    raw["逐项裁定"][0]["依据"].extend(
        [
            dict(类型="登场", 编号=1, 首次变化号=1, 原称=who, 类别="人物", 角色="交出方"),
            dict(类型="登场", 编号=1, 首次变化号=1, 原称="青石坊", 类别="势力", 角色="接收方"),
        ]
    )
    value = p.Comparison.model_validate(raw)
    if who == "邱桥":
        j.assess(packet, value)
        assert [x.原称 for x in p.introductions(value)] == [who, "青石坊"]
    else:
        with pytest.raises(ValueError):
            j.assess(packet, value)


def test_case_E03_introduction_first_possession_needs_object_and_actor(case, tmp_path):
    p, j, packet = case
    line = "邱桥在罗岭雕成一方石印，随手收进怀里。"
    change = transfer.action(line, "邱桥", "石印", "取得", "已持有", "已持有")
    change["前态"] = "新制"
    change["附项"]["地点"] = "罗岭"
    _one_change(packet, tmp_path, line, change)
    raw = comparison(packet)
    basis = raw["逐项裁定"][0]["依据"]
    basis.extend(
        [
            dict(类型="登场", 编号=1, 首次变化号=1, 原称="邱桥", 类别="人物", 角色="主体"),
            dict(类型="登场", 编号=1, 首次变化号=1, 原称="石印", 类别="物件", 角色="对象"),
            dict(类型="登场", 编号=1, 首次变化号=1, 原称="罗岭", 类别="地点", 角色="地点"),
        ]
    )
    j.assess(packet, p.Comparison.model_validate(raw))
    for i, kind in ((-3, "势力"), (-2, "人物"), (-1, "物件")):
        bad = deepcopy(raw)
        bad["逐项裁定"][0]["依据"][i]["类别"] = kind
        with pytest.raises(ValueError):
            j.assess(packet, p.Comparison.model_validate(bad))


def test_case_E03_introduction_requires_same_confirmed_origin(case):
    p, j, packet = case
    first = dict(类型="登场", 编号=1, 首次变化号=1, 原称="沈禾", 类别="人物", 角色="交出方")
    later = dict(first, 编号=2, 角色="主体")

    def validate(a, b, *, withdraw=None):
        raw = comparison(packet, withdraw=withdraw)
        if a:
            raw["逐项裁定"][0]["依据"].append(a)
        raw["逐项裁定"][1]["依据"].append(b)
        j.assess(packet, p.Comparison.model_validate(raw))

    validate(first, later)
    validate(first, dict(later, 首次变化号=2))
    missing = later.copy()
    del missing["首次变化号"]
    with pytest.raises(ValueError, match="首次变化号"):
        validate(first, missing)
    with pytest.raises(ValueError, match="wrong_first_introduction"):
        validate(None, later, withdraw=1)
    for earlier, following in (
        (None, later),
        (dict(first, 原称="许川", 角色="接收方"), later),
        (first, dict(later, 类别="势力")),
        (dict(first, 首次变化号=2), dict(later, 首次变化号=2)),
        (first, dict(later, 首次变化号=99)),
    ):
        with pytest.raises(ValueError, match="wrong_first_introduction"):
            validate(earlier, following)


def test_case_E03_short_receipt_correction_cannot_hide_a_denial(tmp_path):
    from novel.memory import transfer as custody
    from novel.verify.review import judgment, protocol

    offer = "沈禾把原账册递给许川"
    line = offer + "，许川却未接过。"
    page = transfer.page(tmp_path, custody, [transfer.item(line, after="已交出")])
    candidate = SimpleNamespace(writer=1, branch="甲", revision=1, text=line, version=page.version)
    spans = (Span(1, 0, len(line)),)
    agg = extract.Aggregate(candidate, spans, page.changes, (), (), "b" * 64)
    issue = SimpleNamespace(
        id=1, kind="变化", coverage=(1,), basis=(1,), changes=(1,), premises=(), missing=False
    )
    packet = SimpleNamespace(
        aggregate=agg,
        coverage={1: spans[0]},
        sources={"本稿": {1: line}},
        changes={1: agg.changes[0]},
        issues=(issue,),
        basis={1: "交出"},
        premises={},
        mode="compare",
    )
    raw = comparison(packet, withdraw=1)
    raw["逐项裁定"][0].update(操作="替换", 更正后=[transfer.item(offer)])
    with pytest.raises(ValueError, match="unverified_correction"):
        judgment.corrected(packet, protocol.Comparison.model_validate(raw))
