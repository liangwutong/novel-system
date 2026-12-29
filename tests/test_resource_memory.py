"""N06. Replay actual V01 quotations, V02 review and H05's independent balance check."""

from dataclasses import replace

import pytest

from novel.memory import transfer
from novel.memory.replay.projection import Event, Party, derive
from tests.test_planning_resources import LAYOUT
from tests.test_planning_resources import archive as archive
from tests.test_planning_resources import plan as plan
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import gate
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_transfer import action, item, page

pytestmark = pytest.mark.offline


def change(line, scope, delta, before="待证", after="待证", *, west=False, batch="甲批", unit="份"):
    owner, site = ("许川", "西仓") if west else ("沈禾", "东仓")
    return dict(
        action(line, owner, "粮", "存取", str(after)),
        种类="资源",
        前态=str(before),
        附项=dict(批次=batch, 保管处=site, 单位=unit, 增减量=str(delta), 适用范围=scope),
    )


def data(tmp_path, facts, *, days=None, unbound=()):
    doc = page(tmp_path, transfer, facts, branch=None)
    assert len(doc.changes) == len(facts)
    events = []
    for i, row in enumerate(doc.changes, 1):
        name = row.item.主体
        actor = None if i in unbound else 1 if name == "沈禾" else 2
        parties = (Party("主体", name, actor), Party("保管处", row.item.附项.保管处, 8))
        events.append(Event(i, 1, 2, days[i - 1] if days else i, row, parties))
    return derive(transfer.Basis("舟", {}, (), (), ()), events), {1: doc.version}


def opening(n=10):
    return change(f"沈禾核实东仓甲批粮实存{n}份。", "实存", 0, n, n)


def test_case_N06_split_transfer_retries_loss_and_provenance(tmp_path):
    from novel.memory import ledger as l

    facts = [
        opening(),
        change("沈禾将东仓甲批粮按运七发出四份。", "发出:运七", -4),
        change("许川西仓甲批粮实存零份。", "实存", 0, 0, 0, west=True),
        change("许川在西仓按运七接收甲批粮三份。", "接收:运七", 3, west=True),
        change("沈禾发自东仓的甲批粮，运七在途损耗一份。", "损耗:运七", -1),
    ]
    projection, versions = data(tmp_path, facts)
    projection.events.extend(projection.events[:2])
    src = l.Account(1, "粮", "甲批", "东仓", "份")
    dst = l.Account(2, "粮", "甲批", "西仓", "份")
    book = l.replay(projection, versions, day=4)
    assert (book.balance(src).available, book.transit("运七"), book.balance(dst).available) == (
        6,
        1,
        3,
    )
    assert book.balance(src).entries[-1].event == 2
    assert book.balance(src).entries[-1].keeper == 8
    assert book.balance(dst).entries[-1].citations[0].quote == facts[3]["引句"][0]["引句"]
    later = l.replay(projection, versions)
    assert later.transit("运七") == 0 and later.losses["运七"] == 1
    assert later.balance(src).actual == 6 and book.transit("运七") == 1
    assert later.balance(dst).actual == 3


def test_case_N06_late_confirmation_is_replayed_at_occurrence_without_releasing_twice(tmp_path):
    from novel.memory import ledger as l

    rows = [
        opening(5),
        change("沈禾在东仓甲批粮中为冬祭预留三份。", "预留:冬祭", 3),
        change("沈禾从东仓甲批粮为冬祭实支两份。", "实支:冬祭", -2),
        change("沈禾向邻村借入两份粮，入东仓甲批。", "借入", 2),
        change("沈禾对东仓甲批粮报称十份。", "报称", 0, after=10),
        change("沈禾东仓甲批粮账面八份。", "账面", 0, after=8),
    ]
    p, v = data(tmp_path, rows, days=[1, 2, 4, 3, 5, 6])
    key = l.Account(1, "粮", "甲批", "东仓", "份")
    old = l.replay(replace(p, events=[e for e in p.events if e.event < 4], unresolved=[]), v)
    now = l.replay(p, v)
    b = now.balance(key)
    assert (b.actual, b.reserved, b.available, b.reported, b.booked) == (5, 1, 4, 10, 8)
    assert [e.event for e in b.entries] == [1, 2, 4, 3, 5, 6]
    assert old.balance(key).available == 2 and l.replay(p, v, day=2).balance(key).available == 2


def test_case_N06_no_invented_start_date_conversion_or_unit_pooling(tmp_path):
    from novel.memory import ledger as l

    p, v = data(
        tmp_path,
        [
            change("沈禾从东仓甲批粮支出三份。", "支出", -3),
            change("沈禾核实东仓乙批粮实存十份。", "实存", 0, 10, 10, batch="乙批"),
            change("沈禾核实东仓甲批粮实存五袋。", "实存", 0, 5, 5, unit="袋"),
            change("有人说沈禾东仓甲批粮实存二十份。", "实存", 0, 20, 20),
        ],
    )
    key = l.Account(1, "粮", "甲批", "东仓", "份")
    b = l.replay(p, v)
    assert b.balance(key).change == -3 and b.balance(key).available is None
    assert b.balance(replace(key, batch="乙批")).available == 10
    assert b.balance(replace(key, unit="袋")).available == 5
    p, v = data(
        tmp_path / "conversion", [opening(), change("沈禾从东仓甲批粮支出一袋。", "支出", -2)]
    )
    assert l.replay(p, v).balance(key).available is None
    p, v = data(
        tmp_path / "uncertain",
        [opening(), dict(change("沈禾从东仓甲批粮支出一份。", "支出", -1), 时点="待证")],
    )
    assert l.replay(p, v, day=1).balance(key).available is None


def test_case_N06_no_negative_clamp_no_late_credit_or_other_batch(tmp_path):
    from novel.memory import ledger as l

    p, v = data(
        tmp_path,
        [
            opening(1),
            change("沈禾从东仓甲批粮支出两份。", "支出", -2),
            change("沈禾在东仓为甲批粮借入五份。", "借入", 5),
        ],
    )
    key = l.Account(1, "粮", "甲批", "东仓", "份")
    short = l.replay(p, v, day=2).balance(key)
    assert short.actual == -1 and short.available is None
    assert "借入" in short.issues[0] and l.replay(p, v).balance(key).available is None
    bad = data(
        tmp_path / "bad",
        [
            opening(2),
            change("沈禾从东仓甲批粮按运三发出一份。", "发出:运三", -1),
            change("许川西仓乙批粮按运三接收一份。", "接收:运三", 1, 0, 1, west=True, batch="乙批"),
        ],
    )
    wrong = l.replay(*bad)
    assert wrong.balance(l.Account(2, "粮", "乙批", "西仓", "份")).available is None
    assert wrong.transit("运三") == 1


def test_case_N06_h05_reservoir_shares_last_unit_and_blocks_missing_basis(tmp_path, plan):
    from novel.memory import ledger as l

    j, r, g = plan
    key = l.Account(1, "粮", "甲批", "东仓", "份")
    book = l.replay(*data(tmp_path, [opening(1)]))
    asks = ((key, r.At(1), 1), (key, r.At(2), 1))
    terms = j.Terms(events=tuple(j.Event(i) for i in (1, 2)), resources=book.resources("D12", asks))
    assert len(terms.resources.stocks) == 1
    assert j.solve(g, LAYOUT, terms).status == "无解"
    assert (
        j.solve(g, LAYOUT, replace(terms, resources=book.resources("D12", asks[:1]))).status
        == "可行"
    )
    waiting = book.resources("D12", ((replace(key, batch="乙批"), r.At(1), 1),))
    assert j.solve(g, LAYOUT, replace(terms, resources=waiting)).status == "待算"


def test_case_N06_v02_real_candidate_and_final_replay(approved, library):
    from novel.commit.publish import Publisher
    from novel.memory import ledger as l
    from tests import test_terminal_flow as t

    line = "许川从沈禾手里接过原账册，东仓甲批粮实存十担。"
    changes = [item(line), dict(change(line, "实存", 0, 10, 10, unit="担"), 时点="第1日")]
    checks = t.ordinary(approved, library, line, changes)
    assert checks[0].passed
    from novel.verify.review.materials import prepare

    _, (_, svc, store, _), snapshot, adopted = approved
    reviewed = svc.db.read(lambda c: prepare(c, store, snapshot, adopted.task))
    assert any("资源核算" in note and '"可用":10' in note for note in reviewed.basis.values())
    t.send(approved, checks)
    run = gate(approved, checks)
    locked = Publisher(run).submit(run.prepare("粮账").request).actual
    key = l.Account(1, "粮", "甲批", "东仓", "担")
    current = run.db.read(lambda c: l.read(c, run.store, locked))
    assert current.balance(key).available == 10
    assert current.balance(key).entries[0].citations[0].source.domain.value == "final"
    assert (
        run.db.read(lambda c: l.read(c, run.store, locked, cutoff=(1, 1, 3))).balance(key).actual
        is None
    )


def test_case_N06_explicit_rate_and_unidentified_outlay(tmp_path):
    from novel.memory import ledger as l

    key = l.Account(1, "粮", "甲批", "东仓", "份")
    rate = change("沈禾从东仓甲批粮支出两袋，每袋三份。", "支出", -6)
    seq = data(tmp_path, [opening(), rate])
    b = l.replay(*seq).balance(key)
    assert b.available == 4 and b.entries[-1].conversion == "每袋三份"
    wrong = dict(rate, 附项=dict(rate["附项"], 增减量="-3"))
    assert l.replay(*data(tmp_path / "rate", [opening(), wrong])).balance(key).available is None
    ambiguous = l.replay(*data(tmp_path / "name", [opening(), rate], unbound=(2,)))
    assert ambiguous.balance(key).available is None and ambiguous.pending[0].event == 2
    p, v = seq
    with pytest.raises(ValueError, match="ledger_source"):
        l.replay(replace(p, view=transfer.View(transfer.Basis("别书", {}, (), (), ()))), v)


@pytest.mark.parametrize(
    ("before", "send", "actual"),
    [
        ([opening(1)], change("沈禾将东仓甲批粮按运七发出四份。", "发出:运七", -4), -3),
        ([], change("沈禾将东仓甲批粮按运七发出四份。", "发出:运七", -4), None),
        ([opening(8)], change("沈禾东仓甲批粮原有七份，按运七发出四份。", "发出:运七", -4, 7), 8),
        ([opening(8), opening(9)], change("沈禾将东仓甲批粮按运七发出四份。", "发出:运七", -4), 4),
        (
            [opening(8)],
            change("沈禾东仓甲批粮按运七发出四份，还剩六份。", "发出:运七", -4, 8, 6),
            4,
        ),
    ],
    ids=("overdraft", "unknown", "wrong_initial", "contested", "wrong_result"),
)
def test_case_N06_unverified_waybill_cannot_fund_another_account(tmp_path, before, send, actual):
    from novel.memory import ledger as l

    rows = [
        *before,
        send,
        change("许川在西仓甲批粮实存零份。", "实存", 0, 0, 0, west=True),
        change("许川在西仓按运七接收甲批粮三份。", "接收:运七", 3, west=True),
    ]
    book = l.replay(*data(tmp_path, rows))
    origin = book.balance(l.Account(1, "粮", "甲批", "东仓", "份"))
    assert origin.actual == actual and origin.available is None
    receiver = book.balance(l.Account(2, "粮", "甲批", "西仓", "份"))
    assert receiver.actual == 0 and receiver.available is None
    assert book.transit("运七") is None


def test_case_N06_v02_cannot_wave_through_an_overdraft(approved):
    from novel.verify.review import judgment
    from tests import test_review_flow as f
    from tests.test_review_protocol import comparison

    line = "许川从沈禾手里接过原账册，东仓甲批粮原有一担，支出两担。"
    change1 = dict(change(line, "支出", -2, 1, unit="担"), 时点="第1日")
    f.setup_review(approved, line, [item(line), change1])
    audit = f.audit(approved)
    assert audit.schedule() == (1,)
    assert "资源核算" not in audit.gateway.prepare(audit.job(1)).compiled.user
    f.send(approved, 1, "independent")
    assert audit.schedule() == (2,)
    packet = audit.packet(2)
    issue = next(x for x in packet.issues if x.changes == (2,) and x.kind == "变化")
    assert issue.missing and "超支" in packet.basis[issue.basis[0]]
    result = comparison(packet, withdraw=2)
    row = next(r for r in result["逐项裁定"] if r["项号"] == issue.id)
    row.update(判定="通过", 阅读疑点="无")
    for key in ("变化序号", "操作", "应改处", "责任段", "更正后"):
        row.pop(key)
    with pytest.raises(ValueError, match="unmet_result"):
        judgment.assess(packet, judgment.Comparison.model_validate(result))
    f.send(approved, 2, "compare", withdraw=2)
    f.send(approved, 3, "compare")
    assert len(audit.result().aggregate.changes) == 1


def test_case_N06_commission_opening_amount_is_not_a_future_obligation(request, monkeypatch):
    from novel.memory import ledger as l
    from novel.memory import opening
    from tests import test_opening_memory as m

    records = [
        m.item(1, 1, "小禾在东仓实存甲批粮十份。", "小禾", "实存", "粮", day="开篇前"),
        m.item(2, 1, "小禾本名沈禾。", "沈禾", "本名", "沈禾", public="第8章"),
        m.item(1, 2, "沈禾须亲手将原账册交给许川。", "沈禾", "交出", "原账册", kind="未来硬要求"),
    ]
    people = [
        m.second.person(1, "小禾"),
        m.second.person(2, "沈禾"),
        m.second.person(3, "沈禾", category="事项"),
    ]
    svc, store = m.commission(request, monkeypatch, records, people, "归为同一对象")
    snap = opening.Opening(svc, store).publish().actual
    b = svc.db.read(lambda c: l.read(c, store, snap)).balance(
        l.Account(1, "粮", "甲批", "东仓", "份")
    )
    assert b.available == 10 and b.entries[0].citations[0].source.domain.value == "commission"


@pytest.mark.parametrize("unclear", ("day", "owner"))
def test_case_N06_ambiguous_outlay_prevents_shipping_proof(tmp_path, unclear):
    from novel.memory import ledger as l

    expense = change("沈禾从东仓甲批粮支出八份。", "支出", -8)
    if unclear == "day":
        expense["时点"] = "待证"
    rows = [
        opening(10),
        expense,
        change("沈禾从东仓甲批粮按运七发出四份。", "发出:运七", -4),
        change("许川在西仓甲批粮实存零份。", "实存", 0, 0, 0, west=True),
        change("许川在西仓按运七接收甲批粮三份。", "接收:运七", 3, west=True),
    ]
    book = l.replay(*data(tmp_path, rows, unbound=(2,) if unclear == "owner" else ()))
    assert book.balance(l.Account(1, "粮", "甲批", "东仓", "份")).available is None
    assert book.balance(l.Account(2, "粮", "甲批", "西仓", "份")).available is None
    assert book.transit("运七") is None
