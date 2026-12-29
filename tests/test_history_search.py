"""H01. Lock real chapters. A retrieval request never names its own viewpoint or permission."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, RecordRef, Request, Source, Status
from novel.storage.commit import Change
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite.sources import register
from novel.workflow import graph
from tests.test_commit import BOOK
from tests.test_commit import book as book
from tests.test_commit import first as first

pytestmark = pytest.mark.offline


def lock(committer, store, n, body):
    version = committer.current()
    src = Source(Domain.FINAL, version.book_id, n * 3, 1)
    pair = tuple(store.put(src, k, body.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    req = Request(
        version.book_id,
        "test",
        1010 + n,
        f"lock{n}",
        version,
        {"final": (src.local_id, src.revision, pair[1].sha256)},
    )

    def write(c, v):
        register(c, store, *pair)
        return Change(
            replace(v, snapshot_id=f"ch{n}", last_chapter=n),
            (RecordRef(src.owner_id, "chapter", n, 1),),
        )

    return committer.lock(req, guard=lambda _: True, write=write).actual


def bind(book, snapshot, role="P07", task=77):
    def add(c):
        run = f"history{task}"
        graph.create(c, BOOK, run, snapshot.snapshot_id)
        graph.add(c, BOOK, run, (graph.Task(task, "prepare", snapshot.snapshot_id, "渡口", role),))

    book.db.write(add)


@pytest.fixture
def history(tmp_path, book, first):
    from novel.memory import search as h

    def build(chapters, *, role="P07", cutoff=None):
        store = LocalMaterialStore(tmp_path / "files", BOOK)
        for n, chapter in enumerate(chapters, 1):
            snapshot = lock(book, store, n, chapter)
        bind(book, snapshot, role)
        allowed = [h.View(snapshot, 77, role, cutoff if cutoff is not None else n, 1)]

        def permit(c, t):
            assert t["task_id"] == 77
            return allowed[0]

        return store, allowed, permit

    return build


def test_case_H01_untagged_first_interaction_survives_hundred_homonyms(history, book):
    from novel.memory import search as h

    early = "陆宁叫老关把账簿拿出来。\n他用一只缺口碗压住账角。\n老关抬眼看了他一下。"
    chapters = (
        [early]
        + ["陆宁与另一位老关从来没有见过面，缺口碗已经碎了。"] * 100
        + ["老关把修好的碗还给陆宁。"]
    )
    store, grant, permit = history(chapters)
    grant[0] = replace(
        grant[0],
        notes=tuple(
            h.Note(
                (n, p),
                people=((1,), (), (2,))[p - 1] if n == 1 else (1, 2) if n == 102 else (3, 4),
                scene=n,
            )
            for n in range(1, 103)
            for p in (range(1, 4) if n == 1 else (1,))
        ),
    )
    service = h.Search(book.db, store, permit)
    answer = service.ask(77, h.Query("缺口碗", people=(1, 2)))
    assert answer.status == Status.OK
    assert answer.hits[0].position == (1, 2)
    assert (102, 1) in [x.position for x in answer.hits]
    assert not any(1 < x.position[0] < 102 for x in answer.hits)
    assert service.expand(77, answer.hits[0], -1, 1).quote == early
    grant[0] = None
    assert service.ask(77, h.Query("缺口碗")).status == Status.DENIED
    with pytest.raises(ValueError):
        service.expand(77, answer.hits[0], 0, 1)


def test_case_H01_suffix_cannot_contribute_to_bm25_even_indirectly(history, book):
    from novel.memory import search as h

    store, grant, permit = history(
        ["木箱里放着铜锁。\n船头的木箱早已落水。", "铜锁在木箱旁。", "铜锁" * 500], cutoff=2
    )
    svc = h.Search(book.db, store, permit)
    query = h.Query("木箱 铜锁")
    answer = svc.ask(77, query)
    assert answer.status == Status.OK and all(x.position[0] <= 2 for x in answer.hits)
    assert all("lexical" in x.routes for x in answer.hits)
    grant[0] = replace(
        grant[0],
        aliases=(h.Alias(2, "铜锁在木箱旁", 3),),
        notes=(h.Note((1, 1), actor=1, target=2, recorded=3),),
    )
    assert svc.ask(77, query) == answer
    assert svc.ask(77, replace(query, last=3)).status == Status.DENIED
    assert svc.ask(77, replace(query, first=2)).hits[0].position == (2, 1)


def test_case_H01_viewpoint_slice_and_story_day_bind_expansion(history, book):
    from novel.memory import search as h

    first = "他没有答应交出木箱。"
    store, grant, permit = history(
        [first + "真名叫沈舟。\n三日后才听说木箱失踪。\n后来木箱沉入河里。"], role="P08"
    )
    svc = h.Search(book.db, store, permit)
    assert svc.ask(77, h.Query("木箱")).status == Status.DENIED
    grant[0] = replace(
        grant[0],
        day=4,
        allowed=(
            h.Visible((1, 1), 1, 2, 0, len(first)),
            h.Visible((1, 2), 2, 6),
            h.Visible((1, 3), 8, 3),
        ),
    )
    (hit,) = svc.ask(77, h.Query("木箱")).hits
    assert hit.citation.quote == first
    with pytest.raises(ValueError):
        svc.expand(77, hit, 0, 1)
    grant[0] = replace(grant[0], task=8)
    assert svc.ask(77, h.Query("木箱")).status == Status.DENIED


def test_case_H01_transfer_direction_counterexample_and_cause_cycle(history, book):
    from novel.memory import search as h

    store, grant, permit = history(
        ["他从东家手里接过箱子。", "他没有交箱子。", "他把箱子给了小二。", "小二劝他带走箱子。"]
    )
    grant[0] = replace(
        grant[0],
        notes=(
            h.Note((1, 1), actor=3, target=1, object_id=9, transfer=True, causes=((3, 1),)),
            h.Note((2, 1), actor=1, target=2, object_id=9, counter=True),
            h.Note((3, 1), actor=1, target=2, object_id=9, transfer=True, causes=((1, 1),)),
            h.Note((4, 1), actor=2, target=1, object_id=9),
        ),
    )
    svc = h.Search(book.db, store, permit)
    hand = svc.ask(77, h.Query("箱子", object_id=9, holder=True))
    assert [x.position for x in hand.hits][:2] == [(3, 1), (1, 1)]
    why = svc.ask(77, h.Query("因由", cause=(3, 1), depth=2))
    assert [x.position for x in why.hits] == [(1, 1)]
    assert svc.ask(77, h.Query("箱子", actor=2, target=1)).hits[0].position == (4, 1)
    hits = svc.ask(77, h.Query("箱子", actor=1, target=2)).hits
    assert {x.position for x in hits} == {(2, 1), (3, 1), (4, 1)}
    assert "counter" in next(x for x in hits if x.position == (2, 1)).routes


def test_case_H01_encoder_unavailable_does_not_prove_absence(history, book):
    from novel.memory import search as h

    store, grant, permit = history(["陆宁摸了摸空荡荡的口袋。"])

    class Slow:
        def encode(self, _):
            raise TimeoutError

    assert (
        h.Search(book.db, store, permit, Slow()).ask(77, h.Query("没带银子")).status
        == Status.TIMEOUT
    )
    assert (
        h.Search(book.db, store, permit).ask(77, h.Query("没带银子")).status == Status.UNAVAILABLE
    )


def test_case_H01_local_bge_uses_only_authorized_passages(history, book):
    from novel.memory import search as h
    from ops.learning_path import history as local_history

    store, _, permit = history(
        ["他昨天病了，高烧不退。", "一声鸡叫，天就亮了。", "他扭动身体，让开门口。", "生病" * 8200],
        cutoff=3,
    )
    with local_history(book.db, store, permit) as svc:
        for last in (2, 3):
            result = svc.ask(77, h.Query("身体不适，卧床休养", last=last))
            assert result.status == Status.OK and result.hits[0].position == (1, 1)
            assert "semantic" in result.hits[0].routes
            assert all(x.position[0] <= last for x in result.hits)
        assert any(x.position == (3, 1) and "lexical" in x.routes for x in result.hits)


def test_case_H01_expand_fails_when_neighbour_permission_changes_during_reread(history, book):
    from novel.memory import search as h

    store, grant, permit = history(["屋外大雨。\n有人敲门。"], role="P08")
    scene = replace(grant[0], day=4, allowed=(h.Visible((1, 1), 1, 1), h.Visible((1, 2), 1, 1)))
    grant[0] = scene
    service = h.Search(book.db, store, permit)
    hit = service.ask(77, h.Query("大雨")).hits[0]
    views = iter((scene, replace(scene, allowed=scene.allowed[:1])))
    service.authority = lambda c, t: next(views)
    with pytest.raises(ValueError, match="changed_permission"):
        service.expand(77, hit, 0, 1)


def test_case_H01_two_prefixes_equal_even_when_hidden_words_reverse_frequency(tmp_path):
    from novel.bootstrap.config import load_config
    from novel.bootstrap.runtime import build_runtime
    from novel.memory import search as h
    from novel.storage.commit import Committer
    from novel.storage.sqlite import Database
    from tests.test_commit import ACCEPT, accept

    def read(folder, ending):
        runtime = build_runtime(load_config())
        folder.mkdir(mode=0o700)
        with Database(folder / "book.db", subject=runtime.scope.subject, book_id=BOOK) as db:
            co = Committer(db, runtime)
            co.accept(ACCEPT, reserved_book=BOOK, write=accept)
            store = LocalMaterialStore(folder / "text", BOOK)
            lock(co, store, 1, "木箱里藏有账册。\n渡口只有木箱。\n账册留在渡口。")
            snapshot = lock(co, store, 2, ending)
            bind(co, snapshot)
            mask = h.View(
                snapshot,
                77,
                "P07",
                1,
                1,
                notes=(h.Note((1, 2), actor=1, target=2, recorded=2),),
                aliases=(h.Alias(1, ending[:6], 2),),
            )
            svc = h.Search(db, store, lambda c, t: mask)
            return svc.ask(77, h.Query("木箱 账册"))

    a = read(tmp_path / "a", "木箱" * 300)
    b = read(tmp_path / "b", "账册" * 300)
    assert a == b and len(a.hits) == 3


def test_case_H01_unchanged_scope_reuses_search_material_but_reopens_selected_source(
    history, book, monkeypatch
):
    from novel.memory import search as h

    store, grant, permit = history(["一个木箱。", "石桥。", "另一个木箱。"])
    actual = h.load
    chapters = []

    def track(c, store, source, **kw):
        chapters.append(source.local_id)
        return actual(c, store, source, **kw)

    monkeypatch.setattr(h, "load", track)
    service = h.Search(book.db, store, permit)
    assert service.ask(77, h.Query("木箱")).hits
    chapters.clear()
    assert service.ask(77, h.Query("石桥")).hits
    assert chapters == [6]
    grant[0] = replace(
        grant[0], notes=(h.Note((1, 1), actor=1, target=2, object_id=3, transfer=True),)
    )
    chapters.clear()
    assert service.ask(77, h.Query("持有", holder=True, object_id=3)).hits
    assert set(chapters) == {3}
    service.close()


def test_case_H01_dual_cache_is_bounded_by_authorized_view_and_visible_intersection(history, book):
    from novel.memory import search as h
    from tests.test_history_ranking import Counted

    early = "他把纸条递给掌柜。"
    later = "他终于还清了铺子里的旧账。"
    private = "父亲的真名是林太平。"
    store, grants, permit = history([early + private, later, private], role="P08")
    visible = (
        h.Visible((1, 1), 1, 1, 0, len(early)),
        h.Visible((2, 1), 2, 2),
        h.Visible((3, 1), 2, 9),
    )
    grants[0] = replace(grants[0], day=3, allowed=visible)
    worker = Counted()
    svc = h.Search(book.db, store, permit, worker)
    ask = h.Query("借钱经过")
    first = svc.ask(77, replace(ask, last=1))
    assert first.hits[0].citation.quote == early
    assert svc.ask(77, ask).hits
    assert svc.ask(77, h.Query("沿途借钱")).hits
    assert worker.called.count(early) == worker.called.count(later) == 1
    # A different reader only knows the second scene. Neither the old hit nor
    # its vector cache is a grant in this view.
    grants[0] = replace(grants[0], viewpoint=2, allowed=visible[1:])
    assert [x.citation.quote for x in svc.ask(77, ask).hits] == [later]
    assert worker.called.count(later) == 2
    assert all(private not in q for q in worker.called)
    with pytest.raises(ValueError):
        svc.expand(77, first.hits[0], 0, 0)
    svc.close()
