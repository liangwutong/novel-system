"""E09. Reattach the exact occurrence to the registered final text in the lock transaction."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.material import Domain, MaterialError, Source, Span, Versions
from novel.storage.sqlite.sources import load, register
from novel.verify import extract
from tests.test_candidate_extract import quote, statement
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import intact
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case
from tests.test_sources import BOOK, pair
from tests.test_sources import book as book
from tests.test_sources import store as store

pytestmark = pytest.mark.offline
AFTER = Versions(BOOK, "锁一", 1, 1, 2, 1, 1, 1, 1)


@pytest.fixture
def sample(book, store):
    line = "沈禾点灯。"
    text = line * 2 + "\r\n许川望着船。"
    raw = text.encode()
    draft = Source(Domain.CANDIDATE, BOOK, 9, 2, "甲")
    saved = register(book, store, *pair(store, draft, raw), branch="甲")
    final = register(book, store, *pair(store, Source(Domain.FINAL, BOOK, 1, 1), raw))
    doc = SimpleNamespace(version=saved, writer=9, revision=2, branch="甲", chapter=1, text=text)
    phrase = line + "\r\n许川"
    owned = (Span(1, 0, len(line) * 2), Span(2, 0, len("许川望着船。")))
    event = dict(
        statement("能力"),
        对象="灯",
        引句=[quote(line), quote(phrase)],
        附项=dict(
            能力原称="点灯",
            阶段="使用",
            器具="灯",
            环境="船上",
            成本="油",
            持续="待证",
            限制="待证",
            结果="灯亮",
            必要条件依据=[quote(line)],
        ),
    )
    value = extract.Extract.model_validate(
        dict(
            覆盖范围=[1, 2],
            变化=[event],
            待辨=[dict(所疑="谁的船", 可能所指=[], 引句=[quote(phrase)])],
            未完=[
                dict(
                    事项="候船",
                    在场者=["许川"],
                    已到哪一步="望着船",
                    引句=[quote("许川望着船。", 2)],
                )
            ],
        )
    )
    batch = extract.verify(value, doc, 4, 1, owned)
    return extract.Aggregate(
        doc, owned, batch.changes, batch.doubts, batch.unfinished, "a" * 64
    ), final


@pytest.mark.parametrize("field", ["citations", "requirements", "mentions"])
def test_case_E09_reject_foreign_citations_even_when_text_identical(book, sample, field):
    from novel.commit.publish import evidence

    agg, final = sample
    row = agg.changes[0]
    q, *tail = getattr(row, field)
    other = replace(q, source=replace(q.source, owner_id="书乙"))
    bad = replace(row, **{field: (other, *tail)})
    with pytest.raises(MaterialError):
        evidence.write(book, AFTER, replace(agg, changes=(bad,)), final)
    assert not book.execute("SELECT 1 FROM chapter_events").fetchone()


def test_case_E09_move_exact_final_occurrence_and_keep_group_and_evidence_order(book, sample):
    from novel.commit.publish import evidence

    agg, final = sample
    with pytest.raises(MaterialError):
        evidence.write(book, AFTER, agg, agg.candidate.version)
    with pytest.raises(MaterialError):
        evidence.write(book, replace(AFTER, last_chapter=2), agg, final)
    rows = evidence.write(book, AFTER, agg, final)
    assert [(n, kind, e.key) for n, kind, e in rows] == [
        (1, "change", (4, 1)),
        (2, "doubt", (4, 1)),
        (3, "pending", (4, 1)),
    ]
    first = rows[0][2]
    assert first.item == agg.changes[0].item
    assert first.requirements == (first.citations[0],)
    assert first.requirements[0].spans == (Span(1, 5, 10),)
    assert first.source.spans == (Span(1, 5, 10), Span(2, 0, 2))
    for _, _, row in rows:
        for q in row.citations + row.requirements + row.mentions:
            assert final.verify(q) == q.quote
    assert evidence.digest(rows) != evidence.digest(rows[::-1])
    with pytest.raises(MaterialError):
        evidence.read(book, final)  # no matching lock yet
    # Even arbitrary SQL cannot insert an unknown paragraph or a non-final source as evidence.
    for domain, paragraph in (("candidate", 1), ("final", 3)):
        with pytest.raises(sqlite3.IntegrityError):
            book.execute(
                """INSERT INTO chapter_event_spans
              (book_id,event_id,chapter,domain,role,quote_no,segment_no,paragraph_no,start_cp,end_cp,sha256)
              VALUES (?,1,1,?,'quote',3,1,?,0,1,?)""",
                (BOOK, domain, paragraph, "a" * 64),
            )
    book.rollback()
    assert not book.execute("SELECT 1 FROM chapter_events").fetchone()


def test_case_E09_foreign_quote_aborts_real_lock_and_keeps_permit(
    terminal_case, approved, monkeypatch
):
    from novel.commit.publish import Publisher, evidence

    run, req = terminal_case
    write = evidence.write

    def wrong_book(c, after, aggregate, version):
        assert c.execute("SELECT 1 FROM sources WHERE domain='final'").fetchone()
        first, *rest = aggregate.changes
        q, *tail = first.citations
        altered = replace(q, source=replace(q.source, owner_id="错书"))
        bad = replace(first, citations=(altered, *tail))
        return write(c, after, replace(aggregate, changes=(bad, *rest)), version)

    with monkeypatch.context() as patch:
        patch.setattr(evidence, "write", wrong_book)
        with pytest.raises(MaterialError, match="quote_mismatch"):
            Publisher(run).submit(req)
    intact(run)
    approved[1][3].seconds += 91
    Publisher(run).submit(req)

    def read(c):
        final = load(c, run.store, Source(Domain.FINAL, run.book, 1, 1), final_evidence=True)
        return evidence.read(c, final)

    def damaged(c):
        assert c.execute("DELETE FROM chapter_event_spans WHERE role='quote'").rowcount
        read(c)

    original = run.db.read(read)
    assert original[0][1] == "change"
    with pytest.raises(MaterialError, match="changed_event"):
        run.db.write(damaged)
    assert run.db.read(read) == original
