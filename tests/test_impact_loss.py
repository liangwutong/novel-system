"""N09. A confirmed receipt removes one condition from the coming volume window."""

import pytest

from novel.memory import continuity
from novel.planning import impact, volume
from novel.planning.actions import ResultRef
from novel.verify import overlap, review
from tests import test_draft as writer
from tests import test_planning_volume as samples
from tests import test_terminal_flow as sample
from tests.test_continue_window import approved as approved
from tests.test_continue_window import assigned as assigned
from tests.test_continue_window import base as base
from tests.test_continue_window import comparison_for as comparison_for
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import fixture as fixture
from tests.test_continue_window import library as library
from tests.test_continue_window import opened as opened
from tests.test_continue_window import planned as window_plan  # noqa: F401
from tests.test_continue_window import ready as ready
from tests.test_continue_window import released as released
from tests.test_continue_window import source as source
from tests.test_preflight import gate
from tests.test_transfer import action, item

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]

CHECKED = "沈禾在渡口翻开原账册，当着许川的面查清1号船。"
RECEIVED = "许川从沈禾手里接过原账册。"
LINE = CHECKED + RECEIVED + "沈禾扶着栏杆目送渡船。"


def window(opened, count=3):
    data = samples.draft(opened, count, prep=True)
    first, second, *rest = [x["有序行动"][0] for x in data["近期行动"]]
    first["行动"]["描述"] = "沈禾查清1号船，暂交原账册让许川核对。"
    first["预期结果"].append(dict(first["预期结果"][0], 动作="交给", 完成标准="许川收到原账册"))
    second["行动"]["描述"] = "沈禾翻阅手中原账册查清2号船"
    second["前提"] = [[dict(引用="记录1", 条件="无")]]
    second["可改范围"].update(
        执行者=False, 对象=False, 办法=True, 可变处="查验途径", 保留边界="沈禾查清2号船"
    )
    for a in (second, *rest):
        a["依据"] = ["拟议"]
    return data


@pytest.fixture
def planned(monkeypatch, request, opened):
    data = window(opened)
    with monkeypatch.context() as m:
        m.setattr(samples, "draft", lambda *_args, **_kw: data)
        value = request.getfixturevalue("window_plan")
    monkeypatch.setattr(
        writer,
        "TASK",
        dict(
            给主笔的任务="从沈禾持有原账册写起，在渡口查验名册，查清1号船。沈禾亲手将原账册暂交给许川，让许川收到原账册。写到目送渡船。"
        ),
    )
    return value


@pytest.fixture
def ordinary_first(approved, library):
    _, case, s, _ = approved
    flow = sample.flow
    checked = action(CHECKED, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    checked["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    doc = flow.setup_review(approved, LINE, [checked, item(RECEIVED)]).candidate
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    answer = flow.samples.comparison(packet)
    for issue, row in zip(packet.issues, answer["逐项裁定"], strict=True):
        if issue.target in ("行动1结果1", "行动1结果2"):
            row["依据"].append(dict(类型="变化", 编号=int(issue.target[-1])))
    full = audit.gateway.prepare(audit.job(1))
    tape, client = flow.pickup.transport(case, 1, full.frozen, answer)
    flow.audit(approved, client).execute(1)
    tape.finish()
    probe = sample.compare.run(overlap, approved, library, effective=review.assessed)
    title = sample.named(case, s, doc.version.text.sha256)
    service = gate(approved, (audit.result(), probe, probe.run(), title), False)
    return service, service.prepare("渡口暂交").request


@pytest.fixture
def loss(first_lock, opened):
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    return svc.db.read(lambda c: impact.read(c, store, first_lock.actual, first_lock.receipt_id))


def test_case_N09_held_precondition_lost_after_real_receipt(first_lock, opened, loss):
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    s = first_lock.actual

    def check(c):
        active = volume.results(c, s).graph
        v = active.version
        assert loss.failed == ((v, 2),)
        assert not loss.stopped
        assert active.actions[2].行动.简称 == "查验2" and active.actions[3].行动.简称 == "查验3"
        assert (v, 1) not in loss.actions and loss.actions[v, 3].status == "满足"
        assert active.actions[2].可改范围.办法 and not active.actions[2].可改范围.对象
        ref = ResultRef(s.book_id, v, 1, 2)
        verdict = loss.terms[v, 2, 1, 1]
        assert verdict.status == "失效" and verdict.evidence == loss.links[ref]
        chain = continuity.read(c, store, s, receipt=first_lock.receipt_id)
        receiver = next(
            p.entity
            for e in chain.projection.events
            if e.event in verdict.evidence
            for p in e.parties
            if p.role == "接收方"
        )
        assert chain.holding(2, receiver).row.source.quote == RECEIVED
        assert chain.last.version.text.sha256 == chain.last.request.payload["final"][2]
        assert chain.tail[-1].quote == LINE and chain.last.receipt == loss.lock
        assert impact.read(c, store, s, first_lock.receipt_id).failed == loss.failed

    svc.db.read(check)
