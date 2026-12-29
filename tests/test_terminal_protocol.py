"""E07. Independently challenge F04 against real V01 citations and E02 handoffs."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from novel.core.material import Span
from novel.gateway.schema import ReplySchema
from novel.memory import transfer
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.verify import extract
from tests import test_transfer as data
from tests.test_planning_book import QUOTE, plan

pytestmark = pytest.mark.offline
DONE = "许川从沈禾手里接过原账册。"


def answer(packet, status="passed", *, area=None):
    """Synthetic replies for the single-chapter delivery case. No authorization is implied."""
    scope = list(area or [next(i for i, s in packet.coverage.items() if s.start < s.end)])
    doc = packet.aggregate.candidate
    pending = status != "passed"
    quotes = []
    if status != "evidence":
        for i in scope if status == "revision" else packet.coverage:
            s = packet.coverage[i]
            if s.end > s.start:
                quotes.append(
                    dict(
                        章号=doc.chapter,
                        材料别号="本稿",
                        段号=s.paragraph,
                        引句=doc.version.cite((s,)).quote,
                    )
                )

    def row(n, pairs):
        acts = []
        used = [event for c in packet.credits if c.duty == n for event in c.events]
        changes = [i for i, row in packet.changes.items() if row in used] or list(packet.changes)
        if status != "evidence":
            for key, (a, r) in pairs:
                for obj in r.对象 or ["无"]:
                    acts.append(
                        dict(
                            责任号=key,
                            执行者=a.执行者,
                            对象=obj,
                            接收者=r.受众,
                            时点="本场当时",
                            动作="接过" if not pending else quotes[0]["引句"],
                            变化序号=[] if pending else changes,
                            证句号=list(range(1, len(quotes) + 1)),
                            成立方式="尚未完成" if pending else "本人实际完成",
                        )
                    )
        return dict(
            支撑章段与引句=quotes,
            谁做了什么=acts,
            产生什么后果="待证" if pending else "许川已接收原账册。",
            仍缺哪一步="核实当面交付。" if pending else "无",
        )

    rows = [
        dict(
            row(n, zip(req.keys, req.actions, strict=True)),
            要求号=n,
            指定结果及期限=dict(委托=list(req.quotes), 起章=req.window[0], 止章=req.window[1]),
        )
        for n, req in packet.requirements.items()
    ]
    own = [dict(row(None, [(key, pair)]), 责任号=key) for key, pair in packet.own.items()]
    payload = dict(逐项=rows, 自拟结果=own, 可留疑问=[])
    options = dict(
        passed=dict(决定="可提交", 处置="无"),
        evidence=dict(决定="补证", 处置="核实许川实际接收。", 待核范围=scope),
        revision=dict(
            决定="定点修订",
            处置="补现场交付。",
            最小范围=scope,
            通过条件="由沈禾亲手交给许川，许川收到。",
        ),
        replan=dict(
            决定="退回收束",
            处置="先让双方到场。",
            前置行动="双方到场",
            后续责任=next((a["责任号"] for v in rows + own for a in v["谁做了什么"]), "无"),
        ),
        blocked=dict(
            决定="已锁要求无法兑现",
            处置="核对已锁截止位置。",
            用户原话=QUOTE,
            锁定位置=1,
            违约证据=quotes,
        ),
    )
    return payload | options[status]


def _packet(tmp_path, line=DONE, **params):
    from novel.planning.actions import Action

    a = Action.model_validate(plan()["分卷草案"][0]["关键行动"][0])
    giver, obj, recipient = a.执行者[0], a.对象[0], a.预期结果[0].受众[0]
    basis = transfer.Basis(
        "舟",
        {
            "沈禾": (giver,),
            "原账册": (obj,),
            "许川": (recipient,),
            "船夫": ("船夫",),
            "账册副本": ("另物",),
        },
        (transfer.Asset(obj, "原件"),),
        (transfer.Interest(obj, "持有", giver),),
        (transfer.Duty(3, obj, "原件", giver, recipient, due=1),),
    )
    chapter = data.page(
        tmp_path,
        transfer,
        [data.item(line, **params), data.action("渡船开了。", "许川", "船", "开船", "离开")],
    )
    view = transfer.project(basis, provisional=chapter, branch="甲")
    text = line + "\n渡船开了。"
    doc = SimpleNamespace(version=chapter.version, text=text, chapter=1)
    agg = extract.Aggregate(
        doc, (Span(1, 0, len(line)), Span(2, 0, 5)), chapter.changes, (), (), "a" * 64
    )
    req = SimpleNamespace(
        id=3,
        quotes=("委托1",),
        keys=("行动1结果1",),
        duties=("交账｜许川收到原账册",),
        record=SimpleNamespace(kind="未来硬要求", chapter=1, day=None),
        window=(1, 1),
        actions=((a, a.预期结果[0]),),
    )
    return SimpleNamespace(
        aggregate=agg,
        coverage=dict(enumerate(agg.coverage, 1)),
        requirements={3: req},
        own={},
        moment=1,
        changes=dict(enumerate(agg.changes, 1)),
        credits=tuple(view.credits),
        basis=basis,
        obligations=view.obligations,
        balances={3: view.balance(3)},
        permit=SimpleNamespace(chapter=1, requirements=(3,)),
        origins={"委托1": SimpleNamespace(quote=QUOTE)},
        sources={"本稿": {1: line, 2: "渡船开了。"}},
    )


def _assess(packet, data):
    from novel.verify.ending import judgment, protocol

    return judgment.assess(packet, protocol.parse(canonical(data)))


@pytest.mark.parametrize(
    ("line", "details"),
    [
        ("沈禾正准备把原账册交给许川。", {}),
        ("许川从代交的船夫手里接过原账册。", {"giver": "船夫"}),
        ("许川从沈禾手里接过账册副本。", {"name": "账册副本"}),
        ("许川伸手去接沈禾手里的原账册。", {}),
    ],
)
def test_case_E07_terminal_refuses_unearned_delivery_even_on_a_claimed_pass(
    tmp_path, line, details
):
    packet = _packet(tmp_path, line, **details)
    assert _assess(packet, answer(packet, "revision")) == "revision"
    with pytest.raises(ValueError):
        _assess(packet, answer(packet))


def test_case_E07_terminal_only_actual_result_and_exact_scope_can_be_approved(tmp_path):
    from novel.verify.ending import protocol

    packet = _packet(tmp_path)
    assert ReplySchema(RoundKey("F04"), protocol.CASES).output_format
    raw = answer(packet)
    assert _assess(packet, raw) == "passed"
    for damage in (dict(要求号=2), dict(仍缺哪一步="在途"), dict(支撑章段与引句=[])):
        bad = deepcopy(raw)
        bad["逐项"][0].update(damage)
        with pytest.raises(ValueError):
            _assess(packet, bad)
    for field, change in (
        ("指定结果及期限", dict(起章=2)),
        ("指定结果及期限", dict(委托=["错误"])),
        ("支撑章段与引句", dict(章号=2)),
        ("支撑章段与引句", dict(材料别号="委托1")),
        ("支撑章段与引句", dict(引句="已收到")),
        ("支撑章段与引句", dict(引句="接过")),
        ("谁做了什么", dict(证句号=[2])),
        ("谁做了什么", dict(成立方式="他人代办")),
        ("谁做了什么", dict(变化序号=[2])),
        ("谁做了什么", dict(动作="送到")),
        ("谁做了什么", dict(执行者=["船夫"])),
        ("谁做了什么", dict(对象="副本")),
        ("谁做了什么", dict(接收者=["旁人"])),
        ("谁做了什么", dict(时点="明日")),
    ):
        bad = deepcopy(raw)
        row = bad["逐项"][0][field]
        (row[0] if isinstance(row, list) else row).update(change)
        with pytest.raises(ValueError):
            _assess(packet, bad)
    for bad in (
        dict(raw, 逐项=[]),
        dict(raw, 逐项=raw["逐项"] * 2),
        dict(raw, 处置="还需核"),
        dict(raw, 待核范围=[1]),
        dict(raw, 决定="其他"),
    ):
        with pytest.raises(ValueError):
            _assess(packet, bad)


def test_case_E07_terminal_decision_branches_and_bound_correction(tmp_path):
    from novel.verify.ending import judgment, protocol

    packet = _packet(tmp_path)
    for status in ("revision", "evidence", "replan"):
        assert _assess(packet, answer(packet, status)) == status
    item = answer(packet, "revision")
    area, targets = judgment.correction(packet, protocol.parse(canonical(item)))
    assert area == (1,) and "委托3" in targets
    for scope in ([], [2], [1, 3], [2, 1], [3]):
        with pytest.raises(ValueError):
            _assess(packet, dict(item, 最小范围=scope))
    with pytest.raises(ValueError):
        _assess(packet, answer(packet, "blocked"))
    with pytest.raises(ValueError):
        _assess(packet, dict(answer(packet, "evidence"), 待核范围=[]))
    with pytest.raises(ValueError):
        judgment.correction(packet, protocol.parse(canonical(answer(packet))))


def test_case_E07_explicit_delegation_overrides_self_report_and_false_credit(tmp_path):
    packet = _packet(tmp_path, "许川接过船夫代沈禾转交的原账册。")
    assert _assess(packet, answer(packet, "evidence")) == "evidence"
    with pytest.raises(ValueError):
        _assess(packet, answer(packet))


def test_case_E07_own_closing_without_a_commission_still_needs_its_result(tmp_path):
    from novel.verify.ending import judgment, protocol

    packet = _packet(tmp_path)
    packet.own = {"行动1结果1": packet.requirements.pop(3).actions[0]}
    packet.permit.requirements = ()
    packet.obligations = {}
    packet.credits = ()
    packet.balances = {}
    raw = answer(packet)
    assert raw["逐项"] == [] and _assess(packet, raw) == "passed"
    with pytest.raises(ValueError):
        _assess(packet, dict(raw, 自拟结果=[]))
    bad = deepcopy(raw)
    bad["自拟结果"][0]["谁做了什么"][0].update(动作="开了", 变化序号=[2])
    with pytest.raises(ValueError):
        _assess(packet, bad)
    revision = protocol.parse(canonical(answer(packet, "revision")))
    assert judgment.correction(packet, revision) == ((1,), ("行动1结果1",))
