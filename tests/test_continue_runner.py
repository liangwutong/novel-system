"""Drive the application-level runner from an actual chapter 1 lock. Only model I/O is replayed."""

import pytest

from novel.planning import chapter
from novel.verify import overlap, review, titles
from novel.workflow import graph
from tests import test_draft as draft
from tests import test_planning_chapter as drafting
from tests import test_planning_volume as volume
from tests import test_release as public
from tests import test_review_flow as flow
from tests import test_revise_writer as revise
from tests import test_titles as naming
from tests.continuation_fixtures import line
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.integration.learning.replay import Script
from tests.test_continue_window import approved as approved
from tests.test_continue_window import assigned as assigned
from tests.test_continue_window import base as base
from tests.test_continue_window import comparison_for as comparison_for
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import fixture as fixture
from tests.test_continue_window import library as library
from tests.test_continue_window import opened as opened
from tests.test_continue_window import planned as planned
from tests.test_continue_window import ready as ready
from tests.test_continue_window import released as released
from tests.test_continue_window import source as source
from tests.test_transfer import action

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


class Stream(Script):
    def gateway(self, reader=None):
        self.gw = super().gateway(reader)
        prepare = self.gw.prepare
        self.streams = {}

        def collect(job):
            p = prepare(job)
            if job.schema.key.card in ("W04", "V04"):
                self.streams[p.frozen.fingerprint] = p
            return p

        self.gw.prepare = collect
        return self.gw

    def __call__(self, raw, *, fingerprint, verified):
        key, answer, required = self.queue[0]
        if key[0] in ("W04", "V04"):
            self.queue.popleft()
            packet = self.streams[fingerprint]
            assert packet.frozen.data == raw and all(s in packet.compiled.user for s in required)
            self.calls.append((key, packet.compiled.user, fingerprint))
            tape = draft.tape if key[0] == "W04" else revise.tape
            replay = tape((None, (None, self.service, None, None)), packet, answer)
            result = replay(raw, fingerprint=fingerprint, verified=verified)
            replay.finish()
            return result
        if key[0] == "V02":
            s = self.gw.committer.current()
            p = self.service.db.read(lambda c: chapter.results(c, s))
            reader = review.Audit(self.gw, self.store, flow.WHO, s, p.task)
            packet = reader.packet(reader.db.read(reader._read).step)
            reply = flow.samples.comparison(packet)
            if answer == "correct":
                issue = next(i for i in packet.issues if i.kind == "变化")
                row = reply["逐项裁定"][issue.id - 1]
                row.pop("阅读疑点")
                change = packet.changes[1].item.model_dump()
                change["附项"]["结果"] = "查清2号船"
                row.update(
                    判定="更正记录",
                    操作="替换",
                    变化序号=1,
                    责任段=1,
                    应改处="红戳与码头留底吻合，核对的是二号船。",
                    更正后=[change],
                )
            if answer == "witness":
                issue = next(i for i in packet.issues if i.kind == "变化" and 1 in i.changes)
                row = reply["逐项裁定"][issue.id - 1]
                assert row["判定"] == "通过"
                row["依据"].append(
                    dict(类型="登场", 编号=1, 首次变化号=1, 原称="杜棠", 类别="人物", 角色="感知者")
                )
            if answer in ("namesake", "joint-namesake"):
                item = next(i for i in packet.issues if i.kind == "变化" and 1 in i.changes)
                reply["逐项裁定"][item.id - 1]["依据"].append(
                    dict(类型="登场", 编号=1, 首次变化号=1, 原称="桑九", 类别="人物", 角色="主体")
                )
            introductions = ()
            if answer == "new-asset":
                introductions = ((2, 2, "竹筹", "物件", "对象"),)
                if 3 in packet.changes and packet.changes[3].item.种类 == "物件":
                    introductions += (
                        (3, 2, "竹筹", "物件", "对象"),
                        (3, 3, "杜棠", "人物", "接收方"),
                    )
            if answer == "appointment":
                # A new person participates in four independently located changes.
                introductions = (
                    (1, 1, "杜棠", "人物", "感知者"),
                    (2, 1, "杜棠", "人物", "主体"),
                    (2, 2, "澄江社", "势力", "组织"),
                    (3, 1, "杜棠", "人物", "主体"),
                    (3, 3, "盐灯巷", "地点", "地点"),
                    (4, 1, "杜棠", "人物", "听者"),
                )
            for number, first, name, kind, role in introductions:
                issue = next(
                    i for i in packet.issues if i.kind == "变化" and i.changes == (number,)
                )
                reply["逐项裁定"][issue.id - 1]["依据"].append(
                    dict(
                        类型="登场",
                        编号=number,
                        首次变化号=first,
                        原称=name,
                        类别=kind,
                        角色=role,
                    )
                )
            if answer in ("point", "correct", "witness", "namesake", "appointment", "new-asset"):
                issue = next(i for i in packet.issues if i.kind == "结果")
                reply["逐项裁定"][issue.id - 1]["依据"].append(dict(类型="变化", 编号=1))
            if answer in ("joint", "joint-namesake"):
                issue = next(i for i in packet.issues if i.kind == "结果")
                reply["逐项裁定"][issue.id - 1]["依据"].extend(
                    dict(类型="变化", 编号=n) for n in packet.changes
                )
            if answer == "repair":
                issue = next(i for i in packet.issues if i.kind == "结果")
                row = reply["逐项裁定"][issue.id - 1]
                row.pop("阅读疑点")
                row.update(
                    判定="返修正文",
                    已查范围=row["范围"],
                    最小范围=row["范围"],
                    欠缺条件="尚未查到二号船。",
                    通过条件="须在渡口查验原账册，查清二号船。",
                )
            self.queue[0] = key, reply, required
        return super().__call__(raw, fingerprint=fingerprint, verified=verified)


def story(opened, first_lock, library, *, repair=False, context=None):
    from novel.workflow.continue_book.run import Continuation

    _, (_, case, _, _), compare, _ = opened
    cfg, svc, store, _ = case
    script = Stream(cfg, svc)
    script.store = store
    data = volume.draft(opened, 4, prep=True)
    data["真实起点"] = dict(
        来源="末场", 收据=first_lock.receipt_id, 依据记录=[1], 依据原句=[line(1)]
    )
    data["近期行动"] = data["近期行动"][1:]
    script.expect("P03", "rolling", dict(data, 近期行动=data["近期行动"][-1:]), line(1))
    script.expect("P02", "volume", volume.review(data), "查验2", "查验4")
    for n in (2, 3):
        origin = f"查清{n - 1}号船"
        template = drafting.proposal((volume.draft(opened, 3, prep=True),))
        unit = data["近期行动"][n - 2]["有序行动"][0]
        template.update(
            起点原句=[dict(材料号="Z1", 原句=origin)],
            当章作用=f"查验第{n}条记录。",
            必要结果及依据=[dict(unit, 依据=["A1", "M1"])],
        )
        template["场次与候选材料编号"][0]["候选材料号"].append("Z1")
        reply = drafting.report(template)
        reply["处理范围"]["适用范围"] = f"第{n}章"
        if n == 2:
            item = volume.parent.review()["核对项"][0]
            item.update(计划落点=f"查验{n}", 理由="在交账前查验名册，尚未递账册。")
            reply["核对项"].insert(0, item)
        script.expect("P07", "main", template, "Z1", origin)
        script.expect("P02", "chapter", reply, "Z1", origin)
        script.expect(
            "P08",
            "main",
            dict(
                给主笔的任务=f"从{origin}接上，让沈禾拿原账册当着许川查验名册，查清{n}号船，写到目送渡船。"
            ),
            origin,
        )
        script.expect("W01", "main", public.PASS)
        if repair and n == 2:
            failed = "沈禾才翻开原账册，许川就把墨汁洒了。"
            script.expect("W04", "main", failed, origin)
            script.expect("V01", "main", flow.pickup.answer(), failed)
            script.expect("V02", "compare", "repair")
            script.expect("W01", "main", public.PASS)
            script.expect("V04", "main", line(n), failed)
        else:
            script.expect("W04", "main", line(n), origin)
        event = action(
            line(n),
            "沈禾",
            "原账册",
            "查验",
            ("核实到港" if n == 2 else "核完末行"),
            f"查清{n}号船",
        )
        event["感知者"] = [dict(原称="沈禾", 所见所闻=f"查清{n}号船")]
        script.expect("V01", "main", flow.pickup.answer(event), line(n))
        script.expect("V02", "compare", None)

    def policy(s, candidate):
        return naming.policy((titles, case, s), "序号")

    def against(s, root):
        return overlap.Overlap(
            svc,
            store,
            s,
            root,
            library.checks,
            (library.source,),
            background=library.background,
            effective=review.assessed,
        )

    roles = {
        **public.ROLES,
        **volume.ROLES,
        **drafting.ROLES,
        "V01": flow.pickup.WHO,
        "V02": flow.WHO,
    }
    return Continuation(
        script.gateway(), store, roles, compare, policy=policy, against=against, drafting=context
    ), script


def test_case_E14_autonomous_from_lock_to_boundary(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    state = run.run()
    assert state.stage == "impact" and state.snapshot.last_chapter == 3 and not script.queue
    assert [f.title for f in state.frames] == ["第1章", "第2章", "第3章"]
    assert (
        script.service.db.read(
            lambda c: graph.current(c, script.service.book, state.task)["reason"]
        )
        == "volume_boundary"
    )
    assert run.run().task == state.task


def test_case_E14_runner_resumes_after_commit_without_resending(first_lock, opened, library):
    from novel.core.runtime import Phase

    run, script = story(opened, first_lock, library)
    clock = opened[1][1][3]

    def crash(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "lock":
            raise RuntimeError("ack_lost")

    clock.pause = crash
    with pytest.raises(RuntimeError, match="ack_lost"):
        run.run()
    clock.pause = lambda _: None
    assert run.replay.resume().snapshot.last_chapter == 2
    assert script.queue[0][0] == ("P07", "main")
    assert run.run(through=3).snapshot.last_chapter == 3 and not script.queue
    assert [c for (c, _), _, _ in script.calls].count("W04") == 2


def test_case_E14_runner_rechecks_revision_before_next_plan(first_lock, opened, library):
    run, script = story(opened, first_lock, library, repair=True)
    done = run.run()
    assert done.snapshot.last_chapter == 3 and not script.queue
    assert done.frames[1].request.payload["revision"] == 2
    assert done.frames[1].version.locate(1, line(2)).unique().quote == line(2)
    cards = [k for (k, _), _, _ in script.calls]
    i = cards.index("V04")
    assert cards[i - 3 : i + 4] == ["V01", "V02", "W01", "V04", "V01", "V02", "P07"]
    assert all("洒了" not in msg for _, msg, _ in script.calls[i + 1 :])


def test_case_E14_rejects_ambiguous_execution_limit_before_dispatch(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    for value in (2.5, True, 0, -1, "2"):
        with pytest.raises(ValueError, match="invalid_number"):
            run.run(through=value)
    with pytest.raises(ValueError, match="invalid_boundary"):
        run.run(through=2, boundary="false")
    assert not script.calls and run.replay.resume().receipt == first_lock


def test_case_E14_execution_limit_preserves_whole_book_across_restart(first_lock, opened, library):
    from novel.planning import book
    from novel.planning.book.materials import specification
    from novel.workflow.continue_book.run import Continuation
    from tests.test_volume_boundary import story as full_volume

    run, script = full_volume(opened, first_lock, library)
    db = run.service.db

    def scope(c):
        s = graph.head(c, run.service.book)
        original = c.execute(
            "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (s.book_id,)
        ).fetchone()
        assert specification(original)["chapters"] == 5
        plan = book.results(c, s)
        assert plan.layout.ends == (4, 5) and plan.proposal.要求落实表[0].止章 == 5
        assert not c.execute("SELECT 1 FROM terminal_permits").fetchone()
        assert not c.execute("SELECT 1 FROM delivery_freezes").fetchone()
        assert not c.execute(
            """SELECT 1 FROM tasks WHERE chapter>? OR acceptance IN ('F03','F04','F05','export')""",
            (s.last_chapter,),
        ).fetchone()
        return original["input_sha256"], plan.digest, plan.receipt

    original = db.read(scope)
    cut = run.run(through=2, boundary=True)
    assert cut.snapshot.last_chapter == 2 and cut.stage == "impact"
    assert not cut.frames[-1].terminal and cut.receipt.successors == (cut.task,)
    assert db.read(scope) == original
    calls = len(script.calls)
    # Rebuild the gateway and the runner with only the outstanding model replies.
    resumed = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    for limit in (2, 1):
        same = resumed.run(through=limit, boundary=True)
        assert (same.snapshot, same.receipt, same.task) == (cut.snapshot, cut.receipt, cut.task)
    assert len(script.calls) == calls
    step = resumed.run(through=3, boundary=True)
    assert step.snapshot.last_chapter == 3 and step.stage == "impact"
    assert step.frames[1].receipt == cut.receipt.receipt_id and db.read(scope) == original
    assert script.calls[calls][0] == ("P07", "main") and "查清2号船" in script.calls[calls][1]
    end = resumed.run(through=4, boundary=True)
    assert end.snapshot.last_chapter == 4 and end.stage == "F02"
    assert resumed.run(through=4, boundary=True).task == end.task
    assert not script.queue and not any(frame.terminal for frame in end.frames)
    assert [key[0] for key, _, _ in script.calls].count("W04") == 3
    assert db.read(scope) == original


def test_case_E14_drafting_refreshes_authorized_seam_and_day_each_chapter(
    first_lock, opened, library
):
    from novel.memory.search import View, Visible
    from novel.workflow.continue_book.run import DraftContext
    from ops.story_draft import runner

    drafted = []

    def context(snapshot, plan):
        n = plan.chapter
        assert n == snapshot.last_chapter + 1
        drafted.append(n)
        position = n - 1
        start = line(position).index(f"查清{position}号船")

        def visible(c, root):
            assert root["task_id"] == plan.task
            return View(
                snapshot,
                plan.task,
                "P08",
                position,
                1,
                n,
                (Visible((position, 1), position, position, start),),
            )

        return DraftContext(moments=(n,), contexts={1: {"speaker": "沈禾"}}, seam_authority=visible)

    baseline, script = story(opened, first_lock, library)
    run = runner(
        baseline.gateway, baseline.store, baseline.receivers, baseline.comparison, drafting=context
    )
    result = run.run(through=3)
    assert drafted == [2, 3] and result.frames[0].receipt == first_lock.receipt_id
    for n, packet in enumerate(script.streams.values(), 2):
        previous = line(n - 1)
        assert packet.compiled.user.endswith(previous[previous.index(f"查清{n - 1}号船") :])
        assert previous not in packet.compiled.user
    assert [frame.moment for frame in result.frames[1:]] == [2, 3]
    for role in ("V01", "V02"):
        checks = [text for (key, _), text, _ in script.calls if key == role]
        assert len(checks) == 2
        for n, text in enumerate(checks, 2):
            previous = line(n - 1)
            assert previous[previous.index(f"查清{n - 1}号船") :] in text


def test_case_E14_drafting_required_lookup_stops_before_approval(first_lock, opened, library):
    from novel.core.rights import Receiver
    from novel.learning.question import Desk
    from novel.workflow.continue_book.run import DraftContext
    from novel.writing.examples import Examples, Voice
    from tests.test_writer_examples import PERMIT

    def examples(unit):
        assert unit is None
        desk = Desk(
            run.gateway,
            run.gateway,
            lambda _: PERMIT,
            Receiver("L04", "deepseek", "cn", 0, False, False),
            public.REVIEWER,
        )
        return Examples(desk, voice=Voice(previous=("旁观", "")))

    run, script = story(
        opened, first_lock, library, context=lambda *_: DraftContext(examples=examples)
    )
    script.queue.insert(
        5, (("L04", "main"), dict(决定="先查本书", 对象="账册", 问题="谁持有账册？"), ())
    )
    for _ in range(2):
        with pytest.raises(ValueError, match="release_W02"):
            run.run(through=2)
        assert run.replay.resume().receipt == first_lock
    assert [k for (k, _), _, _ in script.calls][-2:] == ["P08", "L04"]
    assert script.queue[0][0] == ("W01", "main")


def _replace(script, i, answer, *needs):
    key, _, _ = script.queue[i]
    script.queue[i] = key, answer, needs


def variation(first_lock, opened, library, ending, *, result="查清2号船", start=None, context=None):

    run, script = story(opened, first_lock, library, context=context)
    phrase = line(2).replace("查清2号船", result)
    full = phrase + "\n" + ending
    event = action(phrase, "沈禾", "原账册", "查验", "核实到港", result)
    event["感知者"] = [dict(原称="沈禾", 所见所闻=result)]
    _replace(script, 6, full, "查清1号船")
    _replace(script, 7, flow.pickup.answer(event, coverage=(1, 2)), ending)
    anchor = start or result
    template = script.queue[9][1]
    template["起点原句"][0]["原句"] = anchor
    _replace(script, 9, template, anchor, ending)
    _replace(script, 10, script.queue[10][1], anchor)
    task = script.queue[11][1]
    task["给主笔的任务"] = task["给主笔的任务"].replace("查清2号船", anchor)
    _replace(script, 11, task, anchor)
    _replace(script, 13, line(3), anchor)
    return run, script


@pytest.mark.parametrize(
    "ending,result",
    [
        ("水面上，只剩下一圈一圈的涟漪。", "查清2号船"),
        ("“你还回来么？”", "查清二号船"),
        ("他一时没敢抬头。", "查清2号船"),
    ],
)
def test_case_E14_natural_tail_after_signed_result(first_lock, opened, library, ending, result):
    run, script = variation(first_lock, opened, library, ending, result=result)
    prev = run.run(through=2)
    sealed = prev.frames[-1]
    assert sealed.version.locate(2, ending).unique()
    after = run.run(through=3)
    assert after.snapshot.last_chapter == 3, run.service.db.read(
        lambda c: graph.current(c, run.service.book, after.task)["reason"]
    )
    assert after.frames[1].receipt == sealed.receipt
    assert after.frames[1].version.text.sha256 == sealed.version.text.sha256
    assert not script.queue


def test_case_E14_question_answer_at_new_day(first_lock, opened, library):
    from novel.memory.search import View, Visible
    from novel.workflow.continue_book.run import DraftContext

    ending = "“你还回来么？”"
    response = "“不回了。”他把船票推还给许川。\n" + line(3)

    def context(snapshot, plan):
        if plan.chapter == 2:
            return DraftContext(moments=(2,))

        def allow(c, task):
            return View(
                snapshot,
                plan.task,
                "P08",
                2,
                1,
                3,
                (Visible((2, 1), 2, 2, line(2).index("查清")), Visible((2, 2), 2, 2)),
            )

        return DraftContext(moments=(3,), seam_authority=allow)

    run, script = variation(first_lock, opened, library, ending, context=context)
    _replace(script, 13, response, ending)
    event = script.queue[14][1]["变化"][0]
    event["引句"][0]["段号"] = 2
    _replace(script, 14, flow.pickup.answer(event, coverage=(1, 2)), ending)
    state = run.run(through=3)
    assert state.snapshot.last_chapter == 3 and not script.queue
    assert state.frames[2].version.locate(1, response.splitlines()[0]).unique()
    for role in ("P07", "P08", "W01", "W04", "V01", "V02"):
        last = [body for (key, _), body, _ in script.calls if key == role][-1]
        assert ending in last, role
    assert state.frames[1].moment == 2 and state.frames[2].moment == 3


@pytest.mark.parametrize("switch", [True, False])
def test_case_H15_writer_study_uses_confirmed_change_without_private_tail(
    first_lock, opened, library, switch
):
    from types import SimpleNamespace

    from novel.core.rights import Receiver
    from novel.prompts import RoundKey, load_registry
    from ops.story_chapter import WriterStudy
    from tests.test_writer_examples import PERMIT

    run, script = story(opened, first_lock, library)
    key = RoundKey("W04")
    registry = load_registry(key)
    external = registry.resolve(key, external=True)
    # Only model I/O is replayed. The serial binding itself creates the H15 desk and voice.
    session = SimpleNamespace(
        gateway=run.gateway,
        profiles={
            key: registry.resolve(key),
            (key, external.digest): None,
            "L04": None,
            "W01": None,
        },
        receivers={
            "L04": Receiver("L04", "deepseek", "cn", 0, False, False),
            "W01": public.REVIEWER,
        },
    )
    binding = WriterStudy(None, library, lambda _: PERMIT, pytest.fail, pytest.fail)
    run.drafting = binding.drafting(session)
    if switch:
        script.queue[2][1]["场次与候选材料编号"][0]["视角"] = "旁观"
        task = "从旁观此刻可见的现场接起。沈禾当着许川用原账册查验名册，查清2号船，写到目送渡船。"
        _replace(script, 4, dict(给主笔的任务=task), "旁观")
        _replace(script, 6, line(2), "旁观")
        script.queue.insert(5, (("L04", "main"), dict(决定="直接继续"), ("旁观",)))
    assert run.run(through=2).snapshot.last_chapter == 2
    assert run.run(through=2).snapshot.last_chapter == 2
    assert [key for (key, _), _, _ in script.calls].count("L04") == int(switch)
    packet = next(iter(script.streams.values()))
    assert not packet.compiled.reading
    if switch:
        for (role, _), text, _ in script.calls:
            if role in ("L04", "W04"):
                assert "查清1号船" not in text and "旁观" in text


def test_case_E14_new_view_does_not_receive_prior_private_cue(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    script.queue[2][1]["场次与候选材料编号"][0]["视角"] = "旁观"
    task = "从旁观此刻可见的现场接起。沈禾当着许川用原账册查验名册，查清2号船，写到目送渡船。"
    _replace(script, 4, dict(给主笔的任务=task), "旁观")
    _replace(script, 6, line(2), "旁观")
    after = run.run(through=2)
    assert after.snapshot.last_chapter == 2 and after.frames[0].receipt == first_lock.receipt_id
    for role in ("P08", "W04", "V01"):
        body = next(text for (k, _), text, _ in script.calls if k == role)
        assert "查清1号船" not in body
        assert "旁观" in body
    first_packet = next(iter(script.streams.values()))
    assert first_packet.compiled.user.endswith("从旁观此刻可见的现场接起。")


@pytest.mark.parametrize("literal,point", [(False, True), (False, False), (True, True)])
def test_case_E14_pointer_binds_action_to_observed_change(
    first_lock, opened, library, literal, point
):
    from novel.planning.chapter import continuation

    result = "查清2号船" if literal else "二号船那一格的红戳，果然和码头留底的一样"
    run, script = variation(first_lock, opened, library, "水声渐远。", result=result)
    script.queue[7][1]["变化"][0]["附项"]["结果"] = "查清2号船"
    if point:
        _replace(script, 8, "point")
    after = run.run(through=2)
    f = after.frames[-1]
    assert f.chapter == 2
    assert [list(r) for r in f.request.payload.get("pointed", ())] == ([[1, 1, 1]] if point else [])
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    cue = svc.db.read(lambda c: continuation.read(c, store, after.snapshot, f.receipt))
    assert cue.direct is (point or literal)
    if cue.direct:
        assert cue.pin.quote == result


def test_case_E14_false_pointer_cannot_certify_opposite(first_lock, opened, library):
    run, script = variation(first_lock, opened, library, "风吹散了雾。", result="还未查清2号船")
    _replace(script, 8, "point")
    script.queue.insert(9, (("V02", "compare"), "point", ("本项初判",)))
    with pytest.raises(ValueError, match="unproved_action"):
        run.run(through=2)
    assert run.replay.resume().receipt == first_lock


def test_case_E14_semantic_recheck_preserves_literary_evidence(first_lock, opened, library):
    original = "二号船那一格的红戳，果然和码头留底的一样"
    run, script = variation(first_lock, opened, library, "水声渐远。", result=original)
    script.queue[7][1]["变化"][0]["附项"]["结果"] = "船号二的查证已有定论"
    _replace(script, 8, "point")
    script.queue.insert(9, (("V02", "compare"), "correct", ("本项初判", original)))
    script.queue.insert(10, (("V02", "compare"), "point", ("查清2号船", original)))
    state = run.run(through=2)
    assert state.snapshot.last_chapter == 2
    assert state.frames[1].version.locate(1, original).unique()
    assert state.frames[1].request.payload["pointed"]
    after = run.run(through=3)
    assert after.snapshot.last_chapter == 3 and not script.queue
    assert after.frames[1].receipt == state.frames[1].receipt
    assert len([k for (k, _), _, _ in script.calls if k == "V02"]) == 4
    for role in ("P07", "W04"):
        assert original in [body for (k, _), body, _ in script.calls if k == role][-1]


@pytest.mark.parametrize("who,what", [("许川", "原账册"), ("沈禾", "副册")])
def test_case_E14_wrong_participant_cannot_create_lock(first_lock, opened, library, who, what):
    run, script = story(opened, first_lock, library)
    text = f"{who}在渡口翻开{what}，查清2号船。"
    _replace(script, 6, text, "查清1号船")
    event = action(text, who, what, "查验", "已查清", "查清2号船")
    _replace(script, 7, flow.pickup.answer(event), text)
    _replace(script, 8, "point")
    with pytest.raises(ValueError, match="unproved_action"):
        run.run(through=2)
    assert run.replay.resume().receipt == first_lock


def test_case_E14_hearsay_with_correct_names_cannot_be_a_personal_check(
    first_lock, opened, library
):
    run, script = story(opened, first_lock, library)
    text = "沈禾听说有人从原账册里查清2号船，心里仍不肯信。"
    _replace(script, 6, text, "查清1号船")
    event = dict(
        action(text, "沈禾", "原账册", "查验", "查清2号船"),
        种类="知情",
        附项=dict(命题="查清2号船", 途径="转告", 态度="存疑"),
    )
    _replace(script, 7, flow.pickup.answer(event), text)
    _replace(script, 8, "point")
    script.queue.insert(9, (("V02", "compare"), "point", ("本项初判", text)))
    with pytest.raises(ValueError, match="unproved_action"):
        run.run(through=2)
    assert run.replay.resume().receipt == first_lock
    assert [k for (k, _), _, _ in script.calls].count("V02") == 2


@pytest.fixture
def quay_contract(request, monkeypatch):
    """Enter the boundary on P03's original signed window, before chapter one locks."""
    draft_window = volume.draft
    place = getattr(request, "param", "渡口")
    rule = "须当众报出船号" if place == "不限" else "须在渡口当众报出船号"

    def window(*args, **kwargs):
        data = draft_window(*args, **kwargs)
        second = data["近期行动"][1]["有序行动"][0]
        second["预期结果"][0]["场合"] = place
        second["可改范围"].update(可变处="查验手法", 保留边界=rule)
        return data

    monkeypatch.setattr(volume, "draft", window)
    return request.getfixturevalue("first_lock"), rule


@pytest.mark.parametrize(
    "site,report,witnesses,accepted",
    [
        pytest.param("渡口", "随即当众报出船号。", (), True, id="public"),
        pytest.param("库房", "随即当众报出船号。", (), False, id="wrong-site"),
        pytest.param(
            "渡口",
            "等旁人都散了，才私下把船号报给许川。",
            (("许川", "私下把船号报给许川"),),
            False,
            id="private",
        ),
        pytest.param(
            "渡口",
            "扬声报了船号。许川听见“二号”便起身，贺老听见“二号”也跟着解了缆。",
            (("许川", "许川听见“二号”便起身"), ("贺老", "贺老听见“二号”也跟着解了缆")),
            True,
            id="witnessed",
        ),
    ],
)
def test_case_E14_boundary_survives_roll_and_writer_until_lock(
    quay_contract, opened, library, site, report, witnesses, accepted
):
    first_lock, rule = quay_contract
    run, script = story(opened, first_lock, library)
    # P08's brief omits the rule. W04 must still receive the approved boundary.
    assert rule not in script.queue[4][1]["给主笔的任务"]
    line2 = f"沈禾在{site}翻开原账册，指着红戳查清2号船，{report}"
    change = action(line2, "沈禾", "原账册", "查验", "查验完毕", "查清2号船")
    change["附项"]["地点"] = site
    change["感知者"] = [dict(原称="沈禾", 所见所闻="查清2号船")]
    for name, hearing in witnesses:
        assert name in line2 and hearing in line2
        change["感知者"].append(dict(原称=name, 所见所闻=hearing))
    _replace(script, 6, line2, rule, "渡口")
    _replace(script, 7, flow.pickup.answer(change), line2)
    _replace(script, 8, "point", rule, line2)
    if accepted:
        done = run.run(through=2)
        assert done.snapshot.last_chapter == 2 and done.frames[-1].request.payload["pointed"]
        assert run.replay.resume().receipt == done.receipt
    else:
        script.queue.insert(9, (("V02", "compare"), "point", ("本项初判", rule, line2)))
        with pytest.raises(ValueError, match="unproved_action"):
            run.run(through=2)
        assert run.replay.resume().receipt == first_lock
        assert [k for (k, _), _, _ in script.calls].count("V02") == 2
    messages = {key: text for (key, _), text, _ in script.calls}
    for key in ("P07", "P08", "W04", "V02"):
        assert rule in messages[key]
    assert "船主等着结账" not in messages["W04"]


@pytest.mark.parametrize(
    "occasion,rule",
    [("库房", None), ("不限", None), ("渡口", "无"), ("渡口", "未说明"), ("渡口", "conflict")],
)
def test_case_E14_boundary_survives_lower_plan_changes(
    quay_contract, opened, library, occasion, rule
):
    from novel.gateway.dispatch import DispatchError

    first_lock, inherited = quay_contract
    run, script = story(opened, first_lock, library)
    key, proposal, _ = script.queue[2]
    assert key == ("P07", "main")
    candidate = proposal["必要结果及依据"][0]
    candidate["预期结果"][0]["场合"] = occasion
    if rule == "conflict":
        candidate["行动"]["描述"] = "查明后仅私下报出船号"
    elif rule:
        candidate["可改范围"]["保留边界"] = rule
    with pytest.raises(DispatchError, match="schema_error"):
        run.run(through=2)
    assert [k for k, _, _ in script.calls] == [
        ("P03", "rolling"),
        ("P02", "volume"),
        ("P07", "main"),
    ]
    assert inherited in script.calls[-1][1]
    assert run.replay.resume().receipt == first_lock


@pytest.mark.parametrize("quay_contract", ["不限"], indirect=True)
def test_case_E14_boundary_survives_local_method_and_place(quay_contract, opened, library):
    first_lock, rule = quay_contract
    run, script = story(opened, first_lock, library)
    stage = script.queue[2][1]["必要结果及依据"][0]
    assert stage["预期结果"][0]["场合"] == "不限"
    stage["预期结果"][0]["场合"] = "西堤"
    stage["行动"]["描述"] = "沈禾取一张薄纸覆在船号上，核对原账册上的压痕。"
    script.queue[3][1]["核对项"][-1]["原句"] = stage["行动"]["描述"]
    text = "沈禾在西堤摊开原账册，借薄纸上的压痕查清2号船，冲排队的人喊了船号。"
    change = action(text, "沈禾", "原账册", "查验", "核验完毕", "查清2号船")
    change["附项"]["地点"] = "西堤"
    change["感知者"] = [dict(原称="排队的人", 所见所闻="冲排队的人喊了船号")]
    _replace(script, 6, text, rule, "西堤")
    _replace(script, 7, flow.pickup.answer(change), text)
    _replace(script, 8, "point", rule, text)
    done = run.run(through=2)
    assert done.snapshot.last_chapter == 2 and done.frames[-1].request.payload["pointed"]
    assert run.replay.resume().receipt == done.receipt


def test_case_E14_boundary_cannot_be_reversed_in_writer_assignment(quay_contract, opened, library):
    from novel.gateway.dispatch import DispatchError

    first_lock, rule = quay_contract
    run, script = story(opened, first_lock, library)
    key, reply, _ = script.queue[4]
    assert key[0] == "P08"
    reply["给主笔的任务"] += "只私下报出船号。"
    with pytest.raises(DispatchError, match="schema_error"):
        run.run(through=2)
    assert script.calls[-1][0][0] == "P08" and rule in script.calls[-1][1]
    assert run.replay.resume().receipt == first_lock


@pytest.fixture
def new_arrivals(request, monkeypatch, mode):
    """Two *planned* participants, neither of whom occurs in the opening or first lock."""
    original = volume.draft

    def window(*args, **kwargs):
        data = original(*args, **kwargs)
        for entry in data["近期行动"][1:3]:
            a = entry["有序行动"][0]
            a["执行者"] = ["拟议人物:桑九"]
            a["对象"] = ["拟议物件:朱漆牌"]
            a["预期结果"][0].update(对象=a["对象"], 受众=["实体1"])
            if mode == "action-target" or mode.endswith("-implicit"):
                a["预期结果"][0]["对象"] = []
            a["行动"]["描述"] = f"桑九在沈禾面前查验朱漆牌，查清{entry['章号']}号船。"
            if mode in ("scene-rule", "private-reason", "empty-rule") and entry["章号"] == 2:
                a["可改范围"].update(办法=False, 可变处="无", 保留边界=FIXED)
                a["行动"]["描述"] = FIXED
                if mode == "private-reason":
                    a["行动"]["描述"] += "船主日后会凭泥印认出他。"
                if mode == "empty-rule":
                    a["可改范围"]["保留边界"] = a["行动"]["描述"] = "无。"
            if mode.startswith("handoff"):
                if entry["章号"] == 2:
                    a["行动"]["描述"] = "桑九亲手制牌，取得朱漆牌。"
                    a["预期结果"][0].update(动作="取得", 完成标准="取得朱漆牌", 受众=[])
                else:
                    a["行动"]["描述"] = "桑九把朱漆牌交给沈禾。"
                    a["预期结果"][0].update(动作="交给", 完成标准="沈禾收到朱漆牌")
        if mode.removesuffix("-implicit") == "handoff-equivalent" and len(data["近期行动"]) == 4:
            check = data["近期行动"][3]["有序行动"][0]
            check["行动"]["描述"] = "沈禾用接到的朱漆牌核对渡船。"
            check["对象"] = ["拟议物件:朱漆牌"]
            check["预期结果"][0].update(对象=check["对象"], 受众=[])
        return data

    monkeypatch.setattr(volume, "draft", window)
    return request.getfixturevalue("first_lock")


FIXED = "桑九当着沈禾的面抹去朱漆牌上的泥。"


@pytest.mark.parametrize("mode", ["scene-rule", "private-reason", "empty-rule"])
def test_case_E14_first_method_requires_a_released_sentence(new_arrivals, opened, library, mode):
    run, script = story(opened, new_arrivals, library)
    text, brief, change = _check_token("朱漆牌")[0]
    _replace(
        script, 4, dict(给主笔的任务=f"查清1号船。{brief}，写到目送渡船。"), FIXED, "查清1号船"
    )
    _replace(script, 6, text, FIXED)
    _replace(script, 7, flow.pickup.answer(change), text)
    _replace(script, 8, "point", text)
    if mode in ("private-reason", "empty-rule"):
        with pytest.raises(ValueError, match="method_needs_evidence"):
            run.run(through=2)
        assert not {"P08", "W04"} & {k[0] for k, _, _ in script.calls}
        assert run.replay.resume().receipt == new_arrivals
        return
    locked = run.run(through=2)
    assert locked.snapshot.last_chapter == 2 and run.replay.resume().receipt == locked.receipt
    packets = {key[0]: msg for key, msg, _ in script.calls}
    for role in ("P08", "W04"):
        assert packets[role].count(FIXED) == 1 and "认出他" not in packets[role]


def _make_and_pass():
    from tests.test_transfer import item

    made = "渡口的炉火渐暗。沈禾看着桑九亲手削木、髹漆、刻号，终于取得朱漆牌。"
    received = "桑九把朱漆牌交给沈禾，等他接稳了才松手。渡口的缆绳吱呀一声。"
    first = action(made, "桑九", "朱漆牌", "取得", "已持有", "取得朱漆牌")
    first["前态"] = "新制"
    second = item(received, name="朱漆牌", giver="桑九", recipient="沈禾")
    second["前态"] = "桑九持有"
    return [
        (made, "沈禾看着桑九在渡口制牌，取得朱漆牌", first),
        (received, "桑九在渡口把朱漆牌交给沈禾，沈禾收到朱漆牌", second),
    ]


@pytest.mark.parametrize("mode", ["handoff"])
@pytest.mark.parametrize(
    "case", ["received", "intent", "wrong-recipient", "wrong-version", "namesake", "twice"]
)
def test_case_E14_joint_evidence_for_a_local_handoff(new_arrivals, opened, library, case):
    from novel.memory.continuity import read
    from tests.test_transfer import item

    run, script = story(opened, new_arrivals, library)
    made, exchange = _make_and_pass()
    start = "查清1号船"
    _replace(script, 4, dict(给主笔的任务=start + made[1] + "，写到目送渡船。"), start)
    _replace(script, 6, made[0], "桑九", "朱漆牌")
    work = action(made[0], "桑九", "朱漆牌", "制作", "已制成", "已制成朱漆牌")
    _replace(script, 7, flow.pickup.answer(work, made[2]), made[0])
    _replace(script, 8, "joint", made[0])
    script.queue[9][1]["起点原句"][0]["原句"] = made[0]
    for i in (9, 10):
        _replace(script, i, script.queue[i][1], made[0])
    start = "从沈禾此刻可见的现场接起。"
    _replace(script, 11, dict(给主笔的任务=start + exchange[1] + "，写到目送渡船。"), start)
    who = "许川" if case == "wrong-recipient" else "沈禾"
    what = "朱漆牌副本" if case == "wrong-version" else "朱漆牌"
    beginning = "桑九隔着木栏把朱漆牌递向沈禾。"
    if case == "namesake":
        beginning = "另一个也叫桑九的伙计把朱漆牌递向沈禾。"
    ending = f"渡口的缆绳吱呀一声，{who}从桑九手里接过{what}。"
    sent = item(beginning, name="朱漆牌", giver="桑九", recipient="沈禾", after="已交出")
    received = item(ending, name=what, giver="桑九", recipient=who)
    if case == "intent":
        beginning = "桑九想把朱漆牌送给沈禾。"
        ending = "渡口一声船笛，沈禾还在等桑九交付朱漆牌。"
        sent = action(beginning, "桑九", "朱漆牌", "形成意图", "有意交付", "有意交付")
        received = action(ending, "沈禾", "朱漆牌", "等候", "仍在等待", "仍在等待")
    else:
        sent["前态"] = received["前态"] = "桑九持有"
    rows = [sent, received]
    if case == "twice":
        # Two actual receipts with a return between them. Neither has been singled out.
        beginning = "沈禾先从桑九手里接过朱漆牌。"
        back = "沈禾把朱漆牌递回去，桑九接稳了。"
        rows = [
            item(beginning, name="朱漆牌", giver="桑九", recipient="沈禾"),
            item(back, name="朱漆牌", giver="沈禾", recipient="桑九"),
            received,
        ]
        rows[0]["前态"], rows[1]["前态"] = "桑九持有", "沈禾持有"
        beginning += back
    text = beginning + ending
    _replace(script, 13, text, "桑九", "朱漆牌")
    _replace(script, 14, flow.pickup.answer(*rows), text)
    _replace(script, 15, "joint-namesake" if case == "namesake" else "joint", text)
    if case == "intent":
        script.queue.append(script.queue[-1])  # V02 revisits the unsupported claim once.
    before = run.run(through=2)
    assert tuple(map(tuple, before.frames[-1].request.payload["pointed"])) == ((1, 1, 2),)
    if case != "received":
        with pytest.raises(ValueError, match="unproved_action"):
            run.run(through=3)
        assert run.replay.resume().receipt == before.receipt
        return
    done = run.run(through=3)
    saved = run.replay.resume()
    assert saved.receipt == done.receipt and not script.queue
    assert tuple(map(tuple, saved.frames[-1].request.payload["pointed"])) == ((1, 1, 2),)
    assert tuple(map(tuple, saved.frames[-1].request.payload["dispatches"])) == ((2, 1),)
    history = run.service.db.read(lambda c: read(c, run.store, saved.snapshot))
    asset = history.entity("拟议物件:朱漆牌")
    giver = history.entity("拟议人物:桑九")
    assert history.holding(asset, 1).row.source.quote == ending
    events = [e for e in history.projection.events if e.chapter == 3]
    assert [e.row.source.quote for e in events] == [beginning, ending]
    for e in events:
        parties = {p.role: p.entity for p in e.parties}
        assert (parties["交出方"], parties["对象"], parties["接收方"]) == (giver, asset, 1)
    assert history.view.amount(f"实体{asset}", "持有", f"实体{giver}") == 0
    assert not history.view.in_transit


def _check_token(token):
    texts = [
        f"渡口吹来一阵腥风。桑九当着沈禾的面抹去{token}上的泥，查清2号船。",
        "沈禾还在渡口等。桑九把朱漆牌翻过来，借着余晖查清3号船。",
    ]
    return [
        (
            text,
            f"让沈禾看桑九在渡口查验朱漆牌，查清{n}号船",
            action(text, "桑九", token, "查验", "查验完毕", f"查清{n}号船"),
        )
        for n, text in enumerate(texts, 2)
    ]


@pytest.mark.parametrize(
    "mode",
    [
        "witnessed",
        "handoff",
        "handoff-equivalent",
        "handoff-no-holding",
        "handoff-namesake",
        "handoff-namesake-missed",
        "confirmed",
        "action-target",
        "wrong-object",
        "rollback",
    ],
)
def test_case_E14_first_proposals_become_permanent_only_on_proof(
    new_arrivals, opened, library, mode
):
    _first_proposals(new_arrivals, opened, library, mode)


@pytest.mark.parametrize("mode", ["witnessed-implicit", "handoff-equivalent-implicit"])
def test_case_E14_implicit_object_survives_reopen(new_arrivals, opened, library, mode):
    _first_proposals(new_arrivals, opened, library, mode.removesuffix("-implicit"))


@pytest.mark.parametrize("mode", ["witnessed", "witnessed-implicit"])
def test_case_E14_resolved_target_survives_chapter_refinement(new_arrivals, opened, library, mode):
    _first_proposals(new_arrivals, opened, library, "witnessed", restate=True)


def _first_proposals(new_arrivals, opened, library, mode, *, restate=False):
    from novel.core.runtime import Phase
    from novel.memory.continuity import read
    from novel.workflow.continue_book.run import Continuation
    from tests.test_volume_boundary import story as full_volume

    use = mode == "handoff-equivalent"
    run, script = (full_volume if use else story)(opened, new_arrivals, library)
    token = "白木牌" if mode == "wrong-object" else "朱漆牌"
    scenes = _make_and_pass() if mode.startswith("handoff") else _check_token(token)
    if mode == "handoff-equivalent":
        scenes[0][2]["后态"] = "已取得"
    if mode == "handoff-no-holding":
        # The V01 result alone must not settle an acquisition without custody.
        scenes[0][2].update(前态="待证", 后态="已刻好")
    if mode.startswith("handoff-namesake"):
        from tests.test_transfer import item

        other = "另一个也叫桑九的伙计把朱漆牌交给沈禾，等他接稳了才松手。渡口的缆绳吱呀一声。"
        scenes[1] = (
            other,
            scenes[1][1],
            item(other, name="朱漆牌", giver="桑九", recipient="沈禾"),
        )
    texts = [text for text, _, _ in scenes]
    for n, (text, brief, change) in enumerate(scenes, 2):
        step = 4 if n == 2 else 11
        # P07 can read the exact prior line. A non-actor viewpoint cannot
        # inherit the new actor's direct perception at P08 or W04.
        origin = "查清1号船" if n == 2 else "从沈禾此刻可见的现场接起。"
        if restate:
            a = script.queue[step - 2][1]["必要结果及依据"][0]
            out = a["预期结果"][0]
            out["对象"] = [] if out["对象"] else a["对象"]
        if mode == "witnessed":
            script.queue[step - 2][1]["场次与候选材料编号"][0]["视角"] = "拟议人物:桑九"
            change["感知者"].append(dict(原称="桑九", 所见所闻=f"查清{n}号船"))
            origin = "从桑九此刻可见的现场接起。" if n == 2 else "查清2号船"
            brief = f"跟随桑九在沈禾面前查验朱漆牌，查清{n}号船"
        if n == 3:
            pin = origin if mode == "witnessed" else texts[0]
            template = script.queue[9][1]
            template["起点原句"][0]["原句"] = pin
            _replace(script, 9, template, pin)
            _replace(script, 10, script.queue[10][1], pin)
        task = f"{origin}{brief}，写到目送渡船。"
        _replace(script, step, dict(给主笔的任务=task), origin)
        _replace(script, step + 2, text, "桑九", "朱漆牌", origin)
        _replace(script, step + 3, flow.pickup.answer(change), text)
        ruling = "namesake" if mode == "handoff-namesake" and n == 3 else "point"
        _replace(script, step + 4, ruling, text)

    if use:
        # The original mandate and opening record contain neither the token nor its maker.
        origin = texts[-1]
        fourth = script.queue[16][1]
        fourth["起点原句"][0]["原句"] = origin
        _replace(script, 16, fourth, origin)
        _replace(script, 17, script.queue[17][1], origin)
        start = "从沈禾此刻可见的现场接起。"
        brief = start + "沈禾在渡口查验朱漆牌，查清4号船，写到目送渡船。"
        _replace(script, 18, dict(给主笔的任务=brief), start)
        used = "沈禾把朱漆牌往舷边的缺口一按，严丝合缝。这下查清4号船了。渡口的船篷次第退远。"
        _replace(script, 20, used, start, "朱漆牌")
        check = action(used, "沈禾", "朱漆牌", "查验", "核实船号", "查清4号船")
        _replace(script, 21, flow.pickup.answer(check), used)
        _replace(script, 22, "point", used)

    def proposals(c):
        return [
            tuple(r)
            for r in c.execute(
                "SELECT chapter,proposal,entity_id FROM chapter_entities WHERE proposal IS NOT NULL ORDER BY proposal"
            )
        ]

    assert not run.service.db.read(proposals)
    if mode == "rollback":
        clock = opened[1][1][3]

        def interrupt(e):
            if e.phase == Phase.BEFORE_COMMIT and e.key.operation == "lock":
                raise RuntimeError("interrupted_lock")

        clock.pause = interrupt
        with pytest.raises(RuntimeError, match="interrupted_lock"):
            run.run(through=2)
        clock.pause = lambda _: None
        assert run.replay.resume().receipt == new_arrivals and not run.service.db.read(proposals)
        return
    if mode in ("wrong-object", "handoff-no-holding"):
        with pytest.raises(ValueError, match="unproved_action"):
            run.run(through=2)
        assert run.replay.resume().receipt == new_arrivals and not run.service.db.read(proposals)
        return

    second = run.run(through=2)
    assert second.snapshot.last_chapter == 2 and second.frames[-1].request.payload["pointed"]
    if mode == "action-target":
        packets = {card: text for (card, _), text, _ in script.calls}
        for card in ("P08", "W04"):
            assert "对象为朱漆牌，受众为沈禾" in packets[card]
            assert "拟议物件:" not in packets[card]
        assert r"\"对象\":[\"拟议物件:朱漆牌\"]" in packets["V02"]
    issued = run.service.db.read(proposals)
    assert [(n, k) for n, k, _ in issued] == [(2, "拟议人物:桑九"), (2, "拟议物件:朱漆牌")]
    actor, target = (n for _, _, n in issued)
    assert actor != target
    restarted = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    restored = restarted.replay.resume()
    assert restored.receipt == second.receipt

    def history(checkpoint):
        return run.service.db.read(
            lambda c: read(
                c, restarted.store, checkpoint.snapshot, receipt=checkpoint.receipt.receipt_id
            )
        )

    prior = history(restored)
    key, maker = f"实体{target}", f"实体{actor}"
    assert prior.view.amount(key, "持有", maker) == int(mode.startswith("handoff"))
    assert prior.view.amount(key, "所有", maker) == prior.view.amount(key, "持有", "实体1") == 0
    if mode == "witnessed":
        assert [k.text for k in prior.projection.known(actor)] == ["查清2号船"]
        assert all(
            "查清1号船" not in msg for (role, _), msg, _ in script.calls if role in ("P08", "W04")
        )
        from novel.planning.chapter import continuation

        cue = run.service.db.read(
            lambda c: continuation.read(
                c, run.store, restored.snapshot, restored.receipt.receipt_id
            )
        )
        assert cue.direct and cue.pin.quote == "查清2号船"
    if mode.startswith("handoff-namesake"):
        with pytest.raises(ValueError, match="unproved_action"):
            restarted.run(through=3)
        saved = restarted.replay.resume()
        assert saved.receipt == second.receipt and run.service.db.read(proposals) == issued
        assert history(saved).view.amount(key, "持有", maker) == 1
        return
    third = restarted.run(through=3)
    assert third.snapshot.last_chapter == 3
    assert len(script.queue) == (7 if use else 0)
    assert third.frames[1].receipt == second.receipt.receipt_id
    assert run.service.db.read(proposals) == issued
    current = history(third)
    projection = current.projection
    assert projection.view.amount("实体2", "持有", "实体1") == 1
    assert projection.view.amount(key, "持有", maker) == 0
    assert projection.view.amount(key, "持有", "实体1") == int(mode.startswith("handoff"))
    assert (
        projection.view.amount(key, "所有", maker)
        == projection.view.amount(key, "所有", "实体1")
        == 0
    )
    events = [e for e in projection.events if e.chapter >= 2]
    assert [e.row.source.quote for e in events] == texts
    if mode.startswith("handoff"):
        from novel.planning.chapter.ledger import results
        from novel.planning.impact.match import compare

        assert prior.holding(target, actor) == events[0]
        assert current.holding(target, 1) == events[1]
        # Reopen the adopted action rather than constructing a permanent-ID equivalent.
        adopted = run.service.db.read(lambda c: results(c, third.frames[-1].request.expected))
        transfer = adopted.graph.actions[1]
        assert transfer.执行者 == ["拟议人物:桑九"]
        assert transfer.对象 == ["拟议物件:朱漆牌"]
        result = transfer.预期结果[0]
        for condition, expected in (("仍持有", "满足"), (maker + "仍持有", "待证")):
            match = compare(
                current, transfer, result, condition, tuple(events), identities=current.identities
            )
            assert match.status == expected
        assert (
            compare(
                prior, transfer, result, "仍持有", tuple(events), identities=prior.identities
            ).status
            == "待证"
        )
        with pytest.raises(ValueError, match="unconfirmed_holding"):
            current.holding(target, actor)
        assert {
            (p.role, p.entity) for p in events[-1].parties if p.role in ("交出方", "接收方")
        } == {("交出方", actor), ("接收方", 1)}
    for event in events:
        assert {
            (p.role, p.name, p.entity) for p in event.parties if p.role in ("主体", "对象")
        } == {
            ("主体", "桑九", actor),
            ("对象", "朱漆牌", target),
        }

    if use:
        reopened = Continuation(
            script.gateway(),
            run.store,
            run.receivers,
            run.comparison,
            policy=run.policy,
            against=run.against,
        )
        assert reopened.replay.resume().receipt == third.receipt
        after = reopened.run(through=4, boundary=True)
        assert not script.queue and after.stage == "F02" and after.snapshot.last_chapter == 4
        final = history(after)
        assert final.holding(target, 1) == events[1]
        assert final.view.amount(key, "持有", maker) == 0
        assert run.service.db.read(proposals) == issued
        assert {
            (p.role, p.entity)
            for p in final.projection.events[-1].parties
            if p.role in ("主体", "对象")
        } == {("主体", 1), ("对象", target)}
        packets = {card: text for (card, _), text, _ in script.calls[-7:]}
        for card in ("P07", "P02"):
            assert f"拟议物件:朱漆牌已登场为实体{target}" in packets[card]
            assert "当前持有者为实体1" in packets[card]
            assert texts[0] in packets[card] and texts[1] in packets[card]
        for card in ("P08", "W04"):
            assert "已登场为实体" not in packets[card] and texts[0] not in packets[card]
        assert "朱漆牌" in packets["W04"]


@pytest.mark.parametrize("mode", ["witness", "point"])
def test_case_E14_writer_witness_needs_independent_identification(
    first_lock, opened, library, mode
):
    run, script = story(opened, first_lock, library)
    seen = "杜棠亲眼看见那枚红戳"
    text = f"沈禾在渡口展开原账册，指着红戳查清2号船。{seen}，提笔把船号记在袖口。"
    event = action(text, "沈禾", "原账册", "查验", "查验完毕", "查清2号船")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="查清2号船"), dict(原称="杜棠", 所见所闻=seen)]
    _replace(script, 6, text, "查清1号船")
    _replace(script, 7, flow.pickup.answer(event), text)
    _replace(script, 8, mode, text)
    done = run.run(through=2)
    assert done.snapshot.last_chapter == 2
    assert all(
        "杜棠" not in body for (role, _), body, _ in script.calls if role not in ("V01", "V02")
    )
    state = run.replay.project(run.replay.resume().snapshot)
    observed = state.events[-1]
    assert observed.row.source.quote == text
    (viewer,) = [p for p in observed.parties if p.name == "杜棠"]
    assert viewer.role == "感知者" and viewer.text == seen
    if mode == "witness":
        assert viewer.entity and viewer.entity not in (1, 2)
        assert [(k.event, k.text) for k in state.known(viewer.entity)] == [(observed.event, seen)]
    else:
        assert viewer.entity is None


def test_case_E14_writer_appointment_and_place_survive_reopen(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    seen = "杜棠看见了那枚红戳"
    line = f"沈禾在渡口摊开原账册，查清2号船，{seen}。"
    office = "澄江社的老掌柜当场任命杜棠为巡河使。"
    step = "杜棠转进盐灯巷，在墙上画了一只眼睛。"
    event = action(line, "沈禾", "原账册", "查验", "查验完毕", "查清2号船")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="查清2号船"), dict(原称="杜棠", 所见所闻=seen)]
    appointed = dict(
        flow.pickup.statement("任职", office),
        主体="杜棠",
        对象="巡河使",
        前态="未任职",
        后态="受命",
        感知者=[],
        附项=dict(职位="巡河使", 组织="澄江社", 授予方="老掌柜", 性质="任命", 任期="待证"),
    )
    move = action(step, "杜棠", "墙", "画", "已画", "画了一只眼睛")
    move["附项"]["地点"] = "盐灯巷"
    greeting = "沈禾冲杜棠喊了声巡爷，对方回过头来。"
    address = dict(
        flow.pickup.statement("称谓", greeting),
        对象="杜棠",
        前态="杜棠",
        后态="巡爷",
        感知者=[dict(原称="沈禾", 所见所闻="对方回过头来")],
        附项=dict(原称="杜棠", 新称="巡爷", 听者=["杜棠"], 所指="杜棠", 场合="盐灯巷"),
    )
    _replace(script, 6, line + office + step + greeting, "查清1号船")
    _replace(script, 7, flow.pickup.answer(event, appointed, move, address), office)
    _replace(script, 8, "appointment", step)
    locked = run.run(through=2)
    assert locked.snapshot.last_chapter == 2
    assert all(
        all(x not in body for x in ("杜棠", "澄江社", "盐灯巷"))
        for (role, _), body, _ in script.calls
        if role not in ("V01", "V02")
    )
    from novel.memory import continuity

    current = run.replay.resume()
    chain = run.service.db.read(
        lambda c: continuity.read(
            c, run.store, current.snapshot, receipt=current.receipt.receipt_id
        )
    )
    events = chain.projection.events[-4:]
    assert [e.row.source.quote for e in events] == [line, office, step, greeting]
    people = [p.entity for e in events for p in e.parties if p.name == "杜棠" and p.role != "提及"]
    assert (
        people[0]
        and len(set(people)) == 1
        and all(
            any(p.entity == people[0] and p.role == role for p in e.parties)
            for e, role in zip(events, ("感知者", "主体", "主体", "听者"), strict=True)
        )
    )
    assert chain.address(1, people[0], people[0], "盐灯巷").citation.quote == "巡爷"
    assert chain.address(1, people[0], people[0], "渡口") is None
    assert chain.address(people[0], 1, people[0], "盐灯巷") is None
    assert not chain.entity("拟议人物:巡爷")
    others = {
        p.name: p.entity for e in events for p in e.parties if p.role in ("组织", "地点", "授予方")
    }
    ids = {people[0], others["澄江社"], others["盐灯巷"]}
    assert len(ids) == 3 and None not in ids
    assert others["老掌柜"] is None


@pytest.mark.parametrize("mode", ["kept", "passed", "namesake", "offered", "sent"])
def test_case_E14_unplanned_custody_after_reopen(first_lock, opened, library, mode):
    from novel.memory import continuity
    from tests.test_transfer import item

    run, script = story(opened, first_lock, library)
    actual = "沈禾在渡口翻开原账册，查清2号船。"
    event = action(actual, "沈禾", "原账册", "查验", "已查验", "查清2号船")
    who = "另一个也叫沈禾的伙计" if mode == "namesake" else "沈禾"
    made = f"{who}拿刀削成一枚竹筹，刻好船号，揣进了怀里。"
    obtain = action(made, "沈禾", "竹筹", "取得", "已持有", "取得竹筹")
    obtain["前态"] = "新制"
    changes = [event, obtain]
    text = actual + made
    if mode == "offered":
        refusal = "沈禾把竹筹递向杜棠，她摆摆手，他又收了回来。"
        changes.append(action(refusal, "沈禾", "竹筹", "出示", "仍持有", "收回竹筹"))
        text += refusal
    if mode in ("passed", "sent"):
        accepted = mode == "passed"
        handoff = (
            "沈禾把竹筹交给杜棠，等她接稳才松手。"
            if accepted
            else "沈禾将竹筹封好，托驿站寄给杜棠。"
        )
        changes.append(
            dict(
                item(
                    handoff, name="竹筹", recipient="杜棠", after="已接收" if accepted else "已交出"
                ),
                前态="沈禾持有",
            )
        )
        text += handoff
    _replace(script, 6, text, "查清1号船")
    _replace(script, 7, flow.pickup.answer(*changes), made)
    _replace(script, 8, "new-asset", made)
    locked = run.run(through=2)
    assert locked.snapshot.last_chapter == 2
    assert all(
        "竹筹" not in body for (role, _), body, _ in script.calls if role not in ("V01", "V02")
    )
    current = run.replay.resume()
    chain = run.service.db.read(
        lambda c: continuity.read(
            c, run.store, current.snapshot, receipt=current.receipt.receipt_id
        )
    )
    asset = chain.entity("拟议物件:竹筹")
    assert asset
    key = f"实体{asset}"
    assert chain.view.amount(key, "所有", "实体1") == 0
    if mode in ("kept", "offered"):
        assert chain.holding(asset, 1).row.source.quote == made
    else:
        with pytest.raises(ValueError, match="unconfirmed_holding"):
            chain.holding(asset, 1)
    if mode in ("passed", "sent"):
        receiver = chain.entity("拟议人物:杜棠")
        assert receiver
        if mode == "passed":
            assert not chain.view.in_transit
            assert chain.view.amount(key, "持有", "实体1") == 0
            assert chain.holding(asset, receiver).row.source.quote == handoff
        else:
            assert (key, "持有", "实体1", f"实体{receiver}", 1) in chain.view.in_transit
            with pytest.raises(ValueError, match="unconfirmed_holding"):
                chain.holding(asset, receiver)
    if mode == "namesake":
        assert not next(p for p in chain.projection.events[-1].parties if p.role == "主体").entity
