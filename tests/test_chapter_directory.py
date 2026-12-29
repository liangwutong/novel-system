"""D12. Distinguish per-chapter aliases from the original requirements and scene ordinals."""

from copy import deepcopy

import pytest

from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.gateway.dispatch import DispatchError
from novel.memory import opening
from novel.planning import chapter
from novel.prompts.compile.model import canonical
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from novel.writing.release.projection import project
from tests import test_story_intake as script
from tests.test_active_intake import commission as commission
from tests.test_active_story_planning import _two_volumes
from tests.test_active_story_planning import staged as staged

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
@pytest.mark.parametrize("case", ["delivery", "preparation", "wrong_number", "legacy"])
def test_case_D12_active_chapter_directory(staged, monkeypatch, case):
    _run_directory(staged, monkeypatch, case)


@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
def test_case_D12_risk_requires_result_before_adoption(staged, monkeypatch):
    _run_directory(staged, monkeypatch, "risk")


def _run_directory(staged, monkeypatch, case):
    cfg, book, rt, tape, calls, queued, run = staged
    prep = case == "preparation"
    plan = _two_volumes()
    first, second = plan["分卷草案"]
    if prep:
        plan["要求落实表"][0]["准备章位"] = [1]
    else:
        first["关键行动"], second["关键行动"] = second["关键行动"], []
        first["关键行动"][0]["最迟核对处"] = "第1章"
        plan["要求落实表"][0].update(起章=1, 止章=1, 准备章位=[])
    rt.clock.seconds += 65
    tape.expect("P01", "main", plan)
    tape.expect("P02", "book", script.book.review())
    assert run("D09")["stage"] == "D09"
    with book_database(cfg, book) as db:
        opening = (None, (cfg, LeaseService(db, rt), None, None), None, tape.opened)
        volume = script.volume.draft((None, opening, None, None), 3, prep=prep)
    if prep:
        one, two, _ = volume["近期行动"]
        one["承接"] = [dict(责任号=1, 行动="查验1")]
        two["承接"] = []
    rt.clock.seconds += 65
    tape.expect("P03", "main", volume)
    tape.expect("P02", "volume", script.volume.review(volume))
    assert run("D10")["stage"] == "D10"

    draft = deepcopy(script.one.proposal((volume,)))
    action = draft["必要结果及依据"][0]["行动"]
    action["描述"] = "沈禾逐栏查验渡船名册" if prep else "沈禾当着船夫的面亲手将原账册交给许川。"
    scene = draft["场次与候选材料编号"][0]
    question = dict(script.one.question("沈禾手里还有什么？"), 类别="前情疑点", 关联号="M1")
    scene["执笔待决项"] = [question]
    audit = script.one.report(draft, ["已解决"])
    if prep:
        requirement = dict(script.book.review()["核对项"][0], 计划落点="查验1")
        audit["核对项"].insert(0, requirement)
    # An opening conversation can have a visible stop without spending an A number.
    opening_scene = dict(scene, 候选材料号=["M1"], 停点="船夫伸手催钱", 执笔待决项=[])
    draft["场次与候选材料编号"].insert(0, opening_scene)
    audit["核对项"][-1]["计划落点"] = "第2场"
    if case == "risk":
        draft["后续保留事项"] = [
            dict(待写项="核对许川手中旧账", 影响="凭原件追索运费", 失效前提="许川后来烧掉旧账。")
        ]
        audit["核对项"].append(
            dict(
                audit["核对项"][-1],
                编号=2,
                原句="许川后来烧掉旧账。",
                计划落点="后续保留事项1",
                依据或待写位置="A1",
                理由="将来才有可能，尚未失效。",
            )
        )
    directory = [
        {k: row[k] for k in ("类别", "编号", "原句", "计划落点")} for row in audit["核对项"]
    ]
    assert [row["编号"] for row in directory] == ([3, 1, 1, 2] if case == "risk" else [3, 1, 1])
    rt.clock.seconds += 65
    if case == "wrong_number":
        wrong = deepcopy(draft)
        wrong["场次与候选材料编号"][0]["候选材料号"].append("A1")
        tape.expect("P07", "main", wrong)
        with pytest.raises(DispatchError) as error:
            run("D12")
        assert error.value.diagnostic == "duplicate_execution"
        assert run("D12", send=False)["stage"] == "D10"
    if case == "legacy":
        enqueue = chapter.ChapterPlan._enqueue

        def interrupt(self, inputs, turns, scope):
            scope.pop("chapter_index", None)
            enqueue(self, inputs, turns, scope)
            raise InterruptedError("frozen")

        with monkeypatch.context() as patch:
            patch.setattr(chapter.ChapterPlan, "_enqueue", interrupt)
            with pytest.raises(InterruptedError, match="frozen"):
                run("D12")
        tape.expect("P07", "main", draft)
    else:
        tape.expect(
            "P07",
            "main",
            draft,
            canonical(draft["起点原句"]),
            '"A1":["A1"]' if prep else '"A1":["A1","R1"]',
            '"实体1":["沈禾"]',
            "不必另造必要行动",
            *(("本章重新核对", "每个A号仅出现于一个场次") if case == "wrong_number" else ()),
        )
    if case == "wrong_number":
        audit["核对项"][0]["编号"] = 1
    if case == "risk":
        tape.expect("P02", "chapter", audit, "失效前提逐项核实", canonical(directory))
        with pytest.raises(DispatchError) as error:
            run("D12")
        assert error.value.diagnostic == "unproved_reservation"
        assert run("D12", send=False)["stage"] == "D10"
        proof = draft["必要结果及依据"][0]["预期结果"][0]["完成标准"]
        audit["核对项"][-1]["理由"] += "本章只写到" + proof + "，当章未毁原件。"
    tape.expect("P02", "chapter", audit, "本章核对清单", canonical(directory))
    if case == "wrong_number":
        with pytest.raises(DispatchError) as error:
            run("D12")
        assert error.value.diagnostic == "incomplete_review"
        assert run("D12", send=False)["stage"] == "D10"
        audit["核对项"][0]["编号"] = 3
        tape.expect("P02", "chapter", audit, "本章重新核对", canonical(directory))
        assert run("D12")["stage"] == "D12"
        count = len(calls)
        assert run("D12")["stage"] == "D12" and len(calls) == count
    else:
        result = run("D12")
        assert result["stage"] == "D12"
        count = len(calls)
        assert run("D12") == result and len(calls) == count
        with book_database(cfg, book) as db:
            approved = db.read(lambda c: chapter.results(c, graph.head(c, book)))
        assert not approved.pending and len(approved.questions) == 1
        assert ("要求3" in approved.graph.actions[1].依据) == (not prep)
        if case == "risk":
            assert approved.proposal.后续保留事项[0].失效前提 == "许川后来烧掉旧账。"
            assert approved.review.核对项[-1].依据或待写位置 == "A1"
    assert not queued


def test_case_D12_later_conflict_checks_all_outcomes():
    from types import SimpleNamespace

    from novel.planning.chapter.protocol import _reservation_evidence

    early = "姜遥已取回两册心法"
    threat = "两册心法已经焚毁。"
    row = SimpleNamespace(
        判定="已解决", 原句=threat, 依据或待写位置="A1", 理由=early + "，此时完好。"
    )
    assert _reservation_evidence(row, {"A1": (early,)})
    assert not _reservation_evidence(row, {"A1": (early,), "A2": ("2册心法已焚毁",)})
    assert not _reservation_evidence(row, {"A1": (early, threat)})
    row.理由 = early
    assert not _reservation_evidence(row, {"A1": (early,)})


def test_case_D12_scoped_entrance_rejects_private_overlap():
    from types import SimpleNamespace

    from novel.core.material.model import MaterialError
    from novel.planning.chapter.entrance import candidates, checks

    record = SimpleNamespace(
        state="已核",
        kind="事实",
        nature="叙述",
        negative="否",
        speaker=None,
        speaker_name="叙述者",
        subject=2,
        access="规划",
        position="未说明",
        day=None,
        category="设定",
        story="未说明",
        activation="未说明",
        name="阿容",
        disclosure="未说明",
    )
    quote = SimpleNamespace(
        source=SimpleNamespace(local_id=2),
        spans=[SimpleNamespace(paragraph=8, start=0, end=13)],
        quote="阿容在药铺做伙计，认得百草。",
    )
    archive = SimpleNamespace(
        proof={1: [quote], 2: [quote]},
        records={1: record, 2: deepcopy(record)},
        plan=SimpleNamespace(
            mentions=[
                SimpleNamespace(record_id=n, listener="未说明", term="未说明") for n in (1, 2)
            ]
        ),
    )
    slot = SimpleNamespace(依据记录=[1, 2])
    position = SimpleNamespace(
        volume=SimpleNamespace(proposal=SimpleNamespace(真实起点=slot)), actions=[]
    )
    shared = candidates(archive, position)
    assert shared == {1: {2}, 2: {1}}
    inputs = SimpleNamespace(records={"M1": 1, "M2": 2}, entrance=shared, start=[])
    first = SimpleNamespace(候选材料号=["A1"])
    second = SimpleNamespace(候选材料号=["A2", "M1", "M2"])
    proposal = SimpleNamespace(
        场次与候选材料编号=[first, second],
        questions=lambda: (),
        actions=lambda: (
            SimpleNamespace(前提=[]),
            SimpleNamespace(前提=[[SimpleNamespace(引用="M1")]]),
        ),
    )
    assert [(i, k) for _, i, k, _ in checks(inputs, proposal)] == [(2, "M1"), (2, "M2")]
    first.候选材料号.extend(["M1", "M2"])
    with pytest.raises(MaterialError, match="wrong_scene_proof"):
        tuple(checks(inputs, proposal))
    for invalid in (
        dict(disclosure="第8章"),
        dict(story="第6日", day=6),
        dict(disclosure="材料1第8段"),
        dict(state="待证"),
        dict(speaker_name="邻居"),
        dict(activation="雨停后"),
        dict(nature="人物说法"),
        dict(kind="关系"),
    ):
        archive.records[2] = SimpleNamespace(**(vars(record) | invalid))
        assert not candidates(archive, position)
    slot.依据记录 = [1]
    archive.records[2] = deepcopy(record)
    assert not candidates(archive, position)


@pytest.fixture
def relative_opening(monkeypatch):
    # Change the actual commission before staged freezes its digest and the I01–I03 tape.
    monkeypatch.setattr(script, "SECOND", "原账册当众验明为原件，至开场已半年。")
    item = script.item

    def dated(n, *args, **options):
        if n == 2:
            options.update(kind="开场", day="至开场已半年", public="材料1第1段")
        value = item(n, *args, **options)
        if n == 2:
            value["原称与内容"]["条件"] = "已半年"
        return value

    monkeypatch.setattr(script, "item", dated)


@pytest.mark.usefixtures("relative_opening")
@pytest.mark.parametrize("staged", ["future_review"], indirect=True)
def test_case_D12_relative_premise_case_D13_local_disclosure(staged):
    cfg, book, rt, tape, calls, queued, run = staged
    store = book_store(cfg, book)
    rt.clock.seconds += 65
    tape.expect("P01", "main", _two_volumes())
    tape.expect("P02", "book", script.book.review())
    assert run("D09")["stage"] == "D09"
    with book_database(cfg, book) as db:
        case = (None, (cfg, LeaseService(db, rt), store, None), None, tape.opened)
        volume = script.volume.draft((None, case, None, None), 3, prep=True)
        record = db.read(lambda c: opening.planning(c, tape.opened).records[1])
    assert record.id == 2 and record.activation == "已半年" and record.access == "规划"
    assert record.story == "至开场已半年" and record.disclosure == "材料1第1段"
    local = volume["近期行动"][0]["有序行动"][0]
    local["前提"] = [[dict(引用="记录2", 条件="无")]]
    rt.clock.seconds += 65
    tape.expect("P03", "main", volume)
    tape.expect("P02", "volume", script.volume.review(volume))
    assert run("D10")["stage"] == "D10"

    draft = script.one.proposal((volume,))
    action = draft["必要结果及依据"][0]
    action["前提"] = [[dict(引用="M2", 条件="无")]]
    action["依据"] = ["A1", "M1", "M2"]
    scene = draft["场次与候选材料编号"][0]
    scene["候选材料号"] = list(action["依据"])
    scene["执笔待决项"] = [
        dict(script.one.question("沈禾手里有什么？"), 类别="前情疑点", 关联号="M1")
    ]
    audit = script.one.report(draft, ["已解决"])
    check = "M2的原句是否在本场已成立且可随本场叙述？"
    rt.clock.seconds += 65
    bad = deepcopy(draft)
    bad["场次与候选材料编号"][0]["新消息"] = [
        dict(来源="实体1", 听者=["读者"], 可说范围=script.SECOND)
    ]
    tape.expect("P07", "main", bad)
    with pytest.raises(DispatchError) as error:
        run("D12")
    assert error.value.diagnostic == "message_scope"
    tape.expect("P07", "main", draft, script.SECOND, '"引用":"M2"', "核对消息的来源和听者")
    tape.expect("P02", "chapter", audit, check, script.SECOND)
    with pytest.raises(DispatchError) as error:
        run("D12")
    assert error.value.diagnostic == "incomplete_review"
    assert run("D12", send=False)["stage"] == "D10" and not queued
    audit["核对项"].append(
        dict(
            audit["核对项"][-1],
            编号=2,
            原句=check,
            依据或待写位置="M2",
            理由=script.SECOND + "验明发生在开场前，半年指经过的时长，公示内容可在场内叙述。",
        )
    )
    tape.expect("P02", "chapter", audit, check, script.SECOND)
    assert run("D12")["stage"] == "D12" and not queued
    count = len(calls)
    with book_database(cfg, book) as db:
        head = db.read(lambda c: graph.head(c, book))
        approved = db.read(lambda c: chapter.results(c, head))
        assert len(approved.questions) == 1 and not approved.pending
        view = db.read(lambda c: project(c, store, head, approved))
        (block,) = [b for b in view.writer_blocks if b.text == script.SECOND]
        assert block.slot == "本书原段"
        assert (block.source,) == db.read(lambda c: opening.evidence(c, store, head, 2))
        assert db.read(lambda c: opening.planning(c, head).records[1]) == record
        assert record not in db.read(lambda c: opening.disclosable(c, head))
    assert run("D12")["stage"] == "D12" and len(calls) == count
