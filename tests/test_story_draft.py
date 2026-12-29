"""E12. Real book and T10 profiles. Only model bytes and the C04 index are replayed."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from novel.bootstrap import config
from novel.bootstrap.database import catalog_database
from novel.bootstrap.flash import tariff
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Phase, Scope
from novel.delivery.check import manifest
from novel.gateway.budget import Accounting, FlashWindow, Ledger
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.memory.replay import Replay
from novel.planning import chapter
from novel.verify import review
from novel.verify.ending import materials
from ops.story_comparison import control
from ops.story_gateway import assemble, standard_roles
from ops.story_intake import start, submission
from tests import test_delivery_check as delivery
from tests import test_release as public
from tests import test_review_flow as flow
from tests import test_scene_evidence as scenes
from tests import test_story_intake as intake
from tests import test_terminal_protocol as terminal
from tests.continuation_fixtures import action, line
from tests.integration.learning.replay import Script
from tests.test_flash_wire import METER
from tests.test_gateway_approval import GRANT, digest
from tests.test_lease import Clock
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for

pytestmark = pytest.mark.offline


class Tape(Script):
    """Verify the real model route; bind each synthetic review to this book's actual evidence."""

    def __call__(self, raw, *, fingerprint, verified):
        self.runtime.clock.seconds += 9
        assert verified and digest(raw) == fingerprint
        wire = json.loads(raw)
        card, mode = wire["locator"]["card"], wire["locator"]["mode"]
        body = json.loads(wire["body"])
        assert body["model"] == "deepseek-flash"
        key, value, required = self.queue.popleft()
        assert key == (card, mode)
        if card in ("P02", "P03") and wire["context"]["cutoff"]:
            assert wire["locator"]["chapter"] == wire["context"]["cutoff"] + 1
        message = body["messages"][-1]["content"]
        assert all(q in message for q in required)
        if card == "W04" and "许川持有原账册" in required:
            assert "今夜不走" not in message
        self.calls.append((key, message, fingerprint))
        if card in ("V02", "F04", "F05"):
            gw = self.story.gateway
            head = gw.committer.current()
            db = self.service.db
            if card == "F05":
                doc = db.read(lambda c: manifest.read(c, self.store, head))
                value = delivery.answer(doc)
                for row in value["逐项"]:
                    row["章段和引句"][0]["引句"] = doc.pages[1, 1]
            else:
                plan = db.read(lambda c: chapter.results(c, head))
                if card == "V02":
                    reader = review.Audit(
                        gw,
                        self.store,
                        self.story.receivers["V02"],
                        head,
                        plan.task,
                        profiles=self.story.profiles["V02"],
                        semantic=self.story.receivers["V06"],
                    )
                    packet = reader.packet(wire["locator"]["step"])
                    value = (
                        flow.samples.reading(packet)
                        if mode == "independent"
                        else flow.samples.comparison(packet)
                    )
                else:
                    agg = db.read(
                        lambda c: review.results(c, self.store, head, plan.task)
                    ).aggregate
                    packet = db.read(
                        lambda c: materials.prepare(c, self.store, head, plan, None, agg)
                    )
                    value = terminal.answer(packet, value)
        payload = dict(id=f"synthetic{len(self.calls)}", model=body["model"], usage=METER)
        if card in ("W04", "V04"):
            assert body["stream"]
            payload.update(choices=[dict(index=0, delta=dict(content=value), finish_reason="stop")])
            return (b"data: " + json.dumps(payload).encode() + b"\n\n", b"data: [DONE]\n\n")
        payload.update(
            choices=[dict(message=dict(content=json.dumps(value)), finish_reason="stop")]
        )
        return (json.dumps(payload).encode(),)


def program(tape, checks, multiple, *, serial=False):
    story = tape.story
    action = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
    tape.expect("W01", "main", public.PASS)
    tape.expect("P07", "main", action)
    tape.expect("P01", "main", action)
    tape.expect("P03", "main", action)
    tape.expect("P02", "book", action)
    tape.expect("W04", "main", "春雨")
    for key in ("W01", "P07", "P01", "P03", ("P02", "book"), "W04"):
        story.probe(key, send=True)
    intake.commission(tape)
    h = intake.opening(
        story.gateway,
        tape.store,
        story.receivers,
        profiles=story.profiles,
        intent_profiles=story.for_host("I04"),
    )
    opening = (
        None,
        (None, (tape.cfg, tape.service, tape.store, None), story.gateway, h),
        checks,
        None,
    )
    tape.opening = opening
    data = intake.volume.draft(opening, 3, prep=True) if serial else intake.volume.draft(opening)
    direction = intake.book.plan()
    if serial:
        volume = direction["分卷草案"][0]
        volume.update(末章=200, 篇幅=500000)
        later = deepcopy(volume)
        later.update(首章=201, 末章=400)
        later["关键行动"][0]["最迟核对处"] = "第400章"
        volume.update(关键行动=[], 交接="到约定渡口")
        direction["分卷草案"].append(later)
        direction["要求落实表"][0].update(起章=400, 止章=400, 准备章位=[2])
    plan = intake.one.proposal((data,))
    if multiple:
        (first,) = plan["场次与候选材料编号"]
        first.update(视角="全知", 停点="渡口私语")
        plan["场次与候选材料编号"].append(
            dict(first, 视角="实体1", 停点="追问开船", 候选材料号=["M1", "R1"])
        )
    tape.expect("P01", "main", direction)
    tape.expect("P02", "book", intake.book.review())
    tape.expect("P03", "main", data)
    tape.expect("P02", "volume", intake.volume.review(data))
    if not serial:
        tape.expect("F03", "main", intake.closing.propose())
        tape.expect("P02", "closing", intake.closing.review())
    tape.expect("P07", "main", plan)
    tape.expect("P02", "chapter", intake.one.report(plan))
    return start(
        story.gateway,
        tape.store,
        story.receivers,
        checks,
        profiles=story.profiles,
        intent_profiles=story.for_host("I04"),
    )


@pytest.fixture
def book(tmp_path, monkeypatch, comparison_for, request):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "replay.toml"
    path.write_text(
        'space="replay"\nbudget_fen=1000\npurposes=["review","writer","probe","planning","summary"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = config.load_config(path, environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    outline, attachments = tmp_path / "大纲.txt", tmp_path / "附件.json"
    outline.write_text(intake.FIRST + intake.SECOND + "\n" + intake.book.QUOTE)
    attachments.write_text("[]")
    target = getattr(request, "param", None)
    with (
        submission(
            cfg,
            "工程书",
            outline,
            attachments,
            tmp_path / "out",
            runtime=runtime,
            form="长篇" if target else None,
            target_chars=target,
            presentation=dict(volume_titles=False, chapter_titles=False),
        ) as (svc, store),
        catalog_database(cfg) as cat,
    ):
        tape = Tape(cfg, svc)
        tape.store = store
        meter = Accounting(Ledger(cat, runtime), (tariff(),))
        tape.story = assemble(
            cfg, svc, Authority(lambda *_: GRANT), meter, standard_roles(flow.WHO), replay=tape
        )
        if target:
            now = clock.utc_now()
            with control(
                cfg, store, FlashWindow(now, now + timedelta(days=30)), clock.utc_now
            ) as port:
                yield tape, port
        else:
            yield tape, comparison_for(store, svc.book, cfg.subject)


@pytest.mark.parametrize(("multiple", "revise"), [(False, False), (True, False), (False, True)])
def test_case_E12_terminal_book_from_outline_under_real_profiles(
    book, multiple, revise, monkeypatch
):
    from ops.story_draft import finish

    tape, checks = book
    story = tape.story

    def execute():
        return finish(story.gateway, tape.store, story.receivers, checks, profiles=story.profiles)

    with pytest.raises(ValueError):
        execute()
    assert not tape.calls
    initial = program(tape, checks, multiple)
    if multiple:
        tape.expect(
            "P08",
            "main",
            dict(
                给主笔的任务="从沈禾持有原账册。接着写，跟随全知。写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。"
            ),
        )
        tape.expect("W01", "main", public.PASS)
        tape.expect("W04", "main", scenes.FIRST)
        tape.expect("V01", "scene", scenes.reply(1))
        tape.expect(
            "P08",
            "main",
            dict(给主笔的任务="从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。"),
        )
        tape.expect("W01", "main", public.PASS)
        tape.expect("W04", "main", scenes.SECOND, "许川持有原账册")
        tape.expect("V01", "scene", scenes.reply(2))
        body = scenes.FIRST + "\n" + scenes.SECOND
    else:
        tape.expect("P08", "main", public.TASK)
        tape.expect("W01", "main", public.PASS)
        tape.expect("W04", "main", flow.DONE, intake.FIRST)
        tape.expect("V01", "main", flow.pickup.answer(flow.item(flow.DONE)))
        body = flow.DONE
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    if revise:
        tape.expect("F04", "main", "revision")
        tape.expect("W01", "main", public.PASS)
        body = "许川伸出手，从沈禾手里接过了原账册。"
        tape.expect("V04", "main", body, flow.DONE)
        tape.expect("V01", "main", flow.pickup.answer(flow.item(body)), body)
        tape.expect("V02", "independent", None, body)
        tape.expect("V02", "compare", None, body)
    tape.expect("F04", "main", "passed", body.splitlines()[0])
    tape.expect("F05", "main", None)

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise InterruptedError("lost_lock_ack")

    tape.runtime.clock.pause = interrupt
    with pytest.raises(InterruptedError, match="lost_lock_ack"):
        execute()
    assert tape.queue[0][0] == ("F05", "main")
    tape.runtime.clock.pause = lambda _: None
    # Both altered requests receive their own fingerprint and the valid lease.
    # Neither can touch the transport, use the lock twice or reuse the signed reply.
    dispatch = story.gateway.dispatch

    def challenge(job, lease, **kwargs):
        assert job.schema.key.card == "F05" and job.chapter == job.cutoff == 1
        request = job.request
        stale = replace(request.expected, snapshot_id=initial.snapshot_id)
        for bad in (
            replace(job, chapter=2),
            replace(job, request=replace(request, expected=stale)),
        ):
            kwargs_bad = dict(kwargs, expected=story.gateway.prepare(bad).frozen.fingerprint)
            with pytest.raises(DispatchError, match="terminal_snapshot"):
                dispatch(bad, lease, **kwargs_bad)
            assert not tape.service.latest(request.task_id)
        return dispatch(job, lease, **kwargs)

    monkeypatch.setattr(story.gateway, "dispatch", challenge)
    out = execute()
    assert not tape.queue
    assert (out.directory / "正文.txt").read_text() == body + "\n"
    assert (out.directory / "目录.txt").read_text() == ""
    state = Replay(tape.service, tape.store).resume()
    assert state.frames[-1].terminal and state.snapshot.memory == initial.memory + 1
    assert execute() == out
    assert not tape.queue
    assert (
        tape.service.db.read(lambda c: c.execute("SELECT count(*) FROM chapters").fetchone()[0])
        == 1
    )


def test_case_E12_withdrawn_ending_never_locks_or_exports(book):
    from ops.story_draft import finish

    tape, checks = book
    initial = program(tape, checks, False)
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", flow.DONE)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(flow.DONE)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    tape.expect("F04", "main", "replan")
    story = tape.story
    with pytest.raises(ValueError, match="terminal_replan"):
        finish(story.gateway, tape.store, story.receivers, checks, profiles=story.profiles)
    assert not tape.queue and story.gateway.committer.current() == initial
    assert not tape.service.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert not tape.service.db.read(
        lambda c: c.execute("SELECT 1 FROM delivery_freezes").fetchone()
    )


@pytest.mark.parametrize("book", [1000000], indirect=True)
def test_case_E14_long_opening_stops_on_a_nonterminal_lock(book):
    from ops.story_draft import finish, first, runner

    tape, checks = book
    h = program(tape, checks, False, serial=True)
    story = tape.story
    args = (story.gateway, tape.store, story.receivers, checks)
    with pytest.raises(ValueError, match="terminal_assignment_required"):
        finish(*args, profiles=story.profiles)
    tape.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。"
        ),
    )
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", line(1), "长篇")
    event = action(line(1), "沈禾", "原账册", "查验", "已查清", "查清1号船")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    tape.expect("V01", "main", flow.pickup.answer(event))
    tape.expect("V02", "compare", None)
    receipt = first(*args, profiles=story.profiles)
    assert all("柏砚" not in message and "短笛" not in message for _, message, _ in tape.calls)
    assert (
        receipt.operation == "lock"
        and receipt.actual.memory == h.memory + 1
        and receipt.actual.last_chapter == 1
    )
    assert receipt.actual.plan == h.plan and not tape.queue
    assert first(*args, profiles=story.profiles) == receipt
    state = runner(*args, profiles=story.profiles).run(through=1)
    assert state.stage == "impact" and not state.frames[-1].terminal
    assert state.frames[-1].request.payload["sources"][0][0] == checks.sources[0].prepared.version
    assert not tape.service.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM terminal_permits UNION ALL SELECT 1 FROM delivery_freezes"
        ).fetchone()
    )

    for n in (2, 3):
        previous = state.frames[-1]
        enqueue_successor(tape, tape.opening, previous, n)
        state = runner(*args, profiles=story.profiles).run(through=n)
        assert not tape.queue and state.snapshot.last_chapter == n
        assert state.frames[-2] == previous and not state.frames[-1].terminal
        assert state.stage == "impact"
    assert all("柏砚" not in message and "短笛" not in message for _, message, _ in tape.calls)


def enqueue_successor(tape, opening, previous, n, *, repair=False):
    """Use the same continuation facts and required source excerpts on both model plans."""
    data = intake.volume.draft(opening, n + 2, prep=True)
    data.update(
        真实起点=dict(来源="末场", 收据=previous.receipt, 依据记录=[n - 1], 依据原句=[line(n - 1)]),
        近期行动=data["近期行动"][n - 1 :],
    )
    tape.expect("P03", "rolling", dict(data, 近期行动=data["近期行动"][-1:]), line(n - 1))
    report = intake.volume.review(data)
    # Chapter 2 is the only preparation in this volume. Once locked it leaves
    # the rolling review, while the actual handover remains due in the final volume.
    if n == 3:
        prep = report["核对项"].pop(0)
        assert prep["类别"] == "要求" and prep["原句"] == intake.book.QUOTE
    tape.expect(
        "P02",
        "volume",
        report,
        f"查验{n}",
        f"查验{n + 2}",
        intake.book.QUOTE if n == 2 else '"全书落点":[]',
    )
    origin = f"查清{n - 1}号船"
    template = intake.one.proposal((data,))
    item = data["近期行动"][0]["有序行动"][0]
    template.update(
        起点原句=[dict(材料号="Z1", 原句=origin)],
        当章作用=f"查验第{n}条记录。",
        必要结果及依据=[dict(item, 依据=["A1", "M1"])],
    )
    template["场次与候选材料编号"][0]["候选材料号"].append("Z1")
    reply = intake.one.report(template)
    reply["处理范围"]["适用范围"] = f"第{n}章"
    if n == 2:
        required = intake.book.review()["核对项"][0]
        required.update(计划落点="查验2", 理由="尚未递账册。")
        reply["核对项"].insert(0, required)
    tape.expect("P07", "main", template, origin)
    tape.expect("P02", "chapter", reply, origin)
    tape.expect(
        "P08",
        "main",
        dict(
            给主笔的任务=f"从{origin}接上，让沈禾拿原账册当着许川查验名册，查清{n}号船，写到目送渡船。"
        ),
    )
    tape.expect("W01", "main", public.PASS)
    if repair:
        failed = "沈禾才翻开原账册，许川就把墨汁洒了。"
        tape.expect("W04", "main", failed, origin, "长篇")
        tape.expect("V01", "main", flow.pickup.answer(), failed)
        tape.expect("V02", "compare", "repair")
        tape.expect("W01", "main", public.PASS)
        tape.expect("V04", "main", line(n), failed)
    else:
        tape.expect("W04", "main", line(n), origin, "长篇")
    event = action(
        line(n), "沈禾", "原账册", "查验", "核实到港" if n == 2 else "核完末行", f"查清{n}号船"
    )
    event["感知者"] = [dict(原称="沈禾", 所见所闻=f"查清{n}号船")]
    tape.expect("V01", "main", flow.pickup.answer(event))
    tape.expect("V02", "compare", None)
