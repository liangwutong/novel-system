"""N12/H16. Two approved beats in a continuing chapter survive a lost scene receipt."""

import pytest

from novel.core.runtime import Phase
from novel.workflow.continue_book.run import Continuation
from tests import test_continue_runner as runner
from tests.continuation_fixtures import line
from tests.test_volume_boundary import approved as approved
from tests.test_volume_boundary import assigned as assigned
from tests.test_volume_boundary import base as base
from tests.test_volume_boundary import comparison_for as comparison_for
from tests.test_volume_boundary import first_lock as first_lock
from tests.test_volume_boundary import fixture as fixture
from tests.test_volume_boundary import library as library
from tests.test_volume_boundary import opened as opened
from tests.test_volume_boundary import ordinary_first as ordinary_first
from tests.test_volume_boundary import planned as planned
from tests.test_volume_boundary import ready as ready
from tests.test_volume_boundary import released as released
from tests.test_volume_boundary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def _two_beats(script):
    # The same viewpoint and record set share one unit. Only the first beat
    # receives the previous chapter's Z1 and executes the assigned result.
    assert script.queue[2][0] == ("P07", "main")
    beats = script.queue[2][1]["场次与候选材料编号"]
    beats.append(dict(beats[0], 候选材料号=["M1"]))
    beats[0]["停点"] = "查清2号船"
    assert script.queue[7][0] == ("V01", "main")
    _, response, snippets = script.queue[7]
    script.queue[7] = ("V01", "scene"), response, snippets
    return beats


def test_case_N12_assembled_revision_cannot_reuse_single_scene_approval(
    first_lock, opened, library
):
    run, script, _ = multiscene(first_lock, opened, library, True, repair=True)
    # The verdict spans two independently approved viewpoints. A single
    # replacement must not take the union of their disclosures.
    for _ in range(2):
        with pytest.raises(ValueError, match="revision_requires_scene_rebuild"):
            run.run(through=3, boundary=True)
        state = run.replay.resume()
        assert (
            state.snapshot.last_chapter == 1 and state.receipt.receipt_id == first_lock.receipt_id
        )
        assert [key[0] for key, _, _ in script.calls] == [
            "P03",
            "P02",
            "P07",
            "P02",
            "P08",
            "W01",
            "W04",
            "V01",
            "P08",
            "W01",
            "W04",
            "V01",
            "V02",
        ]
        assert script.queue[0][0] == ("W01", "main")
        assert not run.service.db.read(
            lambda c: c.execute("SELECT 1 FROM candidate_repairs WHERE chapter=2").fetchone()
        )


def multiscene(first_lock, opened, library, split, *, repair=False):
    after = None
    run, script = runner.story(opened, first_lock, library, repair=repair)
    beats = _two_beats(script)
    if split:
        beats[1]["视角"] = "旁观"
        script.queue[4][1]["给主笔的任务"] = (
            "从查清1号船接上，让沈禾拿原账册当着许川查验名册，写到查清2号船。"
        )
        after = "码头的人探着身子，目送渡船拐进了一片芦苇。"
        remaining = tuple(script.queue)[8:]
        while len(script.queue) > 8:
            script.queue.pop()
        script.expect(
            "P08",
            "main",
            dict(给主笔的任务="从旁观此刻可见的现场接起。用旁观视角写码头的人目送渡船。"),
        )
        script.expect("W01", "main", runner.public.PASS)
        script.expect("W04", "main", after, "目送渡船")
        script.expect("V01", "scene", runner.flow.pickup.answer(), after)
        script.queue.extend(remaining)
    return run, script, after


def test_case_N12_assembled_repair_rechecks_and_resumes_once(first_lock, opened, library):
    run, script, _ = multiscene(first_lock, opened, library, False, repair=True)
    assert script.queue[11][0] == ("V01", "main")
    _, response, snippets = script.queue[11]
    script.queue[11] = ("V01", "merge"), response, snippets

    def interrupt(event):
        if (
            event.phase == Phase.AFTER_COMMIT
            and event.key.operation == "candidate_handoff"
            and sum(key[0] == "V04" for key, *_ in script.calls)
        ):
            raise RuntimeError("lost_patch_ack")

    clock = opened[1][1][3]
    clock.pause = interrupt
    with pytest.raises(RuntimeError, match="lost_patch_ack"):
        run.run(through=2, boundary=True)
    clock.pause = lambda _: None
    assert run.replay.resume().snapshot.last_chapter == 1
    assert script.queue[0][0] == ("V01", "merge")
    end = run.run(through=3, boundary=True)
    assert end.frames[0].receipt == first_lock.receipt_id
    assert end.frames[1].version.locate(1, line(2)).unique().quote == line(2)
    assert len(end.frames) == 3 and not script.queue
    assert [key[0] for key, *_ in script.calls[4:13]] == [
        "P08",
        "W01",
        "W04",
        "V01",
        "V02",
        "W01",
        "V04",
        "V01",
        "V02",
    ]
    assert len([key for key, *_ in script.calls if key[0] == "V04"]) == 1


@pytest.mark.parametrize("split", [False, True], ids=["merged", "switch"])
def test_case_N12_multiscene_continuation_survives_writer_ack_loss(
    first_lock, opened, library, split
):
    run, script, after = multiscene(first_lock, opened, library, split)

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "scene_handoff":
            raise RuntimeError("lost_scene_ack")

    clock = opened[1][1][3]
    clock.pause = interrupt
    with pytest.raises(RuntimeError, match="lost_scene_ack"):
        run.run(through=2, boundary=True)
    clock.pause = lambda _: None
    assert run.replay.resume().snapshot.last_chapter == 1
    assert script.queue[0][0] == ("V01", "scene")
    resumed = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    end = resumed.run(through=2, boundary=True)
    assert end.stage == "impact" and len(end.frames) == 2
    assert end.frames[0].receipt == first_lock.receipt_id
    assert end.frames[-1].version.locate(1, line(2)).unique().quote == line(2)
    unit = [("P08", "main"), ("W01", "main"), ("W04", "main"), ("V01", "scene")]
    assert [key for key, _, _ in script.calls] == [
        ("P03", "rolling"),
        ("P02", "volume"),
        ("P07", "main"),
        ("P02", "chapter"),
    ] + unit * (2 if split else 1) + [("V02", "compare")]
    if split:
        assert end.frames[-1].version.locate(2, after).unique().quote == after
        for (card, _), text, _ in script.calls[8:12]:
            # W01 alone must see prior disclosures to check the outgoing packet.
            if card == "W01":
                assert "查清1号船" in text and "查清2号船" in text
            else:
                assert "查清1号船" not in text and "查清2号船" not in text, card
    assert resumed.run(through=2, boundary=True).receipt == end.receipt
    assert script.queue[0][0] == ("P07", "main")
    assert run.service.db.read(
        lambda c: [
            tuple(r)
            for r in c.execute(
                "SELECT first_scene,last_scene FROM scene_units WHERE active AND writer IS NOT NULL ORDER BY first_scene"
            )
        ]
    ) == ([(1, 1), (2, 2)] if split else [(1, 2)])


def test_case_N12_drafting_split_keeps_seam_on_first_unit_and_rechecks_at_lock(
    first_lock, opened, library
):
    from novel.memory.search import View, Visible
    from novel.workflow.continue_book.run import DraftContext

    run, script, _ = multiscene(first_lock, opened, library, True)
    units = []
    offset = line(1).index("查清1号船")
    tail = line(1)[offset:]

    def context(snapshot, plan):
        def visible(c, root):
            assert root["parent"] == plan.task
            return View(snapshot, root["task_id"], "P08", 1, 1, 2, (Visible((1, 1), 2, 2, offset),))

        def choose(unit):
            units.append(unit.first)
            return None

        return DraftContext(
            moments=(2, 3),
            contexts={1: {"speaker": "沈禾"}, 2: {"listener": "旁观"}},
            examples=choose,
            seam_authority=visible,
        )

    run.drafting = context
    result = run.run(through=2, boundary=True)
    assert units == [1, 2] and result.frames[0].receipt == first_lock.receipt_id
    assert tuple(map(tuple, result.frames[1].request.payload["scene_days"])) == ((1, 2), (2, 3))
    first, second = (text for (card, _), text, _ in script.calls if card == "W04")
    assert first.endswith(tail) and tail not in second


@pytest.mark.parametrize("dependent", [False, True], ids=["independent", "ownership"])
def test_case_N12_split_repair_binds_first_authority_and_rechecks_next(
    first_lock, opened, library, monkeypatch, dependent
):
    from tests.test_transfer import item as transfer

    run, script, after = multiscene(first_lock, opened, library, True, repair=True)
    submit = runner.Script.__call__
    stale = "许川腋下夹着那本原账册，目送渡船。"

    def narrow(tape, raw, **kwargs):
        key, answer, _ = tape.queue[0]
        if key[0] == "V02" and len(tape.calls) == 12:
            item = next(i for i in answer["逐项裁定"] if i["判定"] == "返修正文")
            item["最小范围"] = [1]
            item["原句"] = [q for q in item["原句"] if q["段号"] == 1]
        if dependent and key[0] == "V02" and len(tape.calls) == 17:
            # Independent rereading found no remaining receipt for the book.
            item = next(i for i in answer["逐项裁定"] if i["判定"] == "通过" and 3 in i["范围"])
            item.pop("阅读疑点")
            item.update(
                判定="返修正文",
                原句=[runner.flow.pickup.quote(stale, 3)],
                已查范围=item["范围"],
                最小范围=[3],
                欠缺条件="合章后未见许川接到账册。",
                通过条件="旁观者不能凭空看到许川持有原账册。",
            )
        return submit(tape, raw, **kwargs)

    monkeypatch.setattr(runner.Script, "__call__", narrow)
    key, reply, expected = script.queue[15]
    assert key == ("V01", "main")
    script.queue[15] = ("V01", "merge"), reply, expected
    followup = (("V01", "merge"), runner.flow.pickup.answer(coverage=(2,)), (after,))
    if dependent:
        given = "沈禾把原账册交给许川，许川接过原账册。"
        script.queue[6] = ("W04", "main"), given, ()
        script.queue[7] = ("V01", "scene"), runner.flow.pickup.answer(transfer(given)), (given,)
        script.queue[10] = ("W04", "main"), stale, ()
        script.queue[11] = ("V01", "scene"), runner.flow.pickup.answer(), (stale,)
        script.queue[14] = ("V04", "main"), line(2) + "\n沈禾随手将原账册掖回怀里。", (given,)
        reply["覆盖范围"] = [1, 2]
        followup = (("V01", "merge"), runner.flow.pickup.answer(coverage=(3,)), (stale,))
        for k, value in enumerate(
            (
                (("W01", "main"), runner.public.PASS, ()),
                (("V04", "main"), after, (stale,)),
                script.queue[15],
                (("V01", "merge"), runner.flow.pickup.answer(coverage=(3,)), (after,)),
                (("V02", "compare"), None, ()),
            ),
            17,
        ):
            script.queue.insert(k, value)
    script.queue.insert(16, followup)
    end = run.run(through=2, boundary=True)
    assert end.frames[-1].version.locate(1, line(2)).unique().quote == line(2)
    assert end.frames[-1].version.locate(3 if dependent else 2, after).unique().quote == after
    if dependent:
        assert "第2场" in script.calls[19][1] and "查清2号船" not in script.calls[19][1]
        assert [key[0] for key, *_ in script.calls[18:]] == ["W01", "V04", "V01", "V01", "V02"]
        assert tuple(map(tuple, end.frames[-1].request.payload["scene_days"])) == ((2, 0), (3, 0))
    assert "目送渡船" in script.calls[13][1]
    assert after not in script.calls[14][1] and "第1场" in script.calls[14][1]
    assert [key for key, *_ in script.calls[12:18]] == [
        ("V02", "compare"),
        ("W01", "main"),
        ("V04", "main"),
        ("V01", "merge"),
        ("V01", "merge"),
        ("V02", "compare"),
    ]


@pytest.mark.parametrize("preferred", ["original", "adopted"])
def test_case_N12_split_blind_reading_and_continuation(
    first_lock, opened, library, monkeypatch, preferred
):
    run, script, after = multiscene(first_lock, opened, library, True)
    submit = runner.Script.__call__
    original = "码头的人探着身子"
    variant = "岸边有人踮起脚尖"
    adopt = preferred == "adopted"
    if adopt:
        after = after.replace(original, variant)

    def reading(tape, raw, **kwargs):
        key, answer, _ = tape.queue[0]
        if key[0] == "V02" and len(tape.calls) == 12:
            item = next(i for i in answer["逐项裁定"] if i["判定"] == "通过" and 2 in i["范围"])
            item.update(
                阅读疑点="指代",
                理由="看船的人是否就是上一场的人。",
                原句=[runner.flow.pickup.quote(original, 2)],
            )
        if key[0] == "W05":
            swap = run.service.db.read(
                lambda c: c.execute("SELECT swap FROM reading_checks WHERE chapter=2").fetchone()[0]
            )
            a, b = (variant, original) if swap else (original, variant)
            effect = dict(原误读="已排除", 损失或变化=[])
            answer.update(
                决定=("甲" if swap else "乙") if adopt else "均可",
                甲引句=a,
                乙引句=b,
                甲阅读=dict(effect, 原误读="存在") if adopt and not swap else effect,
                乙阅读=dict(effect, 原误读="存在") if adopt and swap else effect,
                决定性差别="改为有人后不再特指先前人物。"
                if adopt
                else "两者都能看清是在码头旁观，原句更贴近整体语气。",
            )
        return submit(tape, raw, **kwargs)

    monkeypatch.setattr(runner.Script, "__call__", reading)
    # P07 follows the locked bystander's ending. W04 returns to Shen's visible present.
    script.queue[13][1]["起点原句"][0]["原句"] = after
    for n in (13, 14):
        key, data, _ = script.queue[n]
        script.queue[n] = key, data, (after,)
    start = "从沈禾此刻可见的现场接起。"
    task = start + "沈禾用原账册当着许川的面查验名册，查清3号船，写到目送渡船。"
    script.queue[15] = ("P08", "main"), dict(给主笔的任务=task), (start,)
    script.queue[17] = ("W04", "main"), line(3), (start,)
    rest = tuple(script.queue)[13:]
    while len(script.queue) > 13:
        script.queue.pop()
    ref = dict(段号=2, 引句=original)
    script.expect("W01", "main", runner.public.PASS)
    script.expect(
        "W06",
        "main",
        dict(
            决定="试改",
            原句=ref,
            最小范围=ref,
            前后依据=[dict(段号=2, 引句="目送渡船")],
            可能误读="误以为特指上一场人物",
            应保留的意思和语气="保持旁观距离",
            通过条件="能看清岸上还有其他人",
        ),
        original,
    )
    script.expect("W01", "main", runner.public.PASS)
    script.expect("V04", "main", variant, original)
    script.expect("W01", "main", runner.public.PASS)
    script.expect("W05", "revision", {}, original, variant)
    if adopt:
        script.expect("V01", "merge", script.queue[7][1], line(2))
        script.expect("V01", "merge", runner.flow.pickup.answer(coverage=(2,)), after)
        script.expect("V02", "compare", None)
    script.queue.extend(rest)
    end = run.run(through=3, boundary=True)
    assert end.frames[1].version.locate(2, after).unique().quote == after
    assert not script.queue and len(end.frames) == 3
    assert (
        run.service.db.read(
            lambda c: c.execute("SELECT status FROM reading_checks WHERE chapter=2").fetchone()[0]
        )
        == preferred
    )
    for (key, _), text, _ in script.calls[13:19]:
        if key != "W01":
            assert "查清2号船" not in text


@pytest.mark.parametrize(
    "origins", [(1, 1), (1,), (1, 2)], ids=["same-person", "first-scene-only", "namesakes"]
)
def test_case_N12_witness_identity_is_bound_per_scene(
    first_lock, opened, library, monkeypatch, origins
):
    run, script, _ = multiscene(first_lock, opened, library, split=True)
    seen = ("杜棠亲眼看见那枚红戳", "杜棠目送渡船拐进芦苇荡")
    left = f"沈禾在渡口展开原账册，指着红戳查清2号船。{seen[0]}，提笔记在袖口。"
    detail = "同名的船娘" if origins == (1, 2) else ""
    right = f"船夫摇着橹，把渡船撑离渡口。{detail}{seen[1]}，才放下袖子。"
    first = runner.action(left, "沈禾", "原账册", "查验", "查验完毕", "查清2号船")
    first["感知者"].append(dict(原称="沈禾", 所见所闻="查清2号船"))
    second = runner.action(right, "船夫", "渡船", "开船", "已离岸", "撑离渡口")
    for i, (text, event) in enumerate(((left, first), (right, second))):
        event["感知者"].append(dict(原称="杜棠", 所见所闻=seen[i]))
        runner._replace(script, 6 + i * 4, text, "目送渡船" if i else "查清1号船")
        runner._replace(script, 7 + i * 4, runner.flow.pickup.answer(event), text)
    runner._replace(script, 12, "point", left, right)
    comparison = runner.flow.samples.comparison

    def identify(packet):
        result = comparison(packet)
        for n, first_no in enumerate(origins, 1):
            issue = next(i for i in packet.issues if i.kind == "变化" and i.changes == (n,))
            row = result["逐项裁定"][issue.id - 1]
            assert row["判定"] == "通过"
            row["依据"].append(
                dict(
                    类型="登场",
                    编号=n,
                    首次变化号=first_no,
                    原称="杜棠",
                    类别="人物",
                    角色="感知者",
                )
            )
        return result

    monkeypatch.setattr(runner.flow.samples, "comparison", identify)
    done = run.run(through=2, boundary=True)
    assert done.snapshot.last_chapter == 2
    assert [k for k, *_ in script.calls].count(("V01", "scene")) == 2
    state = run.replay.project(run.replay.resume().snapshot)
    events = [e for e in state.events if e.chapter == 2]
    assert [e.row.source.quote for e in events] == [left, right]
    issued = run.service.db.read(
        lambda c: [
            r[0]
            for r in c.execute(
                "SELECT entity_id FROM chapter_entities WHERE chapter=2 AND proposal='拟议人物:杜棠'"
            )
        ]
    )
    viewers = [p for e in events for p in e.parties if p.role == "感知者" and p.name == "杜棠"]
    if origins == (1, 2):
        assert not issued and [v.entity for v in viewers] == [None, None]
        return
    (person,) = issued
    assert [v.entity for v in viewers] == [person, person if len(origins) == 2 else None]
    assert [k.text for k in state.known(person)] == list(seen[: len(origins)])
