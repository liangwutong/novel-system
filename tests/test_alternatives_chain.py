"""H06. Actual G08 handoff, G09–10 reading, U12 checks, C08 and planning receipts."""

import json
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, Rule, Selection
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.learning.question import Desk, Permit
from tests import test_learning_question as q
from tests import test_library_selection as example
from tests import test_plan_comparison as screening
from tests import test_planning_book as book
from tests import test_planning_volume as volume
from tests.test_alternatives import ballot
from tests.test_gateway_approval import ALLOW, GRANT, REVIEWER
from tests.test_library_fingerprint import USE
from tests.test_library_fingerprint import fixture as fixture
from tests.test_library_processes import Tape
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline
APPROVE = (("W01", "main"), {"条目": [ALLOW]})
PERMIT = Permit("9" * 64, 2, 3)
LINE = "沈禾先停航查账，再亲手将原账册交给许川。"


@pytest.fixture
def source(tmp_path, monkeypatch):
    original = book.config.load_config

    def load(path, **kwargs):
        path.write_text(path.read_text().replace('"planning"', '"planning","review"'))
        return original(path, **kwargs)

    monkeypatch.setattr(book.config, "load_config", load)
    yield from book.source.__wrapped__(tmp_path, monkeypatch)


def controller(plan, tape, case, *, reader=None, port=None):
    from novel.planning.alternatives import Alternatives

    cfg, svc, store, _ = case
    tape.runtime = svc.runtime
    gateway = replay_gateway(
        cfg, svc, Authority(lambda *_: GRANT, reader), replay=tape, approval=Approvals(svc)
    )
    worker = type(plan)(gateway, store, plan.receivers, comparison=port or plan.comparison)
    desk = Desk(
        gateway,
        gateway,
        lambda _: PERMIT,
        Receiver("L04", "deepseek", "cn", 0, False, False),
        REVIEWER,
    )
    return Alternatives(worker, desk)


@contextmanager
def learn(tmp_path, raw, plan):
    from novel.learning.compose import Offer, receipts
    from novel.learning.receipts import Provenance
    from novel.library.reading import Reading
    from novel.planning.alternatives import Examples

    data = json.loads(raw)
    assert "沈禾" not in raw.decode() and plan.book not in raw.decode()
    anon = data["匿名请求号"]
    space = tmp_path / "academy"
    space.mkdir()
    workspace = example.workspace

    @contextmanager
    def capture(*args, **kwargs):
        nonlocal edition
        with workspace(*args, **kwargs) as item:
            edition = item[0][1]
            yield item

    edition = None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(example, "workspace", capture)
        patch.setattr(example, "ID", anon)
        patch.setattr(example, "BOOK", "learning_" + anon)
        patch.setattr(example, "render", lambda *_: raw)
        with example.session(space) as d:
            d.tape.frames = [(example.GATHER, example.STOP), (example.SELECT, example.used())]
            outcomes = Reading(
                d.selector.gateway, d.selector, replace(example.WHO, role="L06"), None
            ).run()
            links = receipts(outcomes)
            (link,) = links
            assert link.ref.request == sha256(raw).hexdigest() and not d.tape.frames
            reader = replace(d.selector.reader, project=plan.book)
            display = d.display[link.ref.version]
            w = display.rules[0].bounds
            grant = replace(
                display,
                project=plan.book,
                name="核验",
                purpose=USE.purpose,
                rules=tuple(Rule(a, w) for a in (Action.READ, Action.SEARCH, Action.COMPARE)),
            )
            provider = (None, lambda *_: (edition, reader, Selection(grant, w), d.ledger))
            port, _, comparison, _ = screening._comparison(
                provider, plan.store, plan.book, reader.subject
            )
            who = Receiver(plan.card, "deepseek", "cn", 0, False, False)
            rules = tuple(
                Rule(a, w, role)
                for a, role in (
                    (Action.READ, None),
                    (Action.DISPLAY, who),
                    (Action.SEND, who),
                    (Action.JOINT, REVIEWER),
                    (Action.SEND, REVIEWER),
                )
            )
            offer = replace(grant, name="读例", purpose="planning", rules=rules)
            d.ledger.issue(offer)
            source = Provenance(link.ref, "组甲", "4" * 64, "7" * 64, comparison)
            yield reader, port, Examples(links, (Offer(link.ref, offer),), (source,))


@pytest.mark.parametrize("outcome", ["resume", "ignored", "stuck", "other"])
def test_case_H06_future_condition_before_learning(ready, outcome, tmp_path, monkeypatch):
    data, audit = book.plan(), book.review()
    actions = data["分卷草案"][0]["关键行动"]
    after = book.step("核账", deadline="第1章", result=("核对",))
    after["依据"] = ["拟议"]
    after["前提"] = [[dict(引用="结果:交账:1", 条件="许川已经收到原账册")]]
    actions.append(after)
    if outcome == "other":
        actions[0]["前提"] = [[dict(引用="记录1", 条件="持有状态未变")]]
    item = dict(audit["核对项"][1], 编号=2, 计划落点="核账", 原句=after["行动"]["描述"])
    audit["核对项"].append(item)
    plan = book.send(ready, "P01", "main", data)
    assert plan.status() == "pending"
    tape = Tape()
    case = ready[1]
    fix = dict(
        audit,
        结论="定点改计划",
        核对项=[*audit["核对项"][:-1], dict(item, 判定="缺口")],
        处理范围=dict(audit["处理范围"], 受影响行动=[2], 最小改处="只去掉重复的未来条件"),
    )
    if outcome != "other":
        tape.frames.append((("P02", "book"), audit if outcome == "ignored" else fix))
    if outcome in ("resume", "stuck"):
        after["前提"][0][0]["条件"] = "无" if outcome == "resume" else "许川现在持有原账册"
        tape.frames.append((("P01", "replan"), data))
    runner = controller(plan, tape, case)
    if outcome != "resume":
        for _ in range(2):
            with pytest.raises(ValueError, match="joint_pending"):
                runner.request()
        assert not tape.frames
        return

    # A confirmed diagnostic must not be sent again after the process stops.
    (step,) = runner.plan.schedule()
    runner.plan.execute(step)
    tape.frames.extend([(("L04", "main"), q.SAMPLE), APPROVE])
    runner = controller(plan, tape, case)
    raw = runner.request()
    assert raw and runner.source == 3 and not tape.frames
    assert "只核查" in tape.calls[0][1]
    with learn(tmp_path, raw, plan) as (reader, port, examples):

        def reopen():
            return controller(plan, tape, case, reader=reader, port=port)

        runner = reopen()
        assert runner.request() == raw and runner.source == 3
        tape.frames = [
            (("P02", "book"), audit),
            APPROVE,
            (("P01", "alternate"), data),
            (("P02", "book"), audit),
        ]

        def interrupt(*args, **kwargs):
            raise InterruptedError("before_commit")

        monkeypatch.setattr(runner.plan, "_approve", interrupt)
        with pytest.raises(InterruptedError, match="before_commit"):
            runner.adopt(lambda _: examples)
        assert not tape.frames
        receipt = reopen().adopt(lambda _: examples)
        chosen = plan.db.read(lambda c: ready[0].results(c, receipt.actual))
        assert chosen.proposal.model_dump() == data
        assert [key for key, _ in tape.calls].count(("P01", "replan")) == 1


def test_case_H06_future_ordinary_replan_still_excluded(ready):
    data, audit = book.plan(), book.review()
    book.send(ready, "P01", "main", data)
    audit["核对项"][1]["判定"] = "缺口"
    audit["结论"] = "定点改计划"
    audit["处理范围"].update(受影响行动=[1], 最小改处="补入凭条")
    book.send(ready, "P02", "book", audit)
    data["分卷草案"][0]["关键行动"][0]["预期结果"][0]["完成标准"] = "许川收到原账册后写下凭条"
    plan = book.send(ready, "P01", "replan", data)
    with pytest.raises(ValueError, match="initial_plan_required"):
        controller(plan, Tape(), ready[1]).request()


@pytest.mark.parametrize("variant", ["same", "different", "only", "learned_only"])
def test_case_H06_eligible_paths(ready, variant, tmp_path):
    from novel.planning.alternatives.protocol import mapping

    plan = book.send(ready, "P01", "main", book.plan())
    case = ready[1]
    tape = Tape()
    tape.frames = [(("L04", "main"), q.SAMPLE), APPROVE]
    raw = controller(plan, tape, case).request()
    assert raw and not tape.frames
    direction = book.plan()["全书方向"]
    assert direction in tape.calls[0][1] and direction not in raw.decode()
    with learn(tmp_path, raw, plan) as (reader, port, examples):
        runner = controller(plan, tape, case, reader=reader, port=port)
        assert runner.request() == raw
        other = book.plan()
        wording = "沈禾亲手交出原账册，许川接过。" if variant == "same" else LINE
        v = other["分卷草案"][0]
        if variant != "same":
            v["经历"] = "停航查账"
        v["关键行动"][0]["行动"]["描述"] = wording
        second = book.review()
        second["核对项"][1]["原句"] = wording
        initial = book.review()
        if variant in ("only", "learned_only"):
            failed = second if variant == "only" else initial
            failed["结论"] = "定点改计划"
            failed["核对项"][1]["判定"] = "缺口"
            failed["处理范围"].update(受影响行动=[1], 最小改处="补明交接时点")
        tape.frames = [
            (("P02", "book"), initial),
            APPROVE,
            (("P01", "alternate"), other),
            (("P02", "book"), second),
        ]
        if variant == "different":
            current = plan.db.read(
                lambda c: c.execute("SELECT MAX(task_id) FROM tasks").fetchone()[0]
            )
            first = mapping(current + 5)
            a, b = (LINE, book.ACT) if first else (book.ACT, LINE)
            tape.frames.append((("P09", "main"), ballot(a, b, "乙甲"[first])))
        from novel.planning import joint

        inspected = []

        def conditions(candidate):
            inspected.append(candidate.graph.version)
            return joint.Terms()

        runner.terms = conditions
        receipt = runner.adopt(lambda r: examples)
        if variant in ("different", "same"):
            assert inspected == [1, 2]
        assert not tape.frames
        assert (
            controller(plan, tape, case, reader=reader, port=port).adopt(lambda _: pytest.fail())
            == receipt
        )
        calls = dict(tape.calls)
        independent = calls["P01", "alternate"]
        assert example.TEXT[0] in independent and "渡口候人" not in independent
        assert "动作先于请求" not in independent and "点读问题" not in independent
        result = plan.db.read(lambda c: ready[0].results(c, receipt.actual))
        chosen = variant in ("different", "learned_only")
        assert result.proposal.model_dump() == (other if chosen else book.plan())
        selected = plan.db.read(
            lambda c: c.execute("SELECT adoption FROM learning_uses").fetchone()[0]
        )
        assert bool(selected) == chosen
        if variant == "different":
            assert example.TEXT[0] not in calls["P09", "main"]


def test_case_H06_reopen_only_delivered_sources_and_comparison_grant(ready, tmp_path, monkeypatch):
    plan = book.send(ready, "P01", "main", book.plan())
    case = ready[1]
    tape = Tape()
    tape.frames = [(("L04", "main"), q.SAMPLE), APPROVE]
    raw = controller(plan, tape, case).request()
    with learn(tmp_path, raw, plan) as (reader, port, examples):
        (source,) = examples.sources

        class ExamplesOnly:
            def require_active(self, grants, *, reading=None):
                assert all(g == examples.offers[0].grant for g in grants)
                reader.authority.require_active(grants, reading=reading)

        def start():
            return controller(
                plan, tape, case, reader=replace(reader, authority=ExamplesOnly()), port=port
            )

        failed = book.review()
        failed["结论"] = "定点改计划"
        failed["核对项"][1]["判定"] = "缺口"
        failed["处理范围"].update(受影响行动=[1], 最小改处="补明交接时点")
        tape.frames = [(("P02", "book"), failed)]
        with pytest.raises(ValueError, match="foreign_fact"):
            start().adopt(lambda _: replace(examples, prohibited=("沈禾",)))
        assert not tape.frames
        tape.frames = [
            APPROVE,
            (("P01", "alternate"), book.plan()),
            (("P02", "book"), book.review()),
        ]
        revoked = start()
        revoked.desk.access = lambda _: None if tape.calls[-1][0] == ("W01", "main") else PERMIT
        with pytest.raises(ValueError, match="permission_changed"):
            revoked.adopt(lambda _: examples)
        assert tape.frames[0][0] == ("P01", "alternate")
        runner = start()

        def interrupt(*args, decision, **kwargs):
            nonlocal learned
            learned = decision.learned
            raise RuntimeError("before_commit")

        learned = None
        monkeypatch.setattr(runner.plan, "_approve", interrupt)
        with pytest.raises(RuntimeError, match="before_commit"):
            runner.adopt(lambda _: examples)
        ledger, packet, _, readings = learned
        assert len(readings) == 1 and not tape.frames
        assert not ledger.trace(packet).adoption
        with pytest.raises(ValueError, match="missing_source"):
            start().adopt(lambda _: replace(examples, sources=()))
        with pytest.raises(ValueError, match="reading_changed"):
            start().adopt(lambda _: replace(examples, sources=(replace(source, search="a" * 64),)))
        link = replace(examples.links[0], receipt="b" * 64)
        with pytest.raises(ValueError, match="reading_changed"):
            start().adopt(lambda _: replace(examples, links=(link,)))
        other = replace(source, comparison=replace(source.comparison, name="另一比对"))
        with pytest.raises(ValueError, match="missing_comparison_source"):
            start().adopt(lambda _: replace(examples, sources=(other,)))
        assert not ledger.trace(packet).adoption
        ledger.stop(source.ref.version, source.index, "index")
        start().adopt(lambda _: examples)
        picked = ledger.trace(packet).adoption
        assert picked.dependencies == ((source.ref.version, picked.candidate),)
        ledger.stop(source.ref.version, source.search, "display")
        assert ledger.trace(packet).review == (picked.candidate,)
        ledger.stop(source.ref.version, source.comparison.fingerprint, "compare")
        with pytest.raises(PermissionError, match="comparison_closed"):
            ledger.compare(packet, source.comparison)


def test_case_H06_no_external_volume_and_no_second_construction(opened):
    plan = volume.send(opened, "P03", volume.draft(opened))
    tape = Tape()
    tape.frames = [
        (("L04", "main"), q.GO),
        (("P02", "volume"), volume.review(volume.draft(opened))),
    ]
    flow = controller(plan, tape, opened[1][1])
    receipt = flow.adopt(lambda _: pytest.fail())
    assert receipt.actual.plan == opened[3].plan + 1 and not tape.frames


def test_case_H06_volume_recheck_only_named_case_and_resume(opened, tmp_path, monkeypatch):
    from novel.planning.alternatives.protocol import mapping
    from novel.planning.volume import results

    data = volume.draft(opened)
    plan = volume.send(opened, "P03", data)
    case = opened[1][1]
    tape = Tape()
    tape.frames = [(("L04", "main"), q.SAMPLE), APPROVE]
    raw = controller(plan, tape, case).request()
    with learn(tmp_path, raw, plan) as (reader, port, examples):
        question = data["本卷问题与各方选择"]["问题"]
        assert question in tape.calls[0][1] and question not in raw.decode()
        alt = volume.draft(opened)
        alt["近期行动"][0]["有序行动"][0]["行动"]["描述"] = LINE
        alt["本卷问题与各方选择"]["各方"][0]["代价"] = "整船滞留"
        runner = controller(plan, tape, case, reader=reader, port=port)
        current = plan.db.read(lambda c: c.execute("SELECT MAX(task_id) FROM tasks").fetchone()[0])
        first = mapping(current + 5)
        a, b = (LINE, book.ACT) if first else (book.ACT, LINE)
        doubt = "停航与交账能否同时成立"
        verdict = ballot(a, b, "需复核")
        verdict["取舍"] = "甲乙"[first] + "/P02/" + doubt
        tape.frames = [
            (("P02", "volume"), volume.review(data)),
            APPROVE,
            (("P03", "alternate"), alt),
            (("P02", "volume"), volume.review(alt)),
            (("P09", "main"), verdict),
            (("P02", "volume"), volume.review(data)),
        ]
        with monkeypatch.context() as patch:

            def crash(*args, **kwargs):
                raise RuntimeError("before_commit")

            patch.setattr(runner.plan, "_approve", crash)
            with pytest.raises(RuntimeError, match="before_commit"):
                runner.adopt(lambda _: examples)
        assert not tape.frames
        assert tape.calls[-1][0] == ("P02", "volume") and doubt in tape.calls[-1][1]
        assert LINE not in tape.calls[-1][1]
        with pytest.raises(ValueError, match="alternative_decision_required"):
            runner.plan.adopt()
        receipt = controller(plan, tape, case, reader=reader, port=port).adopt(lambda _: examples)
        assert plan.db.read(lambda c: results(c, receipt.actual)).proposal.model_dump() == data


def test_case_H06_source_question_requires_separate_l07(ready, tmp_path):
    from novel.core.rights import Use
    from novel.library.review import Review
    from novel.planning.alternatives.protocol import mapping
    from tests import test_library_review as review

    plan = book.send(ready, "P01", "main", book.plan())
    case = ready[1]
    tape = Tape()
    tape.frames = [(("L04", "main"), q.SAMPLE), APPROVE]
    raw = controller(plan, tape, case).request()
    with learn(tmp_path, raw, plan) as (reader, port, examples):
        other = book.plan()
        v = other["分卷草案"][0]
        v["经历"] = "停航查账"
        v["关键行动"][0]["行动"]["描述"] = LINE
        report = book.review()
        report["核对项"][1]["原句"] = LINE
        runner = controller(plan, tape, case, reader=reader, port=port)
        first = mapping(runner.next_task() + 4)
        a, b = (LINE, book.ACT) if first else (book.ACT, LINE)
        verdict = ballot(a, b, "需复核")
        verdict["取舍"] = "乙甲"[first] + "/L07/先停航再交账的次序是否借用外书"
        tape.frames = [
            (("P02", "book"), book.review()),
            APPROVE,
            (("P01", "alternate"), other),
            (("P02", "book"), report),
            (("P09", "main"), verdict),
        ]
        with pytest.raises(ValueError, match="source_review_required"):
            runner.adopt(lambda _: examples)
        use = Use(reader.subject, reader.project, "review", Action.COMPARE, review.TARGET)
        grant = replace(
            examples.sources[0].comparison,
            name="独立合读",
            purpose="review",
            rules=tuple(Rule(act, examples.links[0].windows[0], who) for act, who in use.needed()),
        )
        reader.authority.issue(grant)

        def review_issue(issue, windows):
            assert LINE in issue.case.local[0].quote
            answer = review.answer(issue, "未见实质重合")
            answer["影响"] = ["交账"]
            answer["本书依据"][0]["段号"] = issue.case.local[0].spans[0].paragraph
            answer["原作依据"][0]["原句"] = example.TEXT[0]
            tape.frames.append((("L07", "plan"), answer))
            return Review(runner.plan.gateway, reader, use, grant)

        port.checks.review = review_issue
        receipt = runner.adopt(lambda _: examples)
        assert not tape.frames and tape.calls[-1][0] == ("L07", "plan")
        assert (
            plan.db.read(lambda c: ready[0].results(c, receipt.actual)).proposal.model_dump()
            == book.plan()
        )
