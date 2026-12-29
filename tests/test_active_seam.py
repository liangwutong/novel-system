"""D13. The witnessed result is a planning anchor, not the whole visible writing seam."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.material import Domain, MaterialError, Source
from novel.memory.continuity import Continuity
from novel.memory.replay.ledger import Frame
from novel.memory.replay.projection import Event, Knowledge, Projection
from novel.memory.search import View, Visible
from tests.test_dispatch_authority import REQUEST
from tests.test_material import extract

pytestmark = pytest.mark.offline
QUESTION = "“船还没走，你等谁？”"
MOTION = "她捏着半张船票，手还没有松开。"


@pytest.fixture
def tail():
    snap = replace(REQUEST.expected, last_chapter=1)
    doc = extract(
        Source(Domain.FINAL, snap.book_id, 1, 1),
        f"私信藏在船底。她把船票递过去。\n{QUESTION}\n\n{MOTION}",
    )
    (pin,) = doc.locate(1, "把船票递过去").candidates
    rows = tuple(
        doc.excerpt(p.number, 0, p.number, p.end - p.start)
        for p in doc.paragraphs
        if p.end > p.start
    )
    frame = Frame(1, 1, 2, doc, (), REQUEST, "锁1", snap, 1, False, 1, "渡口", "雨")
    event = Event(
        1, 1, 1, 2, SimpleNamespace(citations=(rows[0],), item=SimpleNamespace(种类="行动")), ()
    )
    projection = Projection(None, events=[event], reader=rows)
    projection.observations[1].append(Knowledge(1, 2, "感知者", pin.quote, "", ""))
    chain = Continuity(
        (frame,), projection, None, (1, 4, len(MOTION)), rows, (), (), (), frozenset({1, 2})
    )
    cue = SimpleNamespace(pin=pin, viewpoint="实体1")
    scope = View(
        snap,
        12,
        "P08",
        1,
        1,
        3,
        (
            Visible((1, 1), 2, 2, len("私信藏在船底。")),
            Visible((1, 2), 2, 3),
            Visible((1, 4), 2, 3),
        ),
    )
    return chain, cue, scope


def test_case_D13_active_seam_carries_visible_question_and_motion(tail):
    from novel.writing.release.seam import excerpt

    chain, cue, view = tail
    assert excerpt(chain, cue, view.snapshot, 12, 3) == cue.pin
    text = excerpt(chain, cue, view.snapshot, 12, 3, view)
    assert text.quote == f"她把船票递过去。\n{QUESTION}\n\n{MOTION}"
    chain.last.version.verify(text)
    assert cue.pin.quote == "把船票递过去"
    assert "私信" not in text.quote


def test_case_D13_active_seam_cannot_bridge_an_unapproved_gap(tail):
    from novel.writing.release.seam import excerpt

    chain, cue, view = tail
    a, q, end = view.allowed
    for bad in (
        replace(view, viewpoint=2),
        replace(view, role="P07"),
        replace(view, snapshot=replace(view.snapshot, memory=3)),
        replace(view, task=13),
        replace(view, allowed=(a, end)),
        replace(view, allowed=(a, replace(q, learned=4), end)),
        replace(view, allowed=(a, replace(q, day=1), end)),
        replace(view, allowed=(a, replace(q, stop=len(QUESTION) - 1), end)),
        replace(view, allowed=(a, q)),
        replace(view, allowed=(a, q, end, end)),
    ):
        with pytest.raises(MaterialError, match="seam"):
            excerpt(chain, cue, view.snapshot, 12, 3, bad)


def test_case_D13_active_no_scope_only_expands_witnessed_words(tail):
    from novel.writing.release.seam import excerpt

    chain, cue, view = tail
    projection = chain.projection
    words = "她把船票递过去。"
    projection.observations[2].append(Knowledge(1, 2, "感知者", chain.tail[0].quote, "", ""))
    assert excerpt(chain, cue, view.snapshot, 12, 3) == cue.pin
    projection.observations[1].append(Knowledge(1, 2, "感知者", words, "", ""))
    assert excerpt(chain, cue, view.snapshot, 12, 3).quote == words
    with pytest.raises(MaterialError, match="future_seam"):
        excerpt(chain, cue, view.snapshot, 12, 1)
