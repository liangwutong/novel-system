"""Exercise H01's ranking boundary with observable synthetic embeddings only."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.memory.search.model import Alias, Note, Query

pytestmark = pytest.mark.offline


def corpus(*lines):
    return {
        (n, 1): SimpleNamespace(quote=line, sha256=sha256(line.encode()).hexdigest())
        for n, line in enumerate(lines, 1)
    }


class Counted:
    def __init__(self, version="A"):
        self.version = version
        self.called = []

    def split(self, texts):
        return tuple(((0, len(t), len(t)),) for t in texts)

    def encode(self, texts):
        self.called.extend(texts)
        return tuple((1.0, 0.0) if "纸条" in t or "借钱" in t else (0.0, 1.0) for t in texts)


def test_case_H01_name_only_needs_action_and_visible_aliases():
    from novel.memory.search.rank import rank

    docs = corpus(
        "陆宁来了。",
        "柜台下多出他写的一张纸条。",
        *(["陆宁转身出门。"] * 100),
        "陆宁昨日又进店了。",
    )
    aliases = (Alias(1, "陆宁"), Alias(1, "小九"))
    notes = (Note((1, 1), people=(1,)), Note((103, 1), people=(1,)))
    worker = Counted()
    hits = rank(docs, Query("陆宁借钱", people=(1,)), notes, aliases, worker)
    assert hits[0][0] == (2, 1) and "semantic" in hits[0][1]
    assert (103, 1) in {pos for pos, _, _ in hits}
    other = corpus("小九把斗笠交还了。", "小林抱住斗笠。")
    by_alias = rank(other, Query("陆宁", people=(1,)), (), aliases, None)
    assert [p for p, _, _ in by_alias] == [(1, 1)]


def test_case_H01_positive_direction_early_counter_and_unrelated_noise():
    from novel.memory.search.rank import rank

    docs = corpus(
        "古董店在卖箱子。",
        "他把箱子交给同僚。",
        "掌柜拒绝收留箱子。",
        "他这次没有交出箱子。",
        "昨日又让同僚收下箱子。",
    )
    notes = (
        Note((2, 1), actor=1, target=2),
        Note((3, 1), actor=8, target=9, counter=True),
        Note((4, 1), actor=1, target=2, counter=True),
        Note((5, 1), actor=1, target=2),
    )
    hits = rank(docs, Query("箱子", actor=1, target=2), notes, (), None)
    assert {p for p, _, _ in hits} == {(2, 1), (4, 1), (5, 1)}
    assert hits[0][0] in {(2, 1), (5, 1)}
    assert sum("counter" in channels for _, channels, _ in hits) == 1


def test_case_H01_same_view_uses_one_fts_and_one_vector_per_paragraph(monkeypatch):
    import importlib

    ranking = importlib.import_module("novel.memory.search.rank")
    connections = []
    connect = ranking.sqlite3.connect

    def capture(*args, **kwargs):
        db = connect(*args, **kwargs)
        connections.append(db)
        return db

    monkeypatch.setattr(ranking.sqlite3, "connect", capture)
    docs = corpus("一张纸条。", "柜上有盏灯。", "柜上有盏灯。")
    worker = Counted()
    cache = {}

    def run(question):
        return ranking.rank(docs, Query(question, semantic=True), (), (), worker, cache=cache)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(run, ("借钱", "借钱经过"))
    assert a[0][0] == b[0][0] == (1, 1)
    assert len(connections) == 1
    assert worker.called.count("一张纸条。") == worker.called.count("柜上有盏灯。") == 1
    worker.version = "B"
    run("借钱")
    assert worker.called.count("一张纸条。") == 2
    docs = corpus("新景象。")
    assert len(run("借钱")) == 1 and len(connections) == 2
    ranking.clear_cache(cache)
    for db in connections:
        with pytest.raises(ranking.sqlite3.ProgrammingError):
            db.execute("select 1")


def test_case_H01_inherited_title_has_chapter_bounds():
    from novel.memory.search.rank import rank

    docs = corpus("县尉正要出门。", "县尉调离本地。", "县尉上任。")
    aliases = (Alias(1, "县尉", 1, 2), Alias(2, "县尉", 3))
    for entity, selected in ((1, {1, 2}), (2, {3})):
        hits = rank(docs, Query("县尉", people=(entity,)), (), aliases, None)
        assert {p[0] for p, _, _ in hits} == selected


def test_case_H01_mixed_id_and_disputed_handover():
    from novel.memory.search.rank import rank

    docs = corpus("说书人陆A把木箱交给了掌柜。", "掌柜并没有把木箱送给小二。")
    found = rank(docs, Query("木箱"), (), (Alias(1, "陆A"),), None)
    assert len(found) == 2
    notes = (
        Note((1, 1), actor=1, target=2, object_id=9, transfer=True),
        Note((2, 1), actor=2, target=3, object_id=9, transfer=True, counter=True),
    )
    hits = rank(docs, Query("木箱", object_id=9, holder=True), notes, (), None)
    assert [p for p, _, _ in hits] == [(1, 1)]


def test_case_H01_dual_semantic_lead_survives_literal_noise_and_homonyms():
    from novel.memory.search.rank import rank

    docs = corpus(
        "他扭动身体，让开门口。",
        *(["他站直身体。"] * 45),
        "他昨天病了，高烧不退。",
        *(["天就亮了。"] * 100),
        "他披上袍子遮住身体。",
    )

    class Illness(Counted):
        def encode(self, texts):
            self.called.extend(texts)
            return tuple((1.0, 0.0) if "卧床" in t or "高烧" in t else (0.0, 1.0) for t in texts)

    query = Query("身体不适，卧床休养")
    assert all(p != (47, 1) for p, _, _ in rank(docs, query, (), (), None))
    matches = rank(docs, query, (), (), Illness())
    assert matches[0][0] == (47, 1) and matches[0][1] == ("semantic",)
    assert any("lexical" in routes for _, routes, _ in matches)

    # Exact identity is not a free-text search for other people with that title.
    worker = Illness()
    docs = corpus("县尉入城。", "县尉今日上任。")
    identities = (Alias(1, "县尉", 1, 1), Alias(2, "县尉", 2))
    hits = rank(docs, Query("县尉", people=(2,)), (), identities, worker)
    assert [p for p, _, _ in hits] == [(2, 1)] and not worker.called


def test_case_H01_dual_complete_literal_still_keeps_implicit_evidence():
    from novel.memory.search.rank import rank

    docs = corpus(
        "借钱是戏台上的曲名。",
        *(["酒铺开门。"] * 100),
        "他把写好的纸条揉皱了，又一点点摊平，递向掌柜。",
        "另一个客人问借钱的曲子。",
    )
    hits = rank(docs, Query("借钱"), (), (), Counted())
    assert any(p == (102, 1) and routes == ("semantic",) for p, routes, _ in hits)
    assert any("lexical" in routes for _, routes, _ in hits)


def test_case_H01_dual_direction_and_denial_survive_weaker_pair():
    from novel.memory.search.rank import rank

    docs = corpus("他说过要借钱。", "他并没有借钱。", "他已经把钱交给掌柜了。", "他把信收起来。")
    notes = (
        Note((1, 1), people=(1, 2)),
        Note((2, 1), actor=1, target=2, counter=True),
        Note((3, 1), actor=1, target=2),
    )
    worker = Counted()
    hits = rank(docs, Query("借钱", actor=1, target=2), notes, (), worker)
    assert hits[0][0] == (3, 1) and "direction" in hits[0][1]
    assert any(p == (2, 1) and "counter" in routes for p, routes, _ in hits)
    worker.called.clear()
    rank(docs, Query("交账", object_id=2, holder=True), notes, (), worker)
    rank(docs, Query("为何", cause=(2, 1)), notes, (), worker)
    assert not worker.called


def test_case_H01_dual_relationship_keeps_both_endpoints_and_untagged_choice():
    from novel.memory.search.rank import rank

    docs = corpus(
        "那年同门，两人还可以笑着说起借钱。",
        "师兄提起借钱。",
        *(["窗下正下着雨。"] * 100),
        "他把分家时仅剩的地契压在药方底下，趁对方转过身，悄悄走了。",
        "如今见面，他只叫了一声先生。",
    )
    notes = tuple(Note((n, 1), people=(1, 2)) for n in (1, 2, 104))

    class Concern(Counted):
        def encode(self, texts):
            self.called.extend(texts)
            return tuple((1.0, 0.0) if t == "借钱" or "地契" in t else (0.0, 1.0) for t in texts)

    hits = rank(docs, Query("借钱", people=(1, 2)), notes, (), Concern())
    assert {p[0] for p, _, _ in hits} == {1, 103, 104}
    assert next(r for p, r, _ in hits if p == (103, 1)) == ("semantic",)
