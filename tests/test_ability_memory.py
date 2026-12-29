"""N04. Use the same locked evidence for planning and the narrower viewpoint window."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.memory.search.model import View, Visible
from novel.planning.parties import Matter, Question, assess
from tests import test_terminal_flow as t
from tests.test_candidate_extract import quote
from tests.test_preflight import gate
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_transfer import action, item

pytestmark = pytest.mark.offline
BASE = "许川从沈禾手里接过原账册。"
RULE = "验印须有铜镜。"
TERMS = "铜镜", "渡口", "一钱", "一刻", "仅验朱印"
NEED = Matter("能力", "实体1", "实体2", "验印", TERMS)
TASK = Question("S03", 4, "渡口", (NEED,))


def skill(line, phase, result, *, day=2, tool="铜镜", cost="一钱", name="验印"):
    return dict(
        action(line, "沈禾", "原账册", "验印", result),
        种类="能力",
        时点=f"第{day}日",
        附项=dict(
            能力原称=name,
            阶段=phase,
            器具=tool,
            环境="渡口",
            成本=cost,
            持续="一刻",
            限制="仅验朱印",
            结果=result,
            必要条件依据=[quote(RULE)] if RULE in line else [],
        ),
    )


def locked(approved, library, line, *events):
    checks = t.ordinary(approved, library, line, [item(BASE), *events])
    t.send(approved, checks)
    run = gate(approved, checks)
    s = Publisher(run).submit(run.prepare("验印").request).actual
    from novel.memory import ability

    return s, run.db.read(lambda c: ability.read(c, run.store, s))


@pytest.mark.parametrize(
    "phase,result,tool,expected",
    [
        ("言语", "自称掌握", "铜镜", "待证"),
        ("使用", "成功", "铜镜", "复试"),
        ("使用", "失败", "无镜", "待证"),
        ("掌握", "熟练", "铜镜", "适用"),
    ],
)
def test_case_N04_locked_variants_and_visible_evidence(
    approved, library, phase, result, tool, expected
):
    line = BASE + f"这回在渡口，{tool}，花一钱，用一刻，仅验朱印，验印{result}。"
    if phase == "言语":
        change = dict(
            action(line, "沈禾", "原账册", "说", "自称掌握"),
            种类="言语",
            附项=dict(命题="验印自称掌握", 来源="当面", 听者=["许川"]),
        )
    else:
        if phase == "掌握":
            line += RULE
        change = skill(line, phase, result, tool=tool)

    s, table = locked(approved, library, line, change)
    assert table.p07(TASK).verdicts == (expected,)
    assert not table.p07(replace(TASK, day=1)).ready
    assert not table.p07(replace(TASK, site="江口")).ready
    for need in (replace(NEED, target="实体3"), replace(NEED, terms=(*TERMS[:-1], "不限"))):
        assert not table.p07(replace(TASK, needs=(need,))).ready
    if phase == "言语":
        assert not table.history(actor=1, name="验印")
        return
    (entry,) = table.history(actor=1, target=2, name="验印")
    assert entry.event.row.source.quote == line and entry.phase == phase
    assert entry.support["器具"].quote == line
    assert set(entry.required) == ({"器具"} if phase == "掌握" else set())
    assert table.history(event=entry.event.event) == (entry,)
    assert not table.history(actor=3)
    assert not table.history(actor=1, name="铜镜")
    assert not table.history(actor=1, through=1)
    records = table.p05(TASK, {"M1": entry.event.row.source})
    assert records[0].source == "M1" and assess(TASK, records).verdicts == (expected,)
    with pytest.raises(ValueError, match="missing_ability_source"):
        table.p05(TASK, {})
    if phase == "掌握":
        v = View(s, 1, "P08", 1, 1, 4, (Visible((1, 1), 1, 3),))
        blocks = table.p08(v, (entry.event.event,))
        assert [b.text for b in blocks] == [line]
        assert blocks[0].source == entry.event.row.source and blocks[0].audience == ("P08",)
        assert not table.p08(replace(v, allowed=()), (entry.event.event,))
        assert not table.p08(replace(v, day=2), (entry.event.event,))
        with pytest.raises(ValueError):
            table.p08(replace(v, role="P07"), (entry.event.event,))


def series(tmp_path, *items, unknown=()):
    """Hold the verified event payload fixed while varying E10's story and memory order."""
    from novel.core.material import Versions
    from novel.memory import ability, transfer
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_transfer import page

    book = page(tmp_path, transfer, items, branch=None)
    events = [
        Event(
            i,
            1,
            i,
            1,
            row,
            (Party("主体", "沈禾", None if i in unknown else 1), Party("对象", "原账册", 2)),
        )
        for i, row in enumerate(book.changes, 1)
    ]
    projection = derive(transfer.Basis("舟", {}, (), (), ()), events)
    s = Versions("舟", "S", 1, 1, len(items), 1, 1, 1, 1)
    return ability.Index(s, (book,), projection, {i: (1, 3) for i in unknown})


def test_case_N04_permission_is_not_mastery_and_invalidation_is_scoped(tmp_path):
    def row(day, stage, result):
        line = f"沈禾用铜镜在渡口给原账册验印，仅验朱印，一钱一刻，{result}。"
        return skill(line, stage, result, day=day)

    table = series(
        tmp_path,
        row(1, "获授", "获授"),
        row(2, "学习", "练习"),
        row(3, "许可", "准用"),
        row(4, "掌握", "熟练"),
        row(5, "失效", "许可失效"),
        row(8, "失效", "能力失效"),
        row(6, "使用", "成功"),
        row(10, "掌握", "重新熟练"),
    )
    assert [x.event.event for x in table.history()] == [1, 2, 3, 4, 5, 7, 6, 8]
    assert not table.p07(replace(TASK, day=3)).ready
    assert table.p07(replace(TASK, day=5)).ready
    assert not table.p07(replace(TASK, day=5, needs=(replace(NEED, kind="许可"),))).ready
    assert not table.p07(replace(TASK, day=8)).ready
    assert table.p07(replace(TASK, day=10)).ready
    pending = {n: replace(TASK, day=n) for n in (3, 5, 6, 8, 10)}
    assert table.invalidated(5, pending) == (8,)
    assert table.invalidated(8, pending) == ()
    # Omitting the loss cannot be a way to recover the earlier positive proof.
    inputs = {
        str(i): x.event.row.source for i, x in enumerate(table.history(), 1) if x.event.event != 6
    }
    with pytest.raises(ValueError, match="missing_ability_source"):
        table.p05(replace(TASK, day=8), inputs)


def test_case_N04_unresolved_subject_and_overclaim_request_correction(tmp_path):
    line = "沈禾在渡口一钱一刻用铜镜给原账册验印，仅验朱印，成功。"
    table = series(
        tmp_path,
        skill(line, "掌握", "成功"),
        skill(line.replace("成功", "熟练"), "掌握", "熟练", cost="待证"),
        skill(line.replace("成功", "熟练"), "掌握", "熟练", cost="二钱"),
        skill(line.replace("成功", "熟练"), "掌握", "熟练"),
        skill(line, "使用", "成功", name="待证"),
        unknown=(4,),
    )
    assert not table.p07(TASK).ready
    assert {x.event.event for x in table.history(actor=1, name="验印")} == {1, 2, 3}
    (unresolved,) = table.history(event=4)
    assert unresolved.actor is None and unresolved.candidates == (1, 3)
    assert table.history(event=5)[0].strength == "待证"
    assert "成本" not in table.history(event=3)[0].support
    assert [x.event.event for x in table.corrections()] == [1, 3]
