"""E08. Only the effective V01 events backed by the same V02 and F04 can fix a chapter."""

from dataclasses import replace

import pytest

from novel.memory import transfer
from novel.verify import overlap, review
from novel.verify.review.ledger import Chain
from tests import test_terminal_flow as ending
from tests.test_terminal_flow import approved as approved
from tests.test_terminal_flow import assigned as assigned
from tests.test_terminal_flow import base as base
from tests.test_terminal_flow import closing as closing
from tests.test_terminal_flow import comparison_for as comparison_for
from tests.test_terminal_flow import end as end
from tests.test_terminal_flow import fixture as fixture
from tests.test_terminal_flow import library as library
from tests.test_terminal_flow import opened as opened
from tests.test_terminal_flow import planned as planned
from tests.test_terminal_flow import ready as ready
from tests.test_terminal_flow import released as released
from tests.test_terminal_flow import source as source

pytestmark = pytest.mark.offline


def test_case_E08_only_credit_after_effective_correction_can_land(approved, library, monkeypatch):
    from novel.commit.preflight.events import observed

    flow = ending.flow
    _, case, snapshot, plan = approved
    _, svc, store, _ = case
    first = flow.setup_review(
        approved, flow.INTENT + flow.DONE, [flow.item(flow.INTENT), flow.item(flow.DONE)]
    )
    questions = tuple(
        q for q in overlap.scan(first.candidate.version, first.changes) if not q.retained
    )
    flow.send(approved, 1, "independent", questions=questions)
    flow.send(approved, 2, "compare", withdraw=1, questions=questions)
    flow.send(approved, 3, "compare", questions=questions)
    ordinary = flow.audit(approved, questions=questions).result()
    assert ordinary.passed and [r.source.quote for r in ordinary.aggregate.changes] == [flow.DONE]
    comp = ending.compare.run(overlap, approved, library, effective=review.assessed)
    title = ending.named(case, snapshot, first.candidate.version.text.sha256)
    conclusion = ending.send(approved, (ordinary, comp, comp.run(), title))

    def verify(c):
        chain = Chain(c, store, snapshot, plan.task)
        assert chain.result() == ordinary
        assert observed(c, snapshot, plan, chain, conclusion) == ((1, 1),)
        for wrong in (
            None,
            replace(conclusion, ordinary="0" * 64),
            replace(conclusion, status="revision"),
        ):
            with pytest.raises(ValueError):
                observed(c, snapshot, plan, chain, wrong)

        # Both readers must refer to the remaining event. The withdrawn intent is still in the text.
        key = next(i.id for i in chain.context.issues if i.target == "行动1结果1")
        result = chain.verdict.逐项裁定[key - 1]
        with monkeypatch.context() as m:
            rows = list(chain.verdict.逐项裁定)
            quote = result.原句[0].model_copy(update={"引句": flow.INTENT})
            rows[key - 1] = result.model_copy(update={"原句": [quote]})
            m.setattr(chain, "verdict", chain.verdict.model_copy(update={"逐项裁定": rows}))
            with pytest.raises(ValueError, match="unproved_action"):
                observed(c, snapshot, plan, chain, conclusion)

        project = transfer.project

        def without_credit(*args, **kw):
            actual = project(*args, **kw)
            assert actual.credits
            actual.credits.clear()
            return actual

        with monkeypatch.context() as m:
            m.setattr(transfer, "project", without_credit)
            with pytest.raises(ValueError, match="unproved_action"):
                observed(c, snapshot, plan, chain, conclusion)
        # The same adopted action cannot be counted if the local reference has changed.
        action = plan.proposal.必要结果及依据[0]
        bad = action.model_copy(update={"依据": ["A2"]})
        altered = plan.proposal.model_copy(update={"必要结果及依据": [bad]})
        with pytest.raises(ValueError):
            observed(c, snapshot, replace(plan, proposal=altered), chain, conclusion)

    svc.db.read(verify)


def test_case_E08_preparation_does_not_fulfil_book_duty(approved):
    from novel.commit.preflight.events import carried

    plan = approved[3]
    volume = plan.position.volume
    assert tuple((i, d.action) for i, d in carried(plan)) == ((1, 1),)
    planned = replace(volume, duties=(replace(volume.duties[0], kind="准备"),))
    only_prep = replace(plan.position, volume=planned, requirements=(), preparations=(3,))
    assert not tuple(carried(replace(plan, position=only_prep)))


def test_case_E08_single_ordinary_event_needs_no_invented_change_number(tmp_path):
    from novel.commit.preflight.events import _ordinary
    from tests.test_transfer import action, page

    confirmed = action(
        "沈禾翻查原账册，查清渡船号。", "沈禾", "原账册", "查验", "已查清", "查清渡船号"
    )
    planned = action("沈禾决心查验原账册。", "沈禾", "原账册", "形成意图", "有意查验", "尚待查验")
    changes = page(tmp_path, transfer, (confirmed, planned)).changes
    assert _ordinary("查验", changes[:1], explicit=False)
    assert not _ordinary("查验", changes, explicit=False)
    assert not _ordinary("查验", changes[1:], explicit=True)
    assert _ordinary("形成意图", changes[1:], explicit=True)


@pytest.fixture
def self_planned(monkeypatch):
    from copy import deepcopy

    from tests import test_planning_volume as volume

    # The user's handover to 许川 is due in volume two. This earlier one is unrelated.
    send, make = volume.parent.send, volume.draft
    first = volume.parent.plan()["分卷草案"][0]["关键行动"][0]
    first.update(行动=dict(简称="暂存", 描述="沈禾亲手将原账册交给秦渡"), 依据=["记录1"])
    first["预期结果"][0].update(完成标准="秦渡收到原账册", 受众=["拟议人物:秦渡"])

    def book(case, card, mode, answer, *args, **kwargs):
        if card == "P01":
            answer["分卷草案"][0]["关键行动"] = [deepcopy(first)]
        elif mode == "book":
            second = answer["核对项"][-1]
            second["编号"] = 2
            answer["核对项"].insert(
                1, dict(second, 编号=1, 原句=first["行动"]["描述"], 计划落点="暂存")
            )
        return send(case, card, mode, answer, *args, **kwargs)

    def slots(*args, **kwargs):
        data = make(*args, **kwargs)
        unit, next_unit, _ = data["近期行动"]
        step = deepcopy(first)
        step["依据"].append("上案:1:1:1")
        unit.update(有序行动=[step], 承接=[dict(责任号=1, 行动="暂存")])
        next_unit["承接"][0]["责任号"] = 2
        return data

    monkeypatch.setattr(volume.parent, "send", book)
    monkeypatch.setattr(volume, "draft", slots)


@pytest.mark.usefixtures("self_planned", "released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
class TestOwnHandoff:
    @pytest.fixture
    def planned(self, opened, monkeypatch):
        from novel.planning import chapter
        from tests import test_draft as draft
        from tests import test_planning_chapter as planning
        from tests import test_planning_volume as volume

        _, (_, case, gw, _), comparison, _ = opened
        data = volume.draft(opened, 3, prep=True)
        volume.send(opened, "P03", data)
        report = volume.review(data)
        report["核对项"][0]["计划落点"] = "查验2"
        s = volume.send(opened, "P02", report).adopt().actual
        ending.named(case, s)
        material = chapter, case, gw, comparison, s, [], data
        proposal = planning.proposal(material)
        planning.send(material, "P07", proposal)
        result = planning.send(material, "P02", planning.report(proposal))
        monkeypatch.setattr(
            draft,
            "TASK",
            dict(
                给主笔的任务="从沈禾持有原账册写起，写沈禾在渡口亲手将原账册交给秦渡，让秦渡收到原账册，写到目送渡船。"
            ),
        )
        return result, material

    @pytest.mark.parametrize("split", [False, True])
    def test_case_E08_own_handoff_reopens_as_holding_without_user_credit(
        self, approved, library, monkeypatch, split
    ):
        from functools import partial

        from novel.commit.publish import Publisher
        from novel.memory.continuity import read
        from tests.test_preflight import gate
        from tests.test_transfer import item

        _, case, snap, plan = approved
        assert not plan.position.requirements and not plan.permit
        flow = ending.flow
        if split:
            left = "渡口边，沈禾把原账册递向秦渡。"
            right = "秦渡从沈禾手里接过原账册。"
            events = [item(left, recipient="秦渡", after="已交出"), item(right, recipient="秦渡")]
            text = left + right
        else:
            text = "渡口边，沈禾把原账册递到秦渡手里，后者当场接收。"
            events = [item(text, recipient="秦渡")]
        candidate = flow.setup_review(
            approved,
            text + "沈禾站在渡口，目送渡船。",
            events,
        ).candidate
        audit = flow.audit(approved)
        assert audit.schedule() == (1,)
        frozen = audit.gateway.prepare(audit.job(1)).frozen
        packet = audit.packet(1)
        verdict = flow.samples.comparison(packet)
        if split:
            result = next(i for i in packet.issues if i.kind == "结果")
            verdict["逐项裁定"][result.id - 1]["依据"].extend(
                dict(类型="变化", 编号=n) for n in packet.changes
            )
        replay, client = flow.pickup.transport(case, 1, frozen, verdict)
        flow.audit(approved, client).execute(1)
        replay.finish()
        probe = ending.compare.run(overlap, approved, library, effective=review.assessed)
        title = ending.named(case, snap, candidate.version.text.sha256)
        service = gate(approved, (audit.result(), probe, probe.run(), title), False)
        req = service.prepare("暂存章").request
        assert req.payload["proof"]["actual"] == ((1, 1),)
        assert service.confirm(req).evidence == {(1, 1): (len(events),)}
        if split:
            assert dict(req.payload["dispatches"]) == {2: 1}
            with pytest.raises(ValueError, match="changed_preflight"):
                service.confirm(replace(req, payload=dict(req.payload) | {"dispatches": [(1, 2)]}))
        # Keep the original text, review and result number fixed. Only the E02 proof changes.
        trial = transfer.trial

        def corrupt(defect, *args, **kwargs):
            view = trial(*args, **kwargs)
            assert not view.credits
            a, b = view.periods
            if defect == "source":
                view.periods[0] = replace(a, end=None)
            elif defect == "quantity":
                view.periods[1] = replace(b, quantity=2)
            elif defect == "receipt":
                view.periods[1] = replace(b, start=(1, 1, len(events) + 1))
            elif defect == "expiry":
                view.periods[1] = replace(b, expires="第5日")
            elif defect == "edition":
                view.assets[b.asset] = replace(view.assets[b.asset], edition="待证")
            return view

        with monkeypatch.context() as m:
            for defect in ("source", "quantity", "receipt", "expiry", "edition"):
                m.setattr(transfer, "trial", partial(corrupt, defect))
                with pytest.raises(ValueError, match="unproved_action"):
                    service.confirm(req)
        receipt = Publisher(service).submit(req)
        assert Publisher(service).submit(req) == receipt

        def reopen(c):
            assert not c.execute("SELECT 1 FROM chapter_duties").fetchone()
            assert not c.execute("SELECT 1 FROM chapter_duty_events").fetchone()
            refs = c.execute("SELECT version,event_id FROM chapter_result_events").fetchall()
            assert len(refs) == 3 and len({r[1] for r in refs}) == 1
            n = c.execute(
                "SELECT entity_id FROM chapter_entities WHERE proposal='拟议人物:秦渡'"
            ).fetchone()[0]
            # This opening has no dated scene. Read its actual lock without inventing a day.
            fresh = read(c, service.store, receipt.actual, receipt=str(receipt.receipt_id))
            assert fresh.holding(2, n).row.item.附项.接收方 == "秦渡"
            assert fresh.view.amount("实体2", "持有", "实体1") == 0

        service.db.read(reopen)


def test_case_E09_handoff_previous_proposal_needs_one_permanent_identity():
    import sqlite3
    from contextlib import closing

    from novel.commit.publish.duties import _delivery

    with closing(sqlite3.connect(":memory:")) as c:
        c.executescript("""
        CREATE TABLE event_participants(book_id,chapter,event_id,role,mention_id,spelling);
        CREATE TABLE chapter_mentions(book_id,chapter,mention_id,spelling,entity_id);
        CREATE TABLE chapter_entities(book_id,chapter,entity_id,proposal);
        INSERT INTO chapter_entities VALUES ('舟',1,4,'拟议人物:秦渡'),
            ('舟',NULL,1,NULL), ('舟',NULL,2,NULL), ('他书',1,3,'拟议人物:秦渡');
        INSERT INTO event_participants VALUES ('舟',3,10,'交出方',7,'秦渡'),
            ('舟',3,10,'接收方',8,'沈禾'), ('舟',3,10,'对象',9,'原账册');
        INSERT INTO chapter_mentions VALUES ('舟',3,7,'秦渡',4),('舟',3,8,'沈禾',1),('舟',3,9,'原账册',2);
        """)
        scope = "舟", 3
        slots = dict(交出方={"拟议人物:秦渡"}, 接收方={"实体1"}, 对象={"实体2"})
        _delivery(c, scope, 10, slots)
        _delivery(c, scope, 10, dict(slots, 交出方={"实体4"}))
        for bad in ({"拟议人物:他人"}, {"实体4", "实体5"}, set()):
            with pytest.raises(ValueError, match="unresolved_delivery"):
                _delivery(c, scope, 10, dict(slots, 交出方=bad))
        c.execute("INSERT INTO chapter_entities VALUES ('舟',2,5,'拟议人物:秦渡')")
        with pytest.raises(ValueError, match="unresolved_delivery"):
            _delivery(c, scope, 10, slots)
