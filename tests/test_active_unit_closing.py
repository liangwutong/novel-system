"""E12. The named book goes through the registered dual-model gateway with synthetic replies."""

import json
from collections import deque
from dataclasses import replace
from pathlib import Path

import pytest

from novel.book import STORY_UNIT
from novel.bootstrap import intake
from novel.bootstrap.database import catalog_database
from novel.core.runtime import Phase
from novel.delivery.check import manifest
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import Gateway
from novel.planning import chapter
from novel.prompts.routes import FLASH, PRO
from novel.verify import review
from novel.verify.ending import materials
from novel.workflow import graph
from ops import story_chapter, story_serial
from tests import test_delivery_check as delivery
from tests import test_release as public
from tests import test_review_flow as flow
from tests import test_story_intake as script
from tests import test_terminal_protocol as terminal
from tests.test_active_intake import commission as commission
from tests.test_flash_wire import METER
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_provider_response import DONE, event, sse
from tests.test_transfer import action
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


class Tape:
    def __init__(self, runtime):
        self.runtime = runtime
        self.calls = []
        self.queue = deque()

    def expect(self, card, mode, answer, *snippets):
        self.queue.append(((card, mode), answer, snippets))

    def _review(self, card, mode, step, answer):
        story, store = self.story, self.store
        gw = story.gateway
        head = gw.committer.current()
        db = gw.service.db
        plan = db.read(lambda c: chapter.results(c, head))
        if card == "F04":
            agg = db.read(lambda c: review.results(c, store, head, plan.task)).aggregate
            packet = db.read(lambda c: materials.prepare(c, store, head, plan, None, agg))
            result = terminal.answer(packet, answer)
            prior = packet.requirements[3].prior
            if prior:
                label = prior.labels[0]
                old = result["逐项"][0]
                old["支撑章段与引句"] = [
                    dict(章号=1, 材料别号=label, 段号=1, 引句=packet.origins[label].quote)
                ]
                old["谁做了什么"][0].update(动作="收到", 变化序号=[])
                new = result["自拟结果"][0]
                new["谁做了什么"][0].update(动作="查清")
                new.update(产生什么后果="查清2号船，渡船恢复通行。")
            return result
        audit = review.Audit(
            gw,
            store,
            story.receivers["V02"],
            head,
            plan.task,
            profiles=story.profiles["V02"],
            semantic=story.receivers["V06"],
        )
        packet = audit.packet(step)
        return (
            flow.samples.reading(packet)
            if mode == "independent"
            else flow.samples.comparison(packet)
        )

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        self.runtime.clock.seconds += 7
        wire = json.loads(raw)
        loc, body = wire["locator"], json.loads(wire["body"])
        card, mode, model = loc["card"], loc["mode"], body["model"]
        if wire["context"]["purpose"] == "probe":
            answer = {"章号": 1, "行动": script.book.ACT}
            if card == "W01":
                answer = public.PASS
            elif card == "B03":
                answer = dict(决定="继续")
            elif card in ("W04", "V05"):
                answer = "春雨"
        else:
            expected, answer, snippets = self.queue.popleft()
            assert (card, mode) == expected
            assert all(t in body["messages"][-1]["content"] for t in snippets)
            self.calls.append(expected)
            if card in ("F04", "V02"):
                assert model == FLASH
                answer = self._review(card, mode, loc["step"], answer)
            if card == "F05":
                assert model == PRO
                head = self.service.db.read(lambda c: graph.head(c, self.service.book))
                doc = self.service.db.read(lambda c: manifest.read(c, self.store, head))
                answer = delivery.answer(doc)
                answer["复核范围"] = [f.chapter for f in doc.frames]
                for row in answer["逐项"]:
                    row.update(核对范围=answer["复核范围"], 核验号=[f.receipt for f in doc.frames])
                    row["章段和引句"][0]["引句"] = doc.pages[1, 1]
        if card == "V05":
            assert model == FLASH and not body["stream"]
        if card != "W01":
            assert all("只给审校" not in message["content"] for message in body["messages"])
        ident = dict(id="synthetic" + fingerprint[:12])
        if body["stream"]:
            return (
                sse(event(model, answer) | ident),
                sse(event(model, "", "stop", usage=METER) | ident),
                DONE,
            )
        return (
            encode(
                event(
                    model,
                    answer if card == "V05" else encode(answer).decode(),
                    "stop",
                    stream=False,
                    usage=METER,
                )
                | ident
            ),
        )


@pytest.fixture
def unit(commission, tmp_path, comparison_for, active_evidence, monkeypatch, request):
    mode = getattr(request, "param", 1)
    headings = isinstance(mode, dict)
    count = 1 if headings or mode in ("missing", "ordinal_cut") else mode
    cfg, rt, _ = commission
    outline, listing = tmp_path / "unit.txt", tmp_path / "unit.json"
    outline.write_text(script.FIRST + script.SECOND + "\n" + script.book.QUOTE)
    listing.write_text("[]")
    book = intake.submit(
        cfg,
        "独立故事",
        outline,
        listing,
        tmp_path / "成稿",
        runtime=rt,
        form=STORY_UNIT,
        target_chars=2300 * count,
        chapters=count,
        viewpoint="第三人称限知，跟随沈禾",
        presentation=dict(volume_titles=headings, chapter_titles=headings),
        title_rules=mode if headings else None,
    )["book_id"]
    tape = Tape(rt)
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    actual = Gateway._send
    assemble = story_chapter.assemble

    def observe(self, job, lease, packet, prior):
        if job.purpose != "probe":
            active_evidence(packet.compiled, packet.wire)
        if job.schema.key.card in ("F04", "F05") and job.purpose != "probe":
            block = job.blocks[0]
            assert self.authority.lookup(job.request, block, job.receiver, "review")
            assert not self.authority.lookup(
                job.request, block, replace(job.receiver, role="W04"), "review"
            )
            assert not self.authority.lookup(
                job.request, replace(block, scope="visible"), job.receiver, "review"
            )
        return actual(self, job, lease, packet, prior)

    def watch(*args, **kwargs):
        tape.story = assemble(*args, **kwargs)
        return tape.story

    monkeypatch.setattr(Gateway, "_send", observe)
    monkeypatch.setattr(story_chapter, "assemble", watch)

    def bind(service, store, _):
        tape.service, tape.store = service, store
        if not hasattr(tape, "comparison"):
            tape.comparison = comparison_for(store, book, cfg.subject)
        port = tape.comparison
        return type(port)(store, port.checks, port.sources, background=port.background)

    with catalog_database(cfg) as catalog:
        meter = Accounting(Ledger(catalog, rt), policies)

        def run(through, *, send=True, **kwargs):
            options = {} if through in ("I01", "I02", "D06") else dict(bind_study=bind)
            return story_serial.run(
                cfg,
                meter,
                through=through,
                send=send,
                book_id=book,
                replay=tape,
                **options,
                **kwargs,
            )

        script.commission(tape)
        for step in ("I01", "I02", "D06"):
            run(step)
        with story_serial._book(cfg, meter, False, book, True) as (service, store, original, _):
            data = script.volume.draft(
                (None, (None, (cfg, service, store, None), None, original[2]), None, None), count
            )
        direction = script.book.plan()
        if count == 2:
            direction["分卷草案"][0].update(末章=2, 篇幅=4600)
            tape.last = data["近期行动"][1]["有序行动"][0]
            tape.last["依据"] = ["记录2"]
            tape.last["预期结果"][0]["受众"] = []
        plan = script.one.proposal((data,))
        tape.expect("P01", "main", direction)
        tape.expect("P02", "book", script.book.review())
        tape.expect("P03", "main", data)
        tape.expect("P02", "volume", script.volume.review(data))
        if headings or mode == "ordinal_cut":
            run("D09")
            yield tape, run, meter, book, plan
            return
        if mode == "missing":
            tape.expect("F03", "main", dict(决定="缺材料", 未知项=["原账册持有人"], 待核范围=[1]))
            run("D09")
            run("D10")
            yield tape, run, meter, book
            return
        tape.expect("F03", "main", script.closing.propose("准备终章" if count == 1 else "进入收束"))
        tape.expect("P02", "closing", script.closing.review())
        tape.expect("P07", "main", plan)
        tape.expect("P02", "chapter", script.one.report(plan))
        for stage in ("D09", "D10", "D12"):
            status = run(stage)
        assert status["terminal"] is (count == 1)
        assert not tape.queue
        yield tape, run, meter, book


@pytest.mark.parametrize("unit", ["missing"], indirect=True)
def test_case_D11_active_unit_closing_needs_read_before_reopening(unit, monkeypatch):
    tape, run, _, _ = unit
    held = run("D12")
    assert held["blocked"] == "read" and held["stage"] == "D10"
    assert held["records"] == [1] and held["next_role"] == "F03"
    assert not tape.queue and tape.calls[-1] == ("F03", "main")

    def no_send(*args, **kwargs):
        pytest.fail("a saved closing hold must be read before even a model probe")

    monkeypatch.setattr(Gateway, "_send", no_send)
    assert run("D12", send=False) == held == run("D12")


def test_case_E12_active_unit_lock_reopen_and_publish(unit, monkeypatch):
    tape, run, meter, book = unit
    with pytest.raises(PermissionError, match="ordinary_first_required"):
        run("E14", chapter=1)
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", flow.DONE, STORY_UNIT)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(flow.DONE)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    tape.expect("F04", "main", "passed", flow.DONE)
    tape.expect("F05", "main", None, flow.DONE)

    def lost(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise InterruptedError("lost_lock_ack")

    tape.runtime.clock.pause = lost
    with pytest.raises(InterruptedError, match="lost_lock_ack"):
        run("E12")
    assert tape.queue[0][0] == ("F05", "main")
    tape.runtime.clock.pause = lambda _: None
    assert run("E12", send=False)["next_role"] == "F05"
    held = replace(meter.ledger.balance(book), held=1)
    with monkeypatch.context() as guard:
        guard.setattr(Ledger, "balance", lambda self, key: held)
        with pytest.raises(PermissionError, match="unreconciled"):
            run("E12")
        assert tape.queue[0][0] == ("F05", "main")
    result = run("E12")
    assert result["stage"] == "E12" and result["locked"] == 1 and result["terminal"]
    assert (Path(result["directory"]) / "正文.txt").read_text() == flow.DONE + "\n"
    assert not tape.queue and tape.calls.count(("W04", "main")) == 1
    balance = meter.ledger.balance(book)
    assert not balance.held and balance.settled > 0
    registered = run("E12", send=False)
    assert registered == {k: v for k, v in result.items() if k != "directory"}
    assert run("E12") == result and meter.ledger.balance(book) == balance


@pytest.mark.parametrize("unit", [2], indirect=True)
def test_case_E12_active_unit_two_chapters_keep_prior_receipts(unit):
    tape, run, meter, book = unit
    before = meter.ledger.balance(book)
    assert run("E12")["stage"] == "E12_pending"
    assert before == meter.ledger.balance(book)
    first = "沈禾亲手递出账册，许川收到原账册。"
    event = action(first, "沈禾", "原账册", "交给", "已交付", "许川收到原账册")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="许川收到原账册")]
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", first, STORY_UNIT)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(first), event))
    tape.expect("V02", "compare", None)
    assert run("E14", chapter=1)["locked"] == 1
    with pytest.raises(PermissionError, match="outside_ordinary_chapter"):
        run("E14", chapter=2)
    assert not tape.queue
    last = script.closing.propose()
    last["必要结果"][0].update(已有位置="第1章第1段", 已有原句=first)
    last.update(
        依据="交接已在前文完成，末场只写其后果。", 终章责任=["查验2｜查清2号船"], 必要前提=[]
    )
    tape.expect("F03", "main", last, first)
    tape.expect("P02", "closing", script.closing.review(), first)
    plan = script.one.proposal(({"近期行动": [{"有序行动": [tape.last]}]},))
    plan.update(
        起点原句=[dict(材料号="Z1", 原句="许川收到原账册")],
        当章作用="写出交账后码头复航的结果。",
    )
    plan["场次与候选材料编号"][0]["候选材料号"] = ["A1", "M1", "Z1"]
    reply = script.one.report(plan)
    reply["处理范围"]["适用范围"] = "第2章"
    tape.expect("P07", "main", plan, "Z1")
    tape.expect("P02", "chapter", reply, "Z1")
    tape.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="接在许川收到原账册之后，让沈禾在渡口查验原账册，查清2号船，写到目送渡船。"
        ),
    )
    tape.expect("W01", "main", public.PASS)
    second = "许川翻开原账册，沈禾循着他指的泊位查清2号船，渡船上的灯一盏盏亮起来。"
    tape.expect("W04", "main", second, STORY_UNIT)
    row = action(second, "沈禾", "原账册", "查验", "核实到港", "查清2号船")
    tape.expect("V01", "main", flow.pickup.answer(row))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    tape.expect("F04", "main", "passed", first, second)
    tape.expect("F05", "main", None, first, second)
    result = run("E12")
    assert result["stage"] == "E12" and result["locked"] == 2 and result["terminal"]
    assert (Path(result["directory"]) / "正文.txt").read_text() == first + "\n\n" + second + "\n"
    assert not tape.queue and tape.calls.count(("W04", "main")) == 2
    assert tape.calls.count(("P02", "closing")) == 2 and not meter.ledger.balance(book).held


def _rule(mode, title):
    return dict(
        mode="拟题" if mode == "拟题" else "序号",
        given={"1": title} if mode == "指定" else {},
        request="题名只用渡口可见的景物。",
        images=["岸边的芦苇"],
        basis="只给审校，禁止泄露船主身份及交接结局。",
        banned=["船主"],
    )


def _expect_title(tape, kind, mode, text, *old):
    if mode == "拟题":
        tape.expect("W01", "main", public.PASS, "只给审校", "岸边的芦苇")
        tape.expect("V05", kind, text, "岸边的芦苇", *old)
    if mode != "序号":
        tape.expect("W01", "title", public.PASS, text, "只给审校", *old)


def _title_chapter(tape, plan):
    tape.expect("F03", "main", script.closing.propose("准备终章"))
    tape.expect("P02", "closing", script.closing.review())
    tape.expect("P07", "main", plan)
    tape.expect("P02", "chapter", script.one.report(plan))


def _title_prose(tape):
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", flow.DONE, STORY_UNIT)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(flow.DONE)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)


@pytest.mark.parametrize(
    "unit,mode,total",
    [
        (dict(volume=_rule(m, "两岸"), chapter=_rule(m, "水声")), m, t)
        for m, t in (("序号", 0), ("指定", 1), ("拟题", 3))
    ],
    indirect=["unit"],
)
def test_case_E06_active_headings_persist_after_plan_and_lock(unit, mode, total):
    tape, run, meter, book, plan = unit
    previous = len(tape.calls)
    _expect_title(tape, "volume", mode, "两岸")
    assert run("D10")["stage"] == "D10"
    assert len(tape.calls) - previous == 2 + total
    assert run("D10")["stage"] == "D10" and not tape.queue
    _title_chapter(tape, plan)
    assert run("D12")["terminal"]
    _title_prose(tape)
    volume, heading = ("第1卷", "第1章") if mode == "序号" else ("两岸", "水声")
    _expect_title(tape, "chapter", mode, heading, volume)
    tape.expect("F04", "main", "passed", flow.DONE)
    tape.expect("F05", "main", None, flow.DONE, volume, heading)
    start = len(tape.calls)
    result = run("E12")
    assert len(tape.calls) - start == 8 + total and not tape.queue
    path = Path(result["directory"])
    assert (path / "目录.txt").read_text() == f"{volume}\n  {heading}\n"
    assert (path / "正文.txt").read_text() == f"{volume}\n\n{heading}\n\n{flow.DONE}\n"
    balance = meter.ledger.balance(book)
    assert run("E12") == result and meter.ledger.balance(book) == balance


@pytest.mark.parametrize(
    "unit,blocked",
    [
        (dict(volume={**_rule("指定", "船主"), "fallback": True}), "title_I03"),
        (dict(volume=_rule("拟题", "")), "title_pending"),
    ],
    indirect=["unit"],
)
def test_case_E06_active_volume_conflict_blocks_planning_on_reopen(unit, blocked):
    tape, run, meter, book, _ = unit
    if blocked == "title_pending":
        tape.expect(
            "W01",
            "main",
            dict(
                条目=[
                    dict(
                        范围="件1",
                        决定="需补证",
                        原句=[],
                        依据=[dict(材料别号="私有依据", 段号=1, 引句=_rule("拟题", "")["basis"])],
                        最小处置="补入称谓与意象的可见依据。",
                        复查条件="说明位置",
                    )
                ]
            ),
        )
    hold = run("D10")
    assert hold["stage"] == "E06_pending" and hold["blocked"] == blocked
    assert hold["title_kind"] == "volume" and hold["number"] == 1
    assert hold["next_role"] == ("I03" if blocked == "title_I03" else "W01")
    old = meter.ledger.balance(book)
    assert run("D10", send=False)["next_role"] == "E06"
    assert run("D10") == run("D12") == hold
    assert meter.ledger.balance(book) == old and not tape.queue
    assert ("V05", "volume") not in tape.calls


@pytest.mark.parametrize(
    "unit", [dict(volume=_rule("拟题", ""), chapter=_rule("拟题", ""))], indirect=True
)
def test_case_E06_active_reopen_at_directory_and_reject_combined_spoiler(unit, monkeypatch):
    from ops import story_titles

    tape, run, meter, book, plan = unit

    # Lose the V05 acknowledgement, after the response is durable but before W01.title.
    def cut(self, session):
        assert session.kind == "volume"
        self.story.probe("W01", send=True)
        self.story.probe(("V05", "volume"), send=True)
        session.execute()
        session.execute()
        assert session.status() == "directory"
        raise InterruptedError

    tape.expect("W01", "main", public.PASS)
    tape.expect("V05", "volume", "白帆")
    with monkeypatch.context() as m:
        m.setattr(story_titles.Flow, "_finish", cut)
        with pytest.raises(InterruptedError):
            run("D10")
    assert run("D10", send=False)["next_role"] == "E06"
    tape.expect("W01", "title", public.PASS, "白帆")
    assert run("D10")["stage"] == "D10" and tape.calls.count(("V05", "volume")) == 1
    _title_chapter(tape, plan)
    assert run("D12")["terminal"]
    _title_prose(tape)
    tape.expect("W01", "main", public.PASS, "岸边的芦苇")
    tape.expect("V05", "chapter", "东家", "白帆")
    tape.expect(
        "W01",
        "title",
        dict(
            条目=[
                dict(
                    范围="件1",
                    决定="需改写",
                    原句=[dict(材料别号="件1消息", 段号=1, 引句="东家")],
                    依据=[
                        dict(材料别号="既发材料1", 段号=1, 引句="白帆"),
                        dict(材料别号="私有依据", 段号=1, 引句=_rule("拟题", "")["basis"]),
                    ],
                    最小处置="仅换章名",
                    复查条件="不再暗示船主",
                )
            ]
        ),
        "白帆",
        "东家",
    )
    _expect_title(tape, "chapter", "拟题", "水声", "白帆")
    tape.expect("F04", "main", "passed", flow.DONE)
    tape.expect("F05", "main", None, flow.DONE, "白帆", "水声")
    result = run("E12")
    assert (Path(result["directory"]) / "目录.txt").read_text() == "白帆\n  水声\n"
    assert not tape.queue and not meter.ledger.balance(book).held
    assert tape.calls.count(("W04", "main")) == 1 and tape.calls.count(("V05", "chapter")) == 2


@pytest.mark.parametrize("unit", ["ordinal_cut"], indirect=True)
def test_case_E06_active_volume_ordinal_recovery(unit, monkeypatch):
    tape, run, meter, book, _ = unit

    def lost(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "adopt_volume":
            raise InterruptedError

    with monkeypatch.context() as cut:
        cut.setattr(tape.runtime.clock, "pause", lost)
        with pytest.raises(InterruptedError):
            run("D10")
    old = meter.ledger.balance(book)
    assert run("D10", send=False)["next_role"] == "E06"
    result = run("D10")
    assert "next_role" not in result and run("D10", send=False) == result
    assert not tape.queue and meter.ledger.balance(book) == old
