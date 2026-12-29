"""MI extension. A single gap must not replace the two retained chapters."""

import pytest

from novel.core.runtime import Phase
from novel.planning import volume
from tests.continuation_fixtures import line
from tests.integration.mi.verify import CHAPTER, boundary
from tests.test_volume_boundary import LAST, story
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


def test_case_MI_extended_volume_fill_only_and_recover_after_interruption(
    first_lock, opened, library
):
    run, script = story(opened, first_lock, library)
    db = run.service.db
    prior = db.read(lambda c: volume.results(c, first_lock.actual))
    assert prior.window == (1, 2, 3)
    clock = opened[1][1][-1]

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise RuntimeError("ack_lost")

    clock.pause = interrupt
    with pytest.raises(RuntimeError, match="ack_lost"):
        run.run(boundary=True)
    clock.pause = lambda _: None
    state = run.replay.resume()
    assert state.snapshot.last_chapter == 2 and state.stage == "impact"
    current = db.read(lambda c: volume.results(c, state.snapshot))
    assert current.window == (2, 3, 4)
    assert prior.proposal.近期行动[1:] == current.proposal.近期行动[:2]
    assert current.proposal.近期行动[-1].章号 == 4
    assert [k for (k, _), _, _ in script.calls] == ["P03", "P02", *CHAPTER]
    done = run.run(boundary=True)
    assert not script.queue and done.frames[:2] == state.frames
    assert [k for (k, _), _, _ in script.calls] == ["P03", "P02", *CHAPTER * 3]
    boundary(run, done, (*map(line, (1, 2, 3)), LAST), replacements=0)


@pytest.mark.parametrize(
    ("origin", "rejected", "next_call"),
    [
        ("Z1", ("P07", "main"), ("P02", "chapter")),
        ("A1", ("P02", "chapter"), ("P08", "main")),
    ],
)
def test_case_MI_ordinary_driver_stops_before_optional_choice(
    first_lock, opened, library, monkeypatch, origin, rejected, next_call
):
    from novel.gateway.dispatch import DispatchError
    from novel.workflow import graph
    from tests import test_planning_chapter as drafting

    plan = drafting.proposal
    # The seam cannot be used as the basis of a choice. A valid single-scene
    # choice can reach chapter review, but this replay omits its required verdict.
    choice = dict(drafting.question("怎样描写查验名册时的动作？"), 关联号=origin)

    def question(prepared):
        data = plan(prepared)
        data["场次与候选材料编号"][0]["执笔待决项"] = [choice]
        return data

    with monkeypatch.context() as samples:
        samples.setattr(drafting, "proposal", question)
        run, script = story(opened, first_lock, library)
    with pytest.raises(DispatchError, match="schema_error"):
        run.run(boundary=True)
    expected = [("P03", "rolling"), ("P02", "volume"), ("P07", "main")]
    if origin == "A1":
        expected.append(("P02", "chapter"))
    assert [key for key, _, _ in script.calls] == expected
    assert script.queue[0][0] == next_call

    def parked(c):
        head = graph.head(c, run.service.book)
        assert head.last_chapter == 1
        assert c.execute("SELECT count(*) FROM chapters").fetchone()[0] == 1
        assert (
            c.execute(
                """SELECT count(*) FROM dispatch_replies
            WHERE status='schema_error' AND json_extract(metadata,'$.key.card')=?
            AND json_extract(metadata,'$.key.mode')=?""",
                rejected,
            ).fetchone()[0]
            == 1
        )
        assert not c.execute("""SELECT 1 FROM tasks WHERE acceptance='F02' OR chapter>2
            OR (chapter=2 AND acceptance IN ('W04','P08'))""").fetchone()

    run.service.db.read(parked)
