"""N09. A missing index hit is never evidence of an unwritten requirement."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.commit.publish import Publisher
from novel.core.material import Domain, Kind, Source, TextVersion
from novel.memory import continuity, opening
from novel.storage.material import LocalMaterialStore
from tests.test_continuity import approved as approved
from tests.test_continuity import assigned as assigned
from tests.test_continuity import base as base
from tests.test_continuity import comparison_for as comparison_for
from tests.test_continuity import fixture as fixture
from tests.test_continuity import library as library
from tests.test_continuity import opened as opened
from tests.test_continuity import ordinary_case as ordinary_case
from tests.test_continuity import planned as planned
from tests.test_continuity import ready as ready
from tests.test_continuity import released as released
from tests.test_continuity import second_lock
from tests.test_continuity import source as book_source  # noqa: F401

pytestmark = pytest.mark.offline


@pytest.fixture
def source(request, monkeypatch):
    if "literal_line" in request.fixturenames:
        # The commissioned sentence must occupy the whole paragraph, without the padding in the generic fixture.
        from tests import test_planning_book as plan

        monkeypatch.setattr(plan.first, "SECOND", plan.QUOTE)
    return request.getfixturevalue("book_source")


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N09_lagging_index_reopens_actual_end_and_preserves_uncertainty(ordinary_case):
    from novel.memory.correction import prepare
    from novel.planning.impact import search

    gate, req = ordinary_case
    first = Publisher(gate).submit(req)
    second = second_lock(gate, req, first, True, "原件")
    s = second.actual
    receipt = str(second.receipt_id)
    gate.db.write(
        lambda c: (
            c.execute(
                "INSERT INTO index_watermarks VALUES(?,?,?)",
                (s.book_id, "fts", first.actual.snapshot_id),
            ).rowcount
        )
    )

    def check(c):
        chain = continuity.read(c, gate.store, s, receipt=receipt)
        scope = search.ranges(chain, 1, 2)
        assert scope == ((1, 1, 1), (2, 1, 1))
        term = "许川接过"

        def scan(**kw):
            params = dict(first=1, last=2, allowed=scope, terms=(term,), people=(1, 2, 3), batch=1)
            return search.scan(c, s, chain, receipt, **(params | kw))

        report = scan()
        assert report.complete and report.status == "有证" and report.events
        assert report.index_through == 1 and len(report.batches) == 2
        assert report.hits == (chain.last.version.locate(1, term).unique(),)
        assert any(
            e.row.item.种类 == "物件" and e.event in report.events for e in chain.projection.events
        )
        assert scan(allowed=scope + scope).batches == report.batches
        actual = scan(terms=("许川收到原账册",))
        assert (
            actual.events == report.events
            and actual.hits[0].quote == "沈禾在渡口交出原账册，许川接过。"
        )
        assert not scan(terms=("沈禾收到原账册",)).events
        assert not scan(terms=("许川收到原账册",), people=(999,)).events
        denied = scan(allowed=scope[:1] * 2)
        assert (
            not denied.complete
            and denied.status == "权限不足"
            and not denied.hits
            and not denied.events
        )
        assert not scan(allowed=()).doubt
        assert scan(terms=("许先生",), people=(3,)).hits
        alias = scan(terms=("许川。",), people=(3,))
        assert (
            alias.status == "待核"
            and [q.quote for q in alias.hits] == ["许先生。"]
            and not alias.events
        )
        assert scan(terms=("许川接过",), people=(999,)).status == "待核"
        missing = scan(terms=("沈禾翻开原账册",), people=(1,))
        assert missing.status == "漏记" and missing.doubt.reason == "漏记"
        case = prepare(c, gate.store, s, missing.doubt)
        assert any(missing.hits[0].quote in line.quote for line in case.quotes)
        (requirement,) = opening.evidence(c, gate.store, s, 3)
        assert scan(requirement=requirement, terms=("亲手交付",)).status == "待核"
        future = scan(last=3, terms=("亲手交付",))
        assert not future.complete and future.status == "未到期"
        with pytest.raises(ValueError):
            search.scan(
                c, s, chain, str(first.receipt_id), first=1, last=2, allowed=scope, terms=(term,)
            )
        with pytest.raises(ValueError):
            search.scan(
                c,
                replace(s, memory=s.memory + 1),
                chain,
                receipt,
                first=1,
                last=2,
                allowed=scope,
                terms=(term,),
            )
        with pytest.raises(ValueError):
            scan(requirement=report.hits[0])

    gate.db.read(check)


def test_case_N09_only_unconditional_exact_original_demands_can_be_missing(tmp_path):
    from novel.planning.impact import search

    required = "第1章至第2章正文必须逐字写出“北渡口停航”。"
    assert search._literal(required, 1, 2) == "北渡口停航"
    assert search._literal("第2章正文须原样出现“北渡口停航”。", 2, 2) == "北渡口停航"
    for statement in (
        required,
        "若封航，" + required,
        "第1章正文须交代封航。",
        "第1章正文可以逐字写出“停航”。",
    ):
        assert not search._literal(statement, 1, 1)
    src = Source(Domain.FINAL, "舟", 1, 1)
    store = LocalMaterialStore(tmp_path, "舟")
    data = "北渡口\n停航。\n北渡口船已回。".encode()
    version = TextVersion.load(
        store, *(store.put(src, k, data) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    assert search._contains(version, "北渡口停航")
    assert not search._contains(version, "从未靠岸")
    chain = SimpleNamespace(frames=(SimpleNamespace(chapter=1, version=version),))
    holes = ((1, 1, 1), (1, 1, 1), (1, 3, 3))
    full = search.ranges(chain, 1, 1)
    assert search._union(chain, holes, 1, 1) != full
    assert search._union(chain, (*holes, (1, 2, 2)), 1, 1) == full


@pytest.fixture
def literal_line(monkeypatch):
    from tests import test_planning_book as plan

    monkeypatch.setattr(
        plan,
        "QUOTE",
        "第1章正文必须原样写出“风起。雾散。潮平。钟响。门开。旗落。人到。船停。点名。验账。签押。还印。沈禾亲手将原账册交给许川”。",
    )


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N09_terminate_only_for_a_signed_literal_gap_after_the_deadline(
    literal_line, ordinary_case
):
    from novel.planning.impact import search

    gate, req = ordinary_case
    lock = Publisher(gate).submit(req)
    s = lock.actual

    def read(c):
        chain = continuity.read(c, gate.store, s)
        (requirement,) = opening.evidence(c, gate.store, s, 3)

        def scan(**kwargs):
            values = dict(
                first=1, last=1, requirement=requirement, allowed=search.ranges(chain, 1, 1)
            )
            return search.scan(c, s, chain, chain.receipt, **(values | kwargs))

        assert scan().status == "未写明"
        assert scan(last=2).status == "未到期"
        assert scan(allowed=()).status == "权限不足"
        assert scan(terms=("查清1号船",)).status == "未写明"
        assert not scan(terms=("查清1号船",)).events

    gate.db.read(read)
