"""MG. One fresh five-edition partition, real local services and reviewed model replays."""

import json
from dataclasses import replace
from functools import partial

import pytest

from novel.core.rights import Receiver, RightsError
from novel.learning.question import Desk, Permit
from novel.library.index import Index
from novel.library.publish import Builder, Publication, Recipe
from novel.library.read import Admission, from_library
from novel.library.reading import events
from novel.storage.sqlite import Database
from ops.library import database
from tests import test_gateway_approval as w
from tests.integration.learning.collection import annotated, collection, span
from tests.integration.learning.delivery import approve
from tests.integration.learning.reading import study
from tests.integration.learning.replay import config, script
from tests.integration.learning.test_chain import inquiry

pytestmark = pytest.mark.offline


def consequence(main, initial):
    gw = main.gateway()
    permit = Permit(w.digest("反查".encode()), 2, 3)
    desk = Desk(
        gw, gw, lambda _: permit, Receiver("L04", "deepseek", "cn", 0, False, False), w.REVIEWER
    )
    topic = replace(
        initial,
        parent=w.request(51),
        decision="追查归来时带回的证据",
        task=w.block("任务", "青石关来客带回收据，怎样回到前卷的疑案？", 1),
    )
    question = dict(
        决定="请求范例",
        眼前写法="海船入港",
        关系与处境="有人不肯先领补偿，要等失散者带回印证。",
        需读范围=dict(起="拾得契纸", 止="印记相合", 粒度="跨卷过程"),
        回避条件="无",
    )
    main.expect("L04", "main", question, "青石关")
    desk.open(topic, w.claim(gw, 51), 54)
    assert desk.decide(topic) == question
    main.expect("W01", "main", {"条目": [w.ALLOW]}, "海船入港")
    desk.review(topic, w.claim(gw, 51), 55)
    return desk.release(topic)


def change_generation(books, retriever, grant, reads):
    # Build under the same right. Publication is separate, reversible and fenced by the old head.
    version = grant.catalog
    source = books.versions[version]
    current = books.releases[version]
    index = retriever.index
    stage = Builder(Index(partial(database, "stage"), index.library, index.encoder, index.lexicon))
    publish = Publication(partial(database, "publish"), index.library)
    fresh = stage.stage(
        books.search,
        grant,
        prepared=source.prepared,
        result=annotated(source, grant, books.originals[version], 3),
        recipe=Recipe("C02.1", "C01.1", ("自拟证据",), "MG.2"),
    )
    assert fresh.batch != current.batch
    previous = reads.current()
    publish.activate(books.search, grant, fresh.batch, expected=current.batch)
    with pytest.raises(RightsError, match="edition_changed"):
        reads.current()
    with pytest.raises(RightsError, match="stale_head"):
        publish.activate(books.search, grant, current.batch, expected=None)
    assert publish.activate(books.search, grant, current.batch, expected=fresh.batch) == current
    assert reads.current() == previous


def trace_back(tmp_path, books, raw):
    question = json.loads(raw)
    who = question["匿名请求号"]
    key = w.digest(raw)
    query = books.access(key, who, question["用途凭证"])
    access = query.access(key)
    path = tmp_path / "probe.db"

    def open_reads(db):
        return from_library(
            db,
            raw,
            query,
            books.scorer,
            access=lambda q: Admission(access, 2, 3) if q == key else None,
        )

    with Database(path, subject=access.use.subject, book_id="learning_" + who) as db:
        reads = open_reads(db)
        first = reads.find()
        (ending,) = query.recall.lanes["keyword"]
        v = ending.version
        lines = books.originals[v]
        assert books.versions[v].prepared.edition.catalog.work_id == "潮契"
        assert ending.hit == span(lines, 6) and ending.quote == lines[5]
        assert tuple(s.chapter for s in ending.steps) == (1, 3, 4, 5, 6)
        assert ending.steps[1].skipped == span(lines, 2)
        assert any(
            hit.version == v
            and hit.quote == lines[0]
            and hit.hit == span(lines, 1)
            and "echo:1>6:reverse" in hit.paths
            for hit in query.recall.lanes["links"]
        )
        tide, other, last = sorted(first.pages, key=lambda p: p.ref.version != v)
        assert tide.ref.version == v and len({p.group for p in first.pages}) == 3
        assert [c.volume for c in tide.directory] == [1, 1, 1, 2, 2, 2]
        full = (span(lines, 1, 6),)
        with pytest.raises(RightsError, match="outside_opened"):
            reads.page(tide.ref, full)
        opened = reads.expand(tide.ref, full, "补齐起因到印记相合的原文")
        assert opened.expansions == 1
        original = opened.pages[0].reading
        grant = original.selections[0].grant
        assert (grant.fingerprint, books.releases[v].batch) == (ending.stamp, ending.batch)
        assert original.citations[0].quote.splitlines() == list(lines)
        window = span(books.originals[other.ref.version], 1, 6)
        assert reads.expand(other.ref, (window,), "查第二来源缺段").expansions == 0

    with Database(path, subject=access.use.subject, book_id="learning_" + who) as db:
        reopened = open_reads(db)
        assert reopened.page(tide.ref, full).pages[0].reading == original
        assert reopened.expand(tide.ref, full, "复查同段").expansions == 0
        with pytest.raises(RightsError, match="read_limit"):
            reopened.expand(last.ref, (span(books.originals[last.ref.version], 1, 6),), "再补一部")
        assert [r.expansions for r in reopened.history()] == [2, 1, 0]
        change_generation(books, query, grant, reopened)


def check_batches(books, samples):
    first = samples.outcome[0]
    version = first.part.ref.version
    lines = books.originals[version]
    seen = [
        e for e in events(samples.driver.service.db) if e.role == "L06" and e.version == version
    ]
    assert [e.mode for e in seen] == ["stop", "contrast", "batch", "batch", "merge"]
    stop, contrast, left, right, _ = seen
    assert stop.sent == stop.received == (span(lines, 1, 3),)
    assert contrast.cited and any(w.first == 6 for w in contrast.cited)
    (part,) = left.received
    (rest,) = right.received
    assert part == span(lines, 1, part.last) and rest == span(lines, part.last + 1, 6)
    assert right.sent == (span(lines, part.last), rest)
    assert first.covered == (span(lines, 1, 6),)


def test_case_MG_rebuild_reverse_echo_recover_and_trace_recipients(tmp_path):
    cfg = config(tmp_path)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        main = script(db, cfg, book=True)
        topics = [inquiry(main, i) for i in range(5)]
        raw = consequence(main, topics[0][0])
        with collection(tmp_path, main.gateway()) as books:
            trace_back(tmp_path, books, raw)
            for i, (topic, permit, packet) in enumerate(topics):
                with study(tmp_path, main, books, packet, i) as samples:
                    if i == 0:
                        check_batches(books, samples)
                    approve(main, books, samples, i, topic, permit)
            assert not main.queue
            rows = db.read(
                lambda c: c.execute(
                    """SELECT u.packet,u.manifest,u.adoption,m.version,m.batch,m.search,
                    s.credential IS NOT NULL AS stopped FROM learning_uses u
                    JOIN learning_materials m USING(book_id,packet)
                    LEFT JOIN learning_stops s ON s.book_id=m.book_id AND s.version=m.version
                        AND s.purpose='display' AND s.credential=m.display
                    ORDER BY u.task_id,m.position"""
                ).fetchall()
            )
            assert len({row["packet"] for row in rows}) == 5
            assert [json.loads(row["manifest"])["role"]["card"] for row in rows] == [
                "P01",
                "P01",
                "P03",
                "P05",
                "P07",
                "W04",
            ]
            assert [row["stopped"] for row in rows] == [0, 0, 0, 0, 0, 1]
            for row in rows:
                release = books.releases[row["version"]]
                assert (row["batch"], row["search"]) == (release.batch, release.stamp)
                assert row["adoption"] is None
