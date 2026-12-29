"""H14. A fulfilled independent result keeps its original evidence without reauthorizing it."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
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


def test_case_H14_paid_result_is_not_authority_and_cannot_be_reopened(terminal_case):
    from novel.planning import consequences as api
    from novel.planning.actions import ResultRef
    from tests.test_planning_book import QUOTE
    from tests.test_review_flow import DONE

    gate, req = terminal_case
    snap = Publisher(gate).submit(req).actual
    key = ResultRef(gate.book, 1, 1, 1)

    def read(c):
        report = api.read(c, gate.store, snap)
        assert report.left == 0 and report.words.low == report.words.high == 0
        obligation = report.responsibilities[3]
        assert obligation.record.quote == QUOTE
        assert obligation.status == "已兑现" and obligation.result == key
        (event,) = report.proof(key)
        assert event.row.source.quote == DONE
        assert not report.proof(key._replace(item=2))
        assert not report.proof(key._replace(version=2))
        trace = report.trace(event.event, (1, 3))
        assert trace.beneficiaries == (3,) and not trace.downstream
        assert not trace.people[3].knowledge
        assert not report.projection.qualifications
        assert not report.projection.view.amount("实体2", "所有", "实体3")
        from novel.planning.book.protocol import Note

        optional = Note(适用范围="许川", 内容="日后去了哪里")
        with_note = replace(
            report,
            plan=replace(
                report.plan, proposal=report.plan.proposal.model_copy(update={"未决项": [optional]})
            ),
        )
        material = (obligation.record, event.row.source)
        assert with_note.ending(material) == report.ending(material)
        assert report.ending(material).status == "design"
        assert report.ending((obligation.record,)).status == "read"
        assert report.ending((event.row.source,)).status == "read"
        assert c.execute("SELECT state FROM terminal_permits").fetchone()[0] == "consumed"
        assert c.execute("SELECT status FROM chapter_duties").fetchone()[0] == "fulfilled"
        return report.ending((obligation.record, event.row.source))

    assert gate.db.read(read) == gate.db.read(read)

    def remove(c):
        c.execute("DELETE FROM chapter_duty_events")
        result = api.read(c, gate.store, snap)
        assert not result.proof(key)
        assert result.responsibilities[3].status == "待取证"
        assert result.ending((result.responsibilities[3].record,)).status == "read"
        assert c.execute("SELECT status FROM chapter_duties").fetchone()[0] == "fulfilled"
        raise InterruptedError

    with pytest.raises(InterruptedError):
        gate.db.write(remove)
    gate.db.read(read)
