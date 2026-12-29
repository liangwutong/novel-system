"""D13. Only generated scale guidance can use a book-wide preference token."""

from dataclasses import replace

import pytest

from novel.writing.release import projection
from tests.test_release_projection import PUBLIC, approved
from tests.test_release_projection import comparison_for as comparison_for
from tests.test_release_projection import end as end
from tests.test_release_projection import fixture as fixture
from tests.test_release_projection import opened as opened
from tests.test_release_projection import planned as planned
from tests.test_release_projection import ready as ready
from tests.test_release_projection import released as released
from tests.test_release_projection import source as source

pytestmark = pytest.mark.offline


def test_case_D13_scale_vocabulary_is_not_a_disclosure_permit(released, planned, monkeypatch):
    db, store, snapshot, plan = approved(planned)
    graph = plan.position.volume.book.graph
    memory = graph.memory
    pref = replace(
        memory.records[1],
        id=4,
        candidate=4,
        kind="偏好",
        state="参考",
        name="全书",
        action="预期篇幅",
        content="20000字",
        nature="要求",
        subject=None,
    )

    def render(*extra):
        # Vary only the private memory records beyond the adopted scene's allowed scope.
        current = replace(memory, records=(*memory.records, *extra))
        with monkeypatch.context() as patch:
            patch.setattr(graph, "memory", current)
            patch.setattr(projection.opening, "planning", lambda c, s: current)
            return db.read(lambda c: projection.project(c, store, snapshot, plan))

    for label in ("20000字", "短篇", "8000至12000字"):
        item = replace(pref, content=label)
        view = render(item)
        width = next(b.text for b in view.blocks if b.slot == "篇幅")
        narration = next(b.text for b in view.writer_blocks if b.slot == "叙述")
        assert label in width and narration.endswith(width)
        assert view.accept(projection.Assignment(给主笔的任务=PUBLIC))
        assert not view.accept(projection.Assignment(给主笔的任务=PUBLIC + label))
        secret = replace(memory.records[1], id=5, candidate=5, content=label)
        with pytest.raises(ValueError, match="unsafe_projection"):
            render(item, secret)
    with pytest.raises(ValueError, match="unsafe_projection"):
        render(
            replace(pref, content="8000至12000字"), replace(memory.records[1], id=5, name="全书")
        )
    with pytest.raises(ValueError, match="unsafe_projection"):
        render(replace(pref, content="短篇"), replace(pref, id=5, nature="例子", content="短篇"))
    with pytest.raises(ValueError, match="unsafe_projection"):
        render(replace(pref, content="短篇", speaker_name="短篇"))
