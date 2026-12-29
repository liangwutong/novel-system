"""E08. Sibling trials remain separate while all unproved sends remain visible."""

import pytest

from tests import test_select_trial as voting
from tests import test_trial_run as dual
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = dual.pytestmark


@pytest.mark.parametrize("label", ["甲", "乙"])
def test_case_E08_only_a_distinct_unselected_trial_is_excluded(opened, label):
    from novel.commit.preflight.writing import _physical
    from novel.writing.select.evidence import chosen

    selector, tape, order, _, answer = voting._pair(opened)
    results = selector.work.run()
    service = selector.work.gateway.service
    book = service.book
    parts = {e.branch: (e.report.draft.job.request.task_id, e.packet) for e in results.eligible}
    chapter = results.eligible[0].report.draft.scene.chapter
    branch = order[0 if label == "甲" else 1]
    writer, packet = parts[branch]
    other = next(w for w, _ in parts.values() if w != writer)

    def sent(c, original):
        return [
            (row["task_id"], row["input_sha256"])
            for row in _physical(c, book, chapter, original)
            if row["kind"] == "trial"
        ]

    assert service.db.read(lambda c: sent(c, writer)) == list(parts.values())
    tape.expect("W01", "main", dual.public.PASS)
    tape.expect("W05", "trial", dict(answer, 决定=label))
    receipt = selector.adopt()
    voting._inspect(selector, receipt, branch)

    def verify(c):
        assert chosen(c, book, writer)["writer"] == writer
        assert sent(c, writer) == [(writer, packet)]
        # An unrelated candidate may never hide a physical call using this selection.
        assert sent(c, other) == list(parts.values())
        assert sent(c, writer + other) == list(parts.values())

    service.db.read(verify)
