"""Reopen one dual-model commission through adopted plans, writing and volume handoff."""

import json
from collections import deque
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

import pytest

from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.core.runtime import Phase
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.budget.window import FlashWindow
from novel.gateway.dispatch import Gateway
from novel.memory.opening import planning
from novel.planning import chapter
from novel.prompts.routes import FLASH, PRO
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from novel.writing.release.projection import project
from ops import story_baseline as road
from ops import story_serial as serial
from ops.reading_cases import Commission
from tests import test_story_intake as script
from tests.test_active_intake import commission as commission
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW
from tests.test_provider_response import DONE, event, sse
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


def _two_volumes(first_end=300):
    direction = script.book.plan()
    v = direction["分卷草案"][0]
    v.update(末章=first_end, 篇幅=first_end * 2500)
    later = deepcopy(v)
    later.update(首章=first_end + 1, 末章=600, 篇幅=(600 - first_end) * 2500)
    later["关键行动"][0]["最迟核对处"] = "第600章"
    v.update(关键行动=[], 交接="到约定渡口")
    direction["分卷草案"].append(later)
    direction["要求落实表"][0].update(起章=600, 止章=600, 准备章位=[2])
    return direction


@pytest.fixture
def staged(commission, monkeypatch, active_evidence, request, tmp_path):
    cfg, rt, _ = commission
    # Only the crossing-viewpoint commission permits leaving the named protagonist.
    variant = getattr(request, "param", None)
    multi = variant == "two_scenes"
    viewpoint = "第三人称" if multi else "第三人称限知，跟随沈禾"
    study_id = {"study": "SYNTHETIC_STUDY", "volume_study": "SYNTHETIC_VOLUME_STUDY"}.get(variant)
    if study_id:
        monkeypatch.setattr(road, "SERIAL_REQUEST", study_id)
    story = Commission(viewpoint, script.FIRST + script.SECOND, script.book.QUOTE)
    cross = variant == "volume_end"
    registered = variant in ("registered", "expired_review") or cross
    originals = set()
    if not registered:
        monkeypatch.setattr(road, "ROAD_VIEWPOINT", story.viewpoint)
        monkeypatch.setattr(road, "ROAD", story)
        monkeypatch.setattr(road, "ORIGINAL", story.digest())
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    now = rt.clock.utc_now()
    queued = deque()
    calls = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.request.book_id != book:
            assert job.request.book_id == tape.alias
            if job.purpose != "probe":
                assert job.schema.key.card == "L05"
                active_evidence(packet.compiled, packet.wire)
                assert "沈禾" not in packet.compiled.user and book not in packet.compiled.user
            return original(self, job, lease, packet, prior)
        assert job.request.book_id == book
        if job.purpose != "probe":
            active_evidence(packet.compiled, packet.wire)
            from novel.core.material import Citation
            from novel.storage.sqlite import sources

            def verify(c):
                for part in packet.compiled.manifest:
                    ref = part.source
                    if part.scope == "external":
                        if variant == "volume_study":
                            assert (job.schema.key.card, job.schema.key.mode) == (
                                "P03",
                                "alternate",
                            )
                        else:
                            assert job.schema.key.card == "W04"
                        assert ref in packet.compiled.reading.citations and part.text == ref.quote
                    elif isinstance(ref, Citation):
                        if job.schema.key.card == "I01":
                            originals.add(ref.source.local_id)
                        original = sources.load(c, store, ref.source, branch=job.request.branch)
                        assert original.verify(ref) == part.text

            self.service.db.read(verify)
            assert all(x not in packet.compiled.user for x in ("柏砚", "井沿", "罗峥"))
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def expect(self, card, mode, value, *required):
            queued.append(((card, mode), value, required))

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            loc, body = envelope["locator"], json.loads(envelope["body"])
            card, model = loc["card"], body["model"]
            calls.append(fingerprint)
            if envelope["context"]["purpose"] == "probe" and card == "L05":
                value = {"决定": "结束取材"}
            elif envelope["context"]["purpose"] == "probe" and card == "B03":
                value = {"决定": "继续"}
            elif envelope["context"]["purpose"] == "probe":
                value = (
                    {"条目": [ALLOW]}
                    if card == "W01"
                    else {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
                )
            else:
                key, value, required = queued.popleft()
                assert all(t in body["messages"][-1]["content"] for t in required)
                assert (card, loc["mode"]) == key
                if variant == "expired_review" and value == "unknown":
                    raise ConnectionError("unknown")
                if variant == "volume_study":
                    text = body["messages"][-1]["content"]
                    self.messages.append((key, text))
                    if card == "P09":
                        value = value(text)
                light = card in {"I01", "I02", "I04", "W01", "V02"} or key == ("L05", "gather")
                assert model == (FLASH if light else PRO)
                if card == "F02":
                    value = value()
                if card == "V02":
                    value = self.checked(loc["step"], value)
                if card == "W04":
                    text = body["messages"][-1]["content"]
                    assert "长篇" in text
                if multi and card in ("P08", "W04") and "追问开船" in required:
                    assert "今夜不走" not in body["messages"][-1]["content"]
                if card == "P01":
                    assert "1500000" in body["messages"][-1]["content"]
            if card in ("W04", "V04"):
                assert body["stream"]
                text = "春雨" if envelope["context"]["purpose"] == "probe" else value
                ref = dict(id="synthetic" + fingerprint[:12])
                return (
                    sse(event(model, text) | ref),
                    sse(event(model, "", "stop", usage=METER) | ref),
                    DONE,
                )
            frame = event(model, encode(value).decode(), "stop", stream=False, usage=METER)
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    with catalog_database(cfg) as cat:
        meter = Accounting(
            Ledger(cat, rt), policies, flash_window=FlashWindow(now, now + timedelta(days=30))
        )
        tape = Tape()
        tape.selector = dict(single=True)
        if variant == "volume_study":
            tape.messages = []

        def run(through, *, send=True, **opts):
            return serial.run(
                cfg, meter, replay=tape, through=through, send=send, **tape.selector, **opts
            )

        with pytest.raises(PermissionError, match="D12_required"):
            run("E14", send=False)
        assert (
            cat.read(lambda c: c.execute("SELECT count(*) FROM confirmations").fetchone()[0]) == 0
        )
        if registered:
            from novel.bootstrap import intake

            outline, listing = tmp_path / "大纲.txt", tmp_path / "清单.json"
            attachment = tmp_path / "设定.txt"
            outline.write_text(story.premise)
            listing.write_text('["设定.txt"]')
            attachment.write_text(story.outline)
            accepted = intake.submit(
                cfg,
                "另一部长篇",
                outline,
                listing,
                tmp_path / "成稿",
                runtime=rt,
                target_chars=1_500_000,
                form="长篇",
                viewpoint=story.viewpoint,
                presentation=road.LAYOUT,
            )
            tape.selector = dict(book_id=accepted["book_id"])
            outline.write_text("受理后这份源文件已经改写。")
            attachment.write_text("附件也不再是当时那一份。")
        initial = run("I01", send=False)
        book = initial["book"]
        if registered:
            assert book == accepted["book_id"]
            assert initial["outline"] == sha256(story.premise.encode()).hexdigest() != road.ORIGINAL
        with pytest.raises(PermissionError, match="D12_required"):
            run("E14", chapter=1)
        store = book_store(cfg, book)
        with pytest.raises(PermissionError, match="D06_required"):
            run("D09")
        assert not calls
        script.commission(tape)
        if not registered:
            # The current serial submits each paragraph as its own I01 batch.
            key, both, _ = queued.popleft()
            third = both["条目"].pop()
            third["局部序号"] = 1
            second = both["段落覆盖"].pop()
            second["条目序号"] = [1]
            queued.appendleft(
                (key, dict(条目=[third], 段落覆盖=[second], 待回查=[]), (script.book.QUOTE,))
            )
            queued.appendleft((key, both, (script.FIRST, script.SECOND)))
        assert run("I01")["stage"] == "D02"
        assert originals == ({1, 2} if registered else {1})
        assert run("I02")["stage"] == "D03"
        if variant == "expired_review":
            yield cfg, book, rt, tape, calls, queued, meter, run
            return
        opened = run("D06")
        assert opened["book"] == book and opened["stage"] == "D06" and not queued
        with book_database(cfg, book) as db:
            service = LeaseService(db, rt)
            snapshot = db.read(lambda c: graph.head(c, book))
            tape.opened = snapshot
            request_id = db.read(
                lambda c: c.execute(
                    "SELECT request_id FROM submissions WHERE book_id=?", (book,)
                ).fetchone()[0]
            )
            assert request_id == (
                "另一部长篇" if registered else (study_id or "ROAD_LONG_DUAL_A") + "_UNIT"
            )
            assert db.read(lambda c: planning(c, snapshot).receipt) == opened["receipt"]
            volume = script.volume.draft(
                (None, (None, (cfg, service, store, None), None, snapshot), None, None),
                2 if cross else 3,
                prep=True,
            )

        count = len(calls)
        with pytest.raises(PermissionError, match="previous_plan_required"):
            run("D12")
        with pytest.raises(PermissionError, match="wrong_recovery_batch"):
            run("D09", reread_length=1)
        assert run("D12", send=False)["stage"] == "D06" and len(calls) == count

        if variant == "future_review":
            yield cfg, book, rt, tape, calls, queued, run
            return

        def interrupt(e):
            if e.phase == Phase.AFTER_COMMIT and e.key.operation == "adopt_volume":
                raise InterruptedError("lost_ack")

        plan = script.one.proposal((volume,))
        if multi:
            (scene,) = plan["场次与候选材料编号"]
            scene.update(视角="全知", 停点="渡口私语")
            plan["场次与候选材料编号"].append(
                dict(scene, 视角="实体1", 停点="追问开船", 候选材料号=["M1"])
            )
        for stage, card, value, mode, report in (
            ("D09", "P01", _two_volumes(2 if cross else 300), "book", script.book.review()),
            ("D10", "P03", volume, "volume", script.volume.review(volume)),
            ("D12", "P07", plan, "chapter", script.one.report(plan)),
        ):
            rt.clock.seconds += 65
            if stage == "D09" and variant == "book_review":
                from novel.gateway.dispatch import DispatchError

                invalid = deepcopy(value)
                invalid["要求落实表"].clear()
                tape.expect(card, "main", invalid)
                with pytest.raises(DispatchError) as error:
                    run(stage)
                assert error.value.diagnostic == "incomplete_plan" and not queued
                assert run(stage, send=False)["stage"] == "D06"
                tape.expect(card, "main", value, "逐项重核", "填表约定")
            else:
                tape.expect(card, "main", value)
            tape.expect("P02", mode, report)
            if stage == "D10":
                with monkeypatch.context() as fault:
                    fault.setattr(rt.clock, "pause", interrupt)
                    with pytest.raises(InterruptedError, match="lost_ack"):
                        run(stage)
                assert not queued
                count = len(calls)
                assert run(stage)["stage"] == "D10" and len(calls) == count
            status = run(stage)
            assert status["book"] == book and status["stage"] == stage and not queued
            count = len(calls)
            assert run(stage) == run("D12", send=False) == status
            assert len(calls) == count
            if variant == "volume_study" and stage == "D09":
                tape.messages.clear()
                yield cfg, book, store, meter, tape, calls, queued, volume
                return
        assert status["volumes"] == 2 and status["volume"] == status["chapter"] == 1
        assert status["next_role"] == "P08" and not status["terminal"]
        yield cfg, book, store, meter, tape, calls, queued


@pytest.mark.parametrize("staged", ["expired_review"], indirect=True)
def test_case_D04_expired_review_registered_serial_restores_only_one_step(staged):
    from dataclasses import replace

    from novel.gateway.dispatch import DispatchError

    cfg, book, rt, tape, calls, queued, meter, run = staged
    key, value, required = queued[0]
    assert key == ("I03", "compare")
    bad = deepcopy(value)
    bad["逐项核对"].pop()
    queued.appendleft((key, "unknown", required))
    queued.appendleft((key, bad, required))
    with pytest.raises(DispatchError, match="schema_error"):
        run("D06")
    with pytest.raises(ConnectionError, match="unknown"):
        run("D06")
    pin, count = calls[-1], len(calls)
    frozen = meter.ledger.balance(book)
    assert frozen.held > 0
    rt.clock.seconds += 610
    checkpoint = run("D06", send=False)
    assert checkpoint["stage"] == "D03"
    assert checkpoint["verification"] == dict(receipts=0, pending=((1, "compare"),))
    with pytest.raises(PermissionError, match="unreconciled"):
        run("D06")
    with pytest.raises(PermissionError, match="recovery_scope"):
        run("D06", expired_review=pin)
    assert len(calls) == count and meter.ledger.balance(book) == frozen
    recovered = serial.run(
        cfg,
        replace(meter, replace_unknown=True),
        replay=tape,
        book_id=book,
        through="D06",
        send=True,
        expired_review=pin,
    )
    assert recovered["stage"] == "D04" and recovered["recovered"] == 1
    assert len(calls) == count + 1 and calls[-1] != pin
    assert run("D06", send=False)["verification"] == dict(receipts=1, pending=())
    assert run("D06")["stage"] == "D06" and not queued
    assert meter.ledger.balance(book).held == frozen.held
    assert run("D06", send=False)["stage"] == "D06"


def test_case_D09_future_transfer_keeps_other_duties_and_conditions():
    from novel.gateway.dispatch.outline import transferred
    from novel.planning.book.protocol import Proposal, Review, revision

    plan = _two_volumes()
    actions = plan["分卷草案"][1]["关键行动"]
    other = script.book.step("验签", deadline="第600章", result=("验签",))
    dep = dict(引用="结果:交账:1", 条件="已取得回执")
    other.update(依据=["拟议"], 前提=[[dep]])
    actions.append(other)
    old = Proposal.model_validate(plan)
    data = script.book.review()
    data["核对项"].append(
        dict(data["核对项"][-1], 编号=2, 计划落点="验签", 原句="在渡口验签", 判定="缺口")
    )
    data.update(结论="定点改计划")
    data["处理范围"].update(受影响行动=[2], 最小改处="明确回执")
    verdict = Review.model_validate(data)
    moved = transferred(plan)
    assert old.model_dump() == plan
    proposal = Proposal.model_validate(moved)
    revision(old, verdict, proposal, future=True)
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, verdict, proposal)
    moved["分卷草案"][1]["关键行动"][0]["预期结果"][0]["场合"] = "内室"
    with pytest.raises(ValueError, match="revision_scope"):
        revision(old, verdict, Proposal.model_validate(moved), future=True)
    other["前提"].append([dict(dep)])
    assert transferred(plan) is None
    other["前提"] = [[dict(dep, 引用="记录1")]]
    assert transferred(plan) is None


@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
def test_case_D09_future_review_reindexes_only_failed_diagnosis(staged, monkeypatch):
    from novel.gateway.dispatch import DispatchError
    from novel.planning.book import BookPlan

    cfg, book, rt, tape, calls, queued, run = staged
    plan = _two_volumes()
    # Three edges, two of them on the same action. None is an opening fact.
    actions = plan["分卷草案"][1]["关键行动"]
    plan["要求落实表"][0].update(起章=301, 止章=320)
    actions[0]["最迟核对处"] = "第320章"
    review = script.book.review()
    for number, (name, depends) in enumerate((("查异", ["交账"]), ("追回", ["交账", "查异"])), 2):
        row = script.book.step(name, deadline="第600章", result=(name,))
        row.update(
            依据=["拟议"], 前提=[[dict(引用=f"结果:{n}:1", 条件=n + "完成") for n in depends]]
        )
        actions.append(row)
        review["核对项"].append(
            dict(review["核对项"][1], 编号=number, 计划落点=name, 原句=row["行动"]["描述"])
        )
    fix = deepcopy(review)
    fix["核对项"][2]["判定"] = fix["核对项"][3]["判定"] = "缺口"
    fix.update(结论="定点改计划")
    fix["处理范围"].update(受影响行动=[1, 2, 3], 最小改处="保留三条依赖，清除重复使用条件")
    legacy = BookPlan._job

    def old(self, task, scope, inputs, turns):
        if scope.get("diagnose"):
            scope.pop("indexed", None)
        return legacy(self, task, scope, inputs, turns)

    rt.clock.seconds += 65
    tape.expect("P01", "main", plan)
    tape.expect("P02", "book", dict(fix, 核对项=fix["核对项"][:-1]))
    with monkeypatch.context() as m:
        m.setattr(BookPlan, "_job", old)
        with pytest.raises(DispatchError) as error:
            run("D09")
        assert error.value.diagnostic == "incomplete_review"
    bad = deepcopy(fix)
    bad["处理范围"]["受影响行动"] = [2]
    tape.expect("P02", "book", bad)
    with pytest.raises(DispatchError) as error:
        run("D09")
    assert error.value.diagnostic == "unreported_action"
    count = len(calls)
    assert run("D09", send=False)["stage"] == "D06" and len(calls) == count
    supplement = deepcopy(fix)
    for row in fix["核对项"]:
        row["原句"] = f"引证{row['类别']}{row['编号']}"
    read = deepcopy(fix)
    read["结论"] = "待补证"
    for row in read["核对项"][2:]:
        row["判定"] = "待查"
    read["处理范围"]["待查事项"] = [1]
    tape.expect("P02", "book", read, "引证行动3", "结果:交账:1", "结果:查异:1")

    # Simulate an interruption after enrolling the child, before its first call.
    def interrupt(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "book_index":
            raise InterruptedError("child_enrolled")

    with monkeypatch.context() as fault:
        fault.setattr(rt.clock, "pause", interrupt)
        with pytest.raises(InterruptedError, match="child_enrolled"):
            run("D09")
    assert len(calls) == count
    supplement["核对项"][2]["判定"] = "成立"
    supplement["处理范围"]["受影响行动"] = [3]
    tape.expect("P02", "book", supplement, "结果:查异:1")
    broken = deepcopy(plan)
    broken["分卷草案"][1]["关键行动"][2]["前提"] = []
    tape.expect("P01", "replan", broken)
    with pytest.raises(DispatchError) as error:
        run("D09")
    assert error.value.diagnostic == "lost_prerequisite" and not queued
    assert run("D09", send=False)["stage"] == "D06"
    updated = deepcopy(plan)
    changed = updated["分卷草案"][1]["关键行动"]
    for row in changed[1:]:
        for edge in row["前提"][0]:
            edge["条件"] = "无"
    changed[0]["预期结果"][0]["完成标准"] += " 同时须满足：交账完成"
    changed[1]["预期结果"][0]["完成标准"] += " 同时须满足：查异完成"
    tape.expect("P01", "replan", updated, "保留三条依赖", "不可删除", "同时须满足：查异完成")
    tape.expect("P02", "book", review, "原前提", "查异完成")
    assert run("D09")["stage"] == "D09" and not queued
    with book_database(cfg, book) as db:
        from novel.planning.book.ledger import history

        turns = db.read(lambda c: history(c, book))
        assert [t.decision["next"] for t in turns] == [
            "pending",
            "read",
            "replan",
            "review",
            "comparison",
        ]
        assert "review_parent" not in turns[2].scope and "prior_packet" not in turns[2].scope
        assert turns[1].value.核对项[3].原句 == actions[2]["行动"]["描述"]
        assert (
            turns[3].value.actions()[0].预期结果[0].完成标准
            == changed[0]["预期结果"][0]["完成标准"]
        )
        assert len(turns[3].value.actions()[2].前提[0]) == 2
        parent = turns[1].scope["review_parent"]
        assert db.read(lambda c: graph.current(c, book, parent))["state"] == "done"
        assert db.read(
            lambda c: [
                r[0]
                for r in c.execute(
                    "SELECT status FROM dispatch_replies WHERE task_id=? ORDER BY attempt",
                    (parent,),
                )
            ]
        ) == ["schema_error", "schema_error"]
    count = len(calls)
    assert run("D09")["stage"] == "D09" and len(calls) == count


@pytest.mark.parametrize("staged", ["book_review"], indirect=True)
def test_case_D09_rejected_outline_reopens_with_same_duties(staged):
    cfg, book, _, _, _, _, queue = staged
    with book_database(cfg, book) as db:
        assert db.read(lambda c: graph.head(c, book)).plan and not queue


def test_case_D09_book_case_D10_window_case_D12_active_serial_staged_planning_to_writer(staged):
    cfg, book, store, _, tape, *_ = staged
    with book_database(cfg, book) as db:
        head = db.read(lambda c: graph.head(c, book))
        assert head.last_chapter == 0 and head.memory == tape.opened.memory
        approved = db.read(lambda c: chapter.results(c, head))
        volume = approved.position.volume
        (duty,) = volume.book.proposal.要求落实表
        assert duty.原句 == script.book.QUOTE and duty.起章 == duty.止章 == 600
        (action,) = volume.book.proposal.分卷草案[1].关键行动
        (result,) = action.预期结果
        assert result.完成标准 == "许川收到原账册" and list(result.受众) == ["拟议人物:许川"]
        assert volume.window == (1, 2, 3) and approved.chapter == 1
        assert not approved.position.requirements
        receipts = db.read(
            lambda c: list(
                c.execute(
                    """SELECT operation,CAST(receipt_id AS TEXT) FROM receipts WHERE book_id=?
            AND operation IN ('adopt_book','adopt_volume','adopt_chapter')""",
                    (book,),
                )
            )
        )
        assert len(receipts) == 3 and dict(receipts) == {
            "adopt_book": volume.book.receipt,
            "adopt_volume": volume.receipt,
            "adopt_chapter": approved.receipt,
        }
        task = db.read(lambda c: project(c, store, head, approved))
        assert task.start == script.FIRST and task.viewpoint == "沈禾"
        assert "查清1号船" in task.mandatory
        assert all(result.完成标准 not in block.text for block in task.writer_blocks)


@pytest.fixture
def observed_entry(staged, monkeypatch):
    from dataclasses import replace

    from novel.verify import review
    from ops import story_chapter as chapter_entry
    from tests import test_review_flow as flow

    _, book, store, _, tape, *_ = staged
    paired = {}
    assemble = chapter_entry.assemble

    def observe(config, service, authority, *args, **kwargs):
        # Observe the real callback rather than granting the entire test book.
        def lookup(req, block, who, purpose):
            pin = authority.lookup(req, block, who, purpose)
            if pin and who.role == "F02" and block.scope != "repair":
                assert block.scope == "private" and block.cutoff == req.expected.last_chapter == 2
                assert not authority.lookup(req, replace(block, scope="visible"), who, purpose)
                assert not authority.lookup(req, replace(block, cutoff=1), who, purpose)
                assert not authority.lookup(req, block, replace(who, role="W04"), purpose)
            if pin and purpose == "writer":
                assert req.run_id == "planning" and req.book_id == book
                action = "V04" if req.request_id.startswith("返修") else "W04"
                if action == "V04":
                    assert block.scope in ("visible", "draft")
                else:
                    assert block.scope == "visible"
                paired.setdefault((action, req.fingerprint, hash(block)), set()).add(who.role)
                assert not authority.lookup(req, block, replace(who, role="P01"), purpose)
                assert not authority.lookup(req, replace(block, scope="private"), who, purpose)
            return pin

        story = assemble(config, service, replace(authority, lookup=lookup), *args, **kwargs)

        def checked(step, choice):
            current = story.gateway.committer.current()
            plan = service.db.read(lambda c: chapter.results(c, current))
            audit = review.Audit(
                story.gateway,
                store,
                story.receivers["V02"],
                current,
                plan.task,
                profiles=story.profiles["V02"],
                semantic=story.receivers["V06"],
            )
            packet = audit.packet(step)
            reply = flow.samples.comparison(packet)
            if callable(choice):
                choice(packet, reply)
            if choice == "repair":
                problem = next(i for i in packet.issues if i.kind == "结果")
                row = reply["逐项裁定"][problem.id - 1]
                row.pop("阅读疑点")
                row.update(
                    判定="返修正文",
                    已查范围=row["范围"],
                    最小范围=row["范围"],
                    欠缺条件="尚未查到二号船。",
                    通过条件="须在渡口查验原账册，查清二号船。",
                )
            return reply

        tape.checked = checked
        return story

    monkeypatch.setattr(chapter_entry, "assemble", observe)

    return paired


@pytest.mark.parametrize("staged", ["two_scenes"], indirect=True)
def test_case_E01_join_case_E03_review_case_E14_active_two_scenes(
    staged, observed_entry, monkeypatch
):
    from novel.memory import continuity
    from novel.memory.replay import Replay
    from tests import test_review_flow as flow
    from tests import test_scene_evidence as scenes
    from tests.continuation_fixtures import action

    cfg, book, store, meter, tape, calls, queue = staged
    tape.runtime.clock.seconds += 65
    first = "沈禾翻开原账册，当着许川的面查验名册，查清1号船已靠过岸。"
    row = action(first, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    row["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    _, leave, said = scenes.reply(1)["变化"]
    body = first + "\n" + scenes.FIRST.split("\n", 1)[1]
    tape.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从沈禾持有原账册写起，跟随全知，让沈禾当着许川查验名册，查清1号船，写到渡口私语。"
        ),
    )
    tape.expect("W01", "main", {"条目": [ALLOW]})
    tape.expect("W04", "main", body)
    tape.expect("V01", "scene", flow.pickup.answer(row, leave, said, coverage=(1, 2, 3)))
    tape.expect(
        "P08",
        "main",
        dict(给主笔的任务="从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。"),
        "查清1号船",
        "追问开船",
    )
    tape.expect("W01", "main", {"条目": [ALLOW]})
    made = "沈禾折了根芦管，削成一支芦哨，塞进怀里。"
    second = made + "\n" + scenes.SECOND
    whistle = action(made, "沈禾", "芦哨", "取得", "已持有", "取得芦哨")
    whistle["前态"] = "新制"
    whistle["附项"]["地点"] = "桥头"
    (asked,) = scenes.reply(2)["变化"]
    asked["引句"] = [scenes.quote(scenes.SECOND, 2)]

    def review_whistle(packet, reply):
        # The two V01 packets use scene-local coordinates. Review one assembled
        # chapter and link the unplanned physical object only at its real debut.
        assert len(packet.changes) == 5
        actual = packet.changes[4]
        assert actual.source.quote == made and actual.source.spans[0].paragraph == 4
        issue = next(x for x in packet.issues if x.kind == "变化" and x.changes == (4,))
        reply["逐项裁定"][issue.id - 1]["依据"].append(
            dict(类型="登场", 编号=4, 首次变化号=4, 原称="芦哨", 类别="物件", 角色="对象")
        )

    tape.expect("W04", "main", second, "查清1号船", "追问开船")
    tape.expect("V01", "scene", flow.pickup.answer(whistle, asked, coverage=(1, 2)), made)
    tape.expect("V02", "compare", review_whistle, made)
    status = serial.run(cfg, meter, replay=tape, single=True, through="E14", chapter=1, send=True)
    assert status["locked"] == 1 and not queue
    with book_database(cfg, book) as db:
        state = Replay(LeaseService(db, tape.runtime), store).resume()
        assert (
            state.frames[0].version.text.sha256
            == sha256((body + "\n" + second).encode()).hexdigest()
        )
        assert state.stage == "impact"
        history = db.read(
            lambda c: continuity.read(c, store, state.snapshot, receipt=state.receipt.receipt_id)
        )
        token = history.entity("拟议物件:芦哨")
        assert token and history.holding(token, 1).row.source.quote == made
        assert history.holding(2, 1).action == "持有"
        db.write(
            lambda c: graph.block(c, book, state.task, "unproved_premise", "recheck_dependencies")
        )
    assert len({key for author, key, _ in observed_entry if author == "W04"}) == 2
    from ops import story_chapter as entry

    monkeypatch.setattr(entry, "assemble", lambda *_a, **_k: pytest.fail("blocked_must_not_probe"))
    count = len(calls)
    pending = serial.run(cfg, meter, replay=tape, single=True, through="E14", chapter=2, send=True)
    assert pending["stage"] == "E14_pending" and pending["locked"] == 1
    assert (
        pending["blocked"] == "unproved_premise"
        and pending["resume_when"] == "recheck_dependencies"
    )
    assert pending["receipt"] == status["receipt"] and len(calls) == count


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        (dict(single=False, chapter=1), "wrong_chapter_scope"),
        (dict(through="D12", chapter=1), "wrong_chapter_scope"),
        (dict(chapter=True), "chapter_required"),
        (dict(chapter=0), "chapter_required"),
        (dict(chapter=1, only=1, limit=1), "wrong_independent_batch"),
    ],
)
def test_case_E14_active_chapter_scope(options, reason):
    opts = dict(single=True, through="E14", send=True)
    with pytest.raises(PermissionError, match=reason):
        serial.run(None, None, **(opts | options))


def _opening_scene(tape):
    from tests import test_review_flow as flow
    from tests.continuation_fixtures import action, line

    tape.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。"
        ),
    )
    tape.expect("W01", "main", {"条目": [ALLOW]})
    tape.expect("W04", "main", line(1), "查清1号船")
    row = action(line(1), "沈禾", "原账册", "查验", "已查清", "查清1号船")
    row["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    tape.expect("V01", "main", flow.pickup.answer(row))
    tape.expect("V02", "compare", None)


@pytest.mark.parametrize("staged", ["registered"], indirect=True)
def test_case_E14_registered_commission_reopens_with_attachment(
    staged, monkeypatch, observed_entry
):
    _reopen(staged, monkeypatch, observed_entry)
    with catalog_database(staged[0]) as cat:
        assert (
            cat.read(lambda c: c.execute("SELECT count(*) FROM confirmations").fetchone()[0]) == 1
        )


def test_case_D13_release_case_D14_draft_case_E14_active_first_lock_after_staged_reopen(
    staged, monkeypatch, observed_entry
):
    _reopen(staged, monkeypatch, observed_entry, lose_candidate=True)


def _reopen(staged, monkeypatch, observed_entry, *, lose_candidate=False):
    from novel.memory.replay import Replay
    from tests.continuation_fixtures import line
    from tests.test_story_draft import enqueue_successor

    cfg, book, store, meter, tape, calls, queue = staged
    assert cfg.space == "replay"
    rt = tape.runtime
    rt.clock.seconds += 65

    def run(n=None, *, send=True):
        return serial.run(
            cfg, meter, replay=tape, through="E14", chapter=n, send=send, **tape.selector
        )

    count = len(calls)
    with pytest.raises(PermissionError, match="chapter_required"):
        run()
    with pytest.raises(PermissionError, match="chapter_gap"):
        run(2)
    before = run(send=False)
    assert before["stage"] == "D12" and before["locked"] == 0 and before["next_role"] == "P08"
    assert len(calls) == count

    from ops import story_chapter as chapter_entry

    paired = observed_entry

    def restored():
        with book_database(cfg, book) as db:
            state = Replay(LeaseService(db, rt), store).resume()
            assert db.read(lambda c: graph.head(c, book)) == state.snapshot
            return state

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise InterruptedError("lost_lock_ack")

    _opening_scene(tape)

    if lose_candidate:

        def stop_after_draft(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == "candidate_handoff":
                raise InterruptedError("lost_candidate_ack")

        with monkeypatch.context() as fault:
            fault.setattr(rt.clock, "pause", stop_after_draft)
            with pytest.raises(InterruptedError, match="lost_candidate_ack"):
                run(1)
        # Only the approved draft exists. Restart with no second P08, W01 or W04 reply.
        assert [key for key, _, _ in queue] == [("V01", "main"), ("V02", "compare")]
        assert paired and all(readers == {"W01", "W04"} for readers in paired.values())
        with book_database(cfg, book) as db:
            draft = db.read(lambda c: graph.head(c, book))
            assert draft.memory == tape.opened.memory and draft.last_chapter == 0
        rt.clock.seconds += 65

    # The first process lost its acknowledgement after the transaction committed.
    with monkeypatch.context() as fault:
        fault.setattr(rt.clock, "pause", interrupt)
        with pytest.raises(InterruptedError, match="lost_lock_ack"):
            run(1)
    count = len(calls)
    state = restored()
    receipt = state.receipt
    assert receipt.operation == "lock" and receipt.actual.last_chapter == 1
    assert receipt.actual.memory == tape.opened.memory + 1 and not queue
    with monkeypatch.context() as noop:
        noop.setattr(
            chapter_entry, "assemble", lambda *_a, **_k: pytest.fail("unexpected_assembly")
        )
        status = run(1)
        assert (
            status == run(send=False)
            and status["receipt"] == receipt.receipt_id
            and status["locked"] == 1
        )
        with pytest.raises(PermissionError, match="chapter_gap"):
            run(3)
        noop.setattr(chapter_entry, "latest_prefix", lambda *_: {"operation": "prefix_goal"})
        with pytest.raises(PermissionError, match="not_dispatched"):
            run(2)
    assert len(calls) == count
    for n in (2, 3):
        rt.clock.seconds += 65
        prior = state.frames
        with book_database(cfg, book) as db:
            opening = (
                None,
                (None, (cfg, LeaseService(db, rt), store, None), None, tape.opened),
                None,
                None,
            )
            enqueue_successor(tape, opening, prior[-1], n, repair=(n == 2))
        status = run(n)
        assert not queue and status["locked"] == n and status["stage"] == "E14"
        state = restored()
        assert state.snapshot.last_chapter == n and state.stage == "impact"
        assert state.frames[:-1] == prior and not state.frames[-1].terminal
        count = len(calls)
        assert run(n) == run(send=False) == status and len(calls) == count
        assert restored().frames == state.frames
    assert paired and all(readers == {author, "W01"} for (author, _, _), readers in paired.items())
    assert len({key for author, key, _ in paired if author == "W04"}) == 3
    assert len({key for author, key, _ in paired if author == "V04"}) == 1
    assert state.frames[1].version.text.sha256 == sha256(line(2).encode()).hexdigest()


@pytest.mark.parametrize(
    "options",
    [
        dict(through="E14", chapter=2, prefix_target=10),
        dict(through="D09", prefix_target=10),
        dict(through="N12", chapter=2),
        dict(through="N12", prefix_target=True),
        dict(through="N12", prefix_target=0),
        dict(through="N12", prefix_target=25, send=False),
        dict(through="N12", prefix_target=25, single=False),
    ],
)
def test_case_N12_active_prefix_scope(options):
    with pytest.raises(PermissionError, match="wrong_prefix_scope"):
        serial.run(None, None, **(dict(single=True, send=True) | options))


def _check_prefix(result, book, volumes):
    from pathlib import Path

    from tests.continuation_fixtures import line

    path = Path(result["directory"])
    text = (path / "正文.txt").read_text()
    manifest = json.loads((path / "版本清单.json").read_bytes())
    assert result["book"] == book and manifest["version"] == result["version"]
    assert manifest["status"] == "未完" and "墨汁洒了" not in text
    assert [(r["chapter"], r["volume"]) for r in manifest["chapters"]] == list(
        enumerate(volumes, 1)
    )
    for n in range(1, len(volumes) + 1):
        assert text.count(line(n)) == 1


@pytest.mark.parametrize("staged", [None, "registered"], indirect=True)
def test_case_N12_active_prefix_rebinds_at_each_lock(staged, monkeypatch, observed_entry):
    from novel.core.length import count
    from novel.delivery.prefix import PrefixDelivery
    from novel.memory.replay import Replay
    from ops import story_chapter as entry
    from tests.continuation_fixtures import line
    from tests.test_story_draft import enqueue_successor

    cfg, book, store, meter, tape, calls, queue = staged
    rt = tape.runtime
    words = sum(count(line(n)) for n in (1, 2, 3))
    target = words + 5

    def prefix(*, goal=None, send=True):
        return serial.run(
            cfg, meter, replay=tape, through="N12", send=send, prefix_target=goal, **tape.selector
        )

    def ordinary(n):
        return serial.run(
            cfg, meter, replay=tape, through="E14", chapter=n, send=True, **tape.selector
        )

    count_before = len(calls)
    with pytest.raises(PermissionError, match="ordinary_lock_required"):
        prefix(goal=target)
    assert len(calls) == count_before
    rt.clock.seconds += 65
    _opening_scene(tape)
    assert ordinary(1)["locked"] == 1
    before = len(calls)
    assert prefix(send=False)["words"] == count(line(1)) and len(calls) == before
    sessions = []
    resumed = []
    authorize = entry._authority

    def witness(service, data, original, pages, **kwargs):
        n = len(pages) + 1
        assert original[2].last_chapter == n - 1 and n in (2, 3)
        if queue:
            # Reopen after the rolling adoption. P07 and later replies are still waiting.
            assert sessions == [2] and n == 2 and queue[0][0] == ("P07", "main")
            resumed.append(n)
            return authorize(service, data, original, pages, **kwargs)
        assert not queue
        sessions.append(n)
        opening = (None, (None, (cfg, service, data, None), None, tape.opened), None, None)
        enqueue_successor(tape, opening, pages[-1], n, repair=n == 2)
        return authorize(service, data, original, pages, **kwargs)

    def lost(e):
        if (
            e.phase == Phase.AFTER_COMMIT
            and e.key.operation == "adopt_volume"
            and sessions == [2]
            and not resumed
        ):
            raise InterruptedError("lost_rolling_acceptance")
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "lock" and sessions == [2, 3]:
            raise InterruptedError("lost_third_lock")

    rt.clock.seconds += 65
    with monkeypatch.context() as fault:
        fault.setattr(entry, "_authority", witness)
        fault.setattr(rt.clock, "pause", lost)
        with pytest.raises(InterruptedError, match="lost_rolling_acceptance"):
            prefix(goal=target)
        rt.clock.seconds += 65
        with pytest.raises(InterruptedError, match="lost_third_lock"):
            prefix(goal=target)
    assert not queue and sessions == [2, 3] and resumed == [2]
    cutoff = len(calls)
    with pytest.raises(PermissionError, match="not_dispatched"):
        ordinary(4)
    with pytest.raises(ValueError, match="changed_target"):
        prefix(goal=target + 1)
    rt.clock.seconds += 65
    with monkeypatch.context() as no_model:
        no_model.setattr(
            entry, "assemble", lambda *a, **kw: pytest.fail("paused run reached models")
        )
        result = prefix()
        assert (
            result["stage"] == "N12_paused" and result["locked"] == 3 and result["words"] == words
        )
        assert prefix(goal=target + 100) == result
        assert prefix(send=False)["blocked"] == "prefix_review"
    assert len(calls) == cutoff
    _check_prefix(result, book, (1, 1, 1))
    with book_database(cfg, book) as db:
        service = LeaseService(db, rt)
        state = Replay(service, store).resume()
        assert not state.frames[-1].terminal and len(state.frames) == 3
        port = PrefixDelivery(service, store)
        with pytest.raises(ValueError, match="confirmation_required"):
            port.resume(3, result["version"], accepted=True, proceed=False)
        assert port.collect(3).receipt == result["receipt"]
        port.resume(3, result["version"], accepted=True, proceed=True)
    ready = prefix(send=False)
    assert ready["locked"] == 3 and "blocked" not in ready and len(calls) == cutoff
    assert len({k for role, k, _ in observed_entry if role == "W04"}) == 3


@pytest.mark.parametrize("staged", ["volume_end"], indirect=True)
def test_case_D11_ordinary_case_K01_active_boundary_case_N12_next_volume(
    staged, monkeypatch, observed_entry
):
    _volume_boundary(staged, monkeypatch, "resume")


@pytest.mark.parametrize("staged", ["volume_end"], indirect=True)
@pytest.mark.parametrize("case", ["doubt", "pause"])
def test_case_K01_active_boundary_without_successor(staged, monkeypatch, observed_entry, case):
    _volume_boundary(staged, monkeypatch, case)


def _volume_boundary(staged, monkeypatch, case):
    from novel.core.length import count
    from novel.memory.replay import Replay
    from novel.planning.handoff import ledger
    from tests.continuation_fixtures import line
    from tests.test_story_draft import enqueue_successor
    from tests.test_volume_handoff import reply

    cfg, book, store, meter, tape, calls, queue = staged
    rt = tape.runtime

    def run(stage="N12", **opts):
        return serial.run(
            cfg, meter, replay=tape, through=stage, send=True, **tape.selector, **opts
        )

    rt.clock.seconds += 65
    _opening_scene(tape)
    assert run("E14", chapter=1)["locked"] == 1 and not queue
    goal = sum(count(line(i)) for i in range(1, 4)) + 5
    with book_database(cfg, book) as db:
        service = LeaseService(db, rt)
        state = Replay(service, store).resume()
        opening = (None, (None, (cfg, service, store, None), None, tape.opened), None, None)
        enqueue_successor(tape, opening, state.frames[-1], 2)
        # Both chapters were adopted together. There is no rolling refill at this volume end.
        assert queue.popleft()[0] == ("P03", "rolling")
        assert queue.popleft()[0] == ("P02", "volume")

    def answer():
        with book_database(cfg, book) as db:
            draft = db.read(
                lambda c: reply(ledger.state(c, store, graph.head(c, book)).turn(1).unit)
            )
            if case == "doubt":
                proof = draft["人物选择及后果"][0]["依据"][-1]
                draft["待核实"] = [dict(疑点="看到船号的究竟是谁？", 原因="误认", 依据=proof)]
            return draft

    if case == "pause":
        rt.clock.seconds += 65
        result = run(prefix_target=count(line(1)) + count(line(2)) + 1)
        assert not queue and result["stage"] == "N12_paused" and result["locked"] == 2
        n = len(calls)
        assert run() == result and len(calls) == n
        return
    tape.expect("F02", "main", answer, "查清1号船")
    if case == "doubt":
        rt.clock.seconds += 65
        result = run(prefix_target=goal)
        assert result["stage"] == "N12_pending" and result["blocked"] == "unresolved_handoff"
        assert result["next_role"] == "F02" and result["locked"] == 2 and not queue
        n = len(calls)
        assert run() == result and len(calls) == n
        with book_database(cfg, book) as db:
            assert db.read(lambda c: ledger.state(c, store, graph.head(c, book)).final.referrals)
        return

    def interrupt(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "handoff":
            raise InterruptedError("lost_handoff_ack")

    rt.clock.seconds += 65
    with monkeypatch.context() as fault:
        fault.setattr(rt.clock, "pause", interrupt)
        with pytest.raises(InterruptedError, match="lost_handoff_ack"):
            run(prefix_target=goal)
    assert not queue

    # A recovered handoff cannot bypass a new billing or source hold.
    from dataclasses import replace
    from types import SimpleNamespace

    balance = meter.ledger.balance(book)
    n = len(calls)
    with monkeypatch.context() as fault:
        fault.setattr(Ledger, "balance", lambda *_: replace(balance, held=1))
        with pytest.raises(PermissionError, match="unreconciled"):
            run()
    from ops.story_chapter import run_prefix

    cfg_args = dict(send=True, permit=None, replay=tape)
    with serial._book(cfg, meter, False, book, True) as (service, files, original, _):
        # No outbound client or permit exists. A live label alone must hit the
        # same gateway scope check at this restored P03 as at ordinary chapters.
        with pytest.raises(PermissionError, match="wrong_scope"):
            run_prefix(
                SimpleNamespace(space="live"),
                meter,
                service,
                files,
                original,
                send=True,
                permit=None,
                replay=None,
            )
        with pytest.raises(PermissionError, match="wrong_study_book"):
            run_prefix(
                cfg,
                meter,
                service,
                files,
                original,
                study=SimpleNamespace(reader=SimpleNamespace(project="另一书")),
                **cfg_args,
            )
    assert len(calls) == n

    def receipts(c):
        return [
            str(x[0])
            for x in c.execute(
                "SELECT receipt_id FROM receipts WHERE book_id=? AND operation='handoff'", (book,)
            )
        ]

    with book_database(cfg, book) as db:
        service = LeaseService(db, rt)
        state = Replay(service, store).resume()
        assert state.stage == "P03" and len(state.frames) == 2
        (receipt,) = db.read(receipts)
        opening = (None, (None, (cfg, service, store, None), None, tape.opened), None, None)
        enqueue_successor(tape, opening, state.frames[-1], 3)
        data = script.volume.draft(opening, 5, prep=True)
        data.update(
            近期行动=data["近期行动"][2:],
            远期条件=[dict(责任号=1, 准备结果="原册完好带到渡口", 最迟核对章=600)],
            真实起点=dict(来源="交接", 收据=receipt, 依据记录=[2], 依据原句=[line(2)]),
        )
        report = script.volume.review(data)
        assert report["核对项"][0]["原句"] == script.book.QUOTE
        report["处理范围"]["适用范围"] = "第2卷"
        assert queue[0][0] == ("P03", "rolling") and queue[1][0] == ("P02", "volume")
        queue[0] = ("P03", "main"), data, ("卷末实证", line(2))
        queue[1] = ("P02", "volume"), report, (line(2),)
        # This is the last volume, not yet the last chapter.
        ordinary = script.closing.propose("继续普通章")
        ordinary["必要结果"][0].update(最早章=600, 最晚章=600)
        ordinary.update(必要前提=[], 终章责任=[])
        queue.insert(2, (("F03", "main"), ordinary, (line(2),)))
        queue.insert(3, (("P02", "closing"), script.closing.review(), (line(2),)))
    rt.clock.seconds += 65

    def lost_volume(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "adopt_volume":
            raise InterruptedError("lost_next_volume_ack")

    with monkeypatch.context() as fault:
        fault.setattr(rt.clock, "pause", lost_volume)
        with pytest.raises(InterruptedError, match="lost_next_volume_ack"):
            run()
    assert queue[0][0] == ("F03", "main")
    rt.clock.seconds += 65
    result = run()
    assert not queue and result["locked"] == 3 and result["stage"] == "N12_paused"
    _check_prefix(result, book, (1, 1, 2))
    n = len(calls)
    assert run() == result and len(calls) == n
    with book_database(cfg, book) as db:
        state = Replay(LeaseService(db, rt), store).resume()
        from novel.verify import titles

        assert db.read(receipts) == [receipt]
        closing = db.read(
            lambda c: list(
                c.execute(
                    "SELECT step,response FROM closing_steps WHERE book_id=? ORDER BY step", (book,)
                )
            )
        )
        assert [row[0] for row in closing] == [1, 2]
        assert json.loads(closing[0][1])["决定"] == "继续普通章"
        assert closing[1][1] and not state.frames[-1].terminal
        assert not db.read(
            lambda c: c.execute(
                "SELECT 1 FROM terminal_permits WHERE book_id=?", (book,)
            ).fetchone()
        )
        directory = db.read(lambda c: titles.directory(c, book))
        assert [e.number for e in directory if e.kind == "volume"] == [1, 2]
        assert [e.number for e in directory if e.kind == "chapter"] == [1, 2, 3]
        assert [(f.volume, f.chapter) for f in state.frames] == [(1, 1), (1, 2), (2, 3)]
        assert state.frames[-1].version.text.sha256 == sha256(line(3).encode()).hexdigest()
