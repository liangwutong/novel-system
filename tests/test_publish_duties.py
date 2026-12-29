"""E09. A fulfilled obligation must lead back to finalized, in-chapter evidence."""

import pytest

from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case

pytestmark = pytest.mark.offline


def test_case_E09_received_item_leads_to_an_actual_final_event(terminal_case):
    from novel.commit.publish import Publisher

    run, request = terminal_case
    publisher = Publisher(run)
    receipt = publisher.submit(request)
    assert publisher.submit(request) == receipt

    def read(c):
        records = c.execute(
            """SELECT d.requirement,d.status,d.action_id,d.result_no,e.category,s.domain
               FROM chapter_duties d JOIN chapter_duty_events USING(book_id,chapter,requirement)
               JOIN chapter_events e USING(book_id,chapter,event_id)
               JOIN chapter_event_spans s USING(book_id,chapter,event_id)
               WHERE d.book_id=? AND d.chapter=1 AND s.role='quote'""",
            (run.book,),
        )
        assert [tuple(r) for r in records] == [(3, "fulfilled", 1, 1, "change", "final")]
        assert not c.execute("SELECT 1 FROM chapter_review_items").fetchone()

    run.db.read(read)


def test_case_E09_missing_final_event_cancels_lock(terminal_case, monkeypatch):
    from novel.commit.publish import Publisher, duties
    from tests.test_publish import intact

    run, request = terminal_case
    write = duties.write

    def disconnected(c, after, state, rows):
        assert rows and state.evidence == {(1, 1): (1,)}
        write(c, after, state, ())

    monkeypatch.setattr(duties, "write", disconnected)
    with pytest.raises(ValueError, match="missing_duty_event"):
        Publisher(run).submit(request)
    intact(run)


def test_case_E09_review_pointers_preserve_approved_verdict_locations(
    approved, library, monkeypatch
):
    from novel.commit.publish import Publisher
    from tests import test_terminal_flow as terminal
    from tests import test_terminal_protocol as closing_answers
    from tests.test_preflight import gate

    samples = terminal.flow.samples
    compare, final = samples.comparison, closing_answers.answer

    def comparison(*args, **kwargs):
        answer = compare(*args, **kwargs)
        answer["逐项裁定"][0]["阅读疑点"] = "语气"
        return answer

    def with_questions(*args, **kwargs):
        answer = final(*args, **kwargs)
        answer["可留疑问"] = ["船夫为何迟归？"]
        return answer

    monkeypatch.setattr(samples, "comparison", comparison)
    monkeypatch.setattr(closing_answers, "answer", with_questions)
    checks = terminal.ordinary(approved, library)
    terminal.send(approved, checks)
    run = gate(approved, checks)
    request = run.prepare("留疑").request
    Publisher(run).submit(request)

    def read(c):
        rows = c.execute(
            """SELECT source,item_no,receipt_id FROM chapter_review_items
               WHERE book_id=? AND chapter=1 ORDER BY source""",
            (run.book,),
        )
        assert [tuple(r) for r in rows] == [
            ("F04", 1, request.payload["terminal"]["receipt"]),
            ("V02", 1, request.payload["review"][0]),
        ]

    run.db.read(read)


def test_case_E09_repeated_recipient_does_not_identify_receiving_party(approved, library):
    from novel.commit.publish import Publisher
    from tests import test_terminal_flow as terminal
    from tests.test_preflight import gate
    from tests.test_publish import intact

    text = "两个同名的许川站在渡口，许川从沈禾手里接过原账册。"
    checks = terminal.ordinary(approved, library, text)
    terminal.send(approved, checks)
    run = gate(approved, checks)
    request = run.prepare("重名").request
    assert request is not None
    with pytest.raises(ValueError, match="unresolved_delivery"):
        Publisher(run).submit(request)
    intact(run)
    assert not run.db.read(lambda c: c.execute("SELECT 1 FROM chapter_duties").fetchone())
