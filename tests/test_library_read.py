"""G07. Real local U12 reads and SQLite receipts, synthetic approved G06 results."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.core.material import Domain, Kind, Source, TextVersion
from novel.core.rights import Action, Catalog, Reader, RightsError, Rule, Selection, Use, Window
from novel.learning.question.protocol import Permit, render
from novel.library.rank import Result
from novel.library.retrieve import Access, Step
from novel.library.retrieve import Source as Allowed
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage
from novel.storage.sqlite import Database
from tests.test_library_rank import item, recall
from tests.test_rights import ACTOR, NOW, grant

pytestmark = pytest.mark.offline
TEXT = (
    "小树低声求助。",
    "风把门吹开。",
    "掌柜应了一声。",
    "账房忙着找钥匙。",
    "两人在柜台会合。",
    "银钱已经付清。",
)
ALIAS = "7" * 32


def w(a, b=None):
    b = b or a
    return Window(a, 0, b, len(TEXT[b - 1]))


@contextmanager
def service(tmp_path, *, gap=False, kind="场景", reads=3):
    from novel.library.read import Admission, Edition, Reads

    storage = LocalMaterialStore(tmp_path / "sources", "样书", external=True)
    origin = Source(Domain.EXTERNAL, "样书", 1, 1)
    text = "\n".join(TEXT).encode()
    version = TextVersion.load(
        storage, storage.put(origin, Kind.ORIGINAL, text), storage.put(origin, Kind.TEXT, text)
    )
    parts = tuple((1 if i < 4 else 2, i + (1 if gap and i >= 4 else 0), 1) for i in range(1, 7))
    catalog = Catalog.build("作品", "来源", 1, version, parts, gaps=(4,) if gap else ())
    pin = storage.put(replace(origin, local_id=2), Kind.ORIGINAL, catalog.to_bytes())
    ledger = LocalLedger(tmp_path / "rights")
    ranges = (w(1, 3), w(4, 6)) if gap else (w(1, 6),)
    g = replace(
        grant(catalog),
        rules=tuple(Rule(a, r) for r in ranges for a in (Action.READ, Action.SEARCH)),
    )
    ledger.issue(g)
    package = LocalPackage(tmp_path / "sources", (pin,))
    reader = Reader(package, ledger, ACTOR, g.project, lambda: NOW)
    token = Permit("c" * 64, 2, 3)
    q = recall().question
    q = q.model_copy(update={"需读范围": q.需读范围.model_copy(update={"粒度": kind})})
    raw = render(q, token, ALIAS)
    identity = sha256(raw).hexdigest()
    access = Access(
        ALIAS,
        token.token,
        Use(ACTOR, g.project, g.purpose, Action.SEARCH),
        tuple(Allowed(Selection(g, r)) for r in ranges),
    )
    primary = replace(
        item(1), version=g.catalog, stamp=g.fingerprint, target=w(1), hit=w(1), quote=TEXT[0]
    )
    box = SimpleNamespace(
        edition=Edition(catalog, reader, primary.batch),
        grant=g,
        ledger=ledger,
        calls=[],
        result=(primary,),
        admission=Admission(access, 2, reads),
        fail=False,
    )

    def search(data, rephrase, excluded):
        assert data == raw
        box.calls.append((rephrase, excluded))
        if box.fail:
            raise TimeoutError
        return Result(identity, "7" * 64, box.result, (), ())

    def resolve(request, v, s):
        assert (request, v, s) == (identity, g.catalog, g.fingerprint)
        return box.edition

    with Database(tmp_path / "learning.db", subject=ACTOR, book_id="learning_" + ALIAS) as db:

        def open_reads():
            return Reads(
                db,
                raw,
                access=lambda key: box.admission if key == identity else None,
                search=search,
                resolve=resolve,
            )

        box.reopen = open_reads
        box.db = db
        yield open_reads(), box


def quotes(report):
    return [citation.quote for page in report.pages for citation in page.reading.citations]


def test_case_G07_response_consequence_restart_page_and_wrong_candidate(tmp_path):
    with service(tmp_path) as (books, b):
        original = books.find()
        assert quotes(original) == [TEXT[0]] and (original.queries, original.expansions) == (1, 2)
        ref = original.pages[0].ref
        for forged in (
            replace(ref, request="a" * 64),
            replace(ref, version="b" * 64),
            replace(ref, number=3),
        ):
            with pytest.raises(RightsError):
                books.expand(forged, (w(3),), "回应")
        with pytest.raises(RightsError):
            books.page(ref, (w(3),))
        response = books.expand(ref, (w(3), w(2)), "回应")
        assert response.expansions == 1 and quotes(response) == ["\n".join(TEXT[1:3])]
        again = b.reopen()
        assert quotes(again.find()) == [TEXT[0]] and len(b.calls) == 1
        assert again.expand(ref, (w(2, 3),), "回应") == response
        assert again.page(ref, (w(1, 3),)).expansions == 1
        assert again.expand(ref, (w(3),), "不同说法").expansions == 1
        outcome = again.expand(ref, (w(6),), "后果")
        assert quotes(outcome) == [TEXT[5]] and outcome.expansions == 0
        assert again.page(ref, (w(2),)).expansions == 0
        with pytest.raises(RightsError):
            again.expand(ref, (w(4),), "第三次")
        assert again.current().pages[0].opened == (w(1, 3), w(6))
        assert (
            b.db.read(lambda c: c.execute("SELECT count(*) FROM library_reads").fetchone()[0]) == 3
        )
        logged = b.db.read(
            lambda c: tuple(row[0] for row in c.execute("SELECT result FROM library_reads"))
        )
        assert not any(line in str(logged) for line in TEXT)
        b.edition = replace(b.edition, batch="5" * 64)
        with pytest.raises(RightsError):
            again.page(ref, (w(1),))
        b.edition = replace(b.edition, batch="4" * 64)
        b.ledger.revoke(b.grant)
        with pytest.raises(RightsError):
            books.find()


def test_case_G07_interruption_is_not_empty_requery_cannot_expand_question(tmp_path):
    from novel.library.read import Interrupted

    with service(tmp_path) as (books, b):
        b.fail = True
        with pytest.raises(Interrupted):
            books.find()
        assert (
            b.db.read(lambda c: c.execute("SELECT status FROM library_reads").fetchone()[0])
            == "interrupted"
        )
        b.fail = False
        ref = b.reopen().find().pages[0].ref
        with pytest.raises(RightsError):
            books.find("新增本书私密真相", (ref,))
        retry = books.find("代为还债", (ref,))
        assert not retry.pages and retry.stopped and retry.queries == 0
        assert b.reopen().find("代为还债", (ref,)) == retry and len(b.calls) == 3
        with pytest.raises(RightsError):
            books.find("付清", (ref,))
        with pytest.raises(RightsError):
            books.expand(ref, (w(3),), "缺失回应")


def test_case_G07_missing_chapter_not_merged_and_server_caps_apply(tmp_path):
    with service(tmp_path, gap=True, reads=2) as (books, b):
        ref = books.find().pages[0].ref
        view = books.expand(ref, (w(2, 5),), "缺章")
        assert quotes(view) == ["\n".join(TEXT[1:3]), "\n".join(TEXT[3:5])]
        assert view.pages[0].gaps and view.expansions == 0
        assert [ch.chapter for ch in view.pages[0].directory] == [1, 2, 3, 5, 6, 7]
        with pytest.raises(RightsError):
            books.expand(ref, (w(6),), "不得信任来件预算")


def test_case_G07_meeting_retains_independent_actions_and_skipped_participants(tmp_path):
    with service(tmp_path, kind="完整过程") as (books, b):
        (primary,) = b.result

        def step(n, people):
            return Step(
                w(n), n, TEXT[n - 1], people, n, w(2) if n == 3 else None, (9,) if n == 3 else ()
            )

        b.result = (
            replace(
                primary,
                target=w(1, 6),
                hit=w(5),
                quote=TEXT[4],
                process=1,
                steps=(step(1, (1,)), step(3, (2,)), step(5, (1, 2))),
            ),
        )
        result = books.find()
        assert quotes(result) == [TEXT[0], "\n".join(TEXT[2:])]
        view = result.pages[0]
        assert view.intervals[0].chapters == 1 and view.intervals[0].people == (9,)
        assert view.intervals[0].left == w(1) and view.intervals[0].right == w(3)
        assert result.expansions == 2


@contextmanager
def ranked(tmp_path, *, separate=False):
    """Only the PG adapter, encoder and scorer are local synthetic ports."""
    from novel.library.rank import Batches, Score
    from novel.library.read import from_library
    from novel.library.retrieve import Retriever

    with service(tmp_path) as (initial, b):
        access = b.admission.access
        selected = access.sources[0].selection
        original = access.use
        if separate:
            from novel.library.retrieve import ProjectSource

            access = replace(
                access,
                use=replace(original, project="问例"),
                sources=(ProjectSource(selected, use=original),),
            )
            b.admission = replace(b.admission, access=access)
        edition = b.edition
        observed = []

        class Local:
            @staticmethod
            def resolve(version, name, revision, use, bounds):
                assert (version, name, revision, use, bounds) == (
                    b.grant.catalog,
                    b.grant.name,
                    b.grant.revision,
                    original,
                    w(1, 6),
                )
                return SimpleNamespace(
                    selection=selected,
                    edition=SimpleNamespace(catalog=edition.catalog, group="同源"),
                )

            @staticmethod
            def reader(use, selections, *, subranges):
                assert subranges and use == original and selections == (selected,)
                return edition.reader

        class Index:
            library = Local()
            encoder = SimpleNamespace(version="1" * 64)
            lexicon = SimpleNamespace(version="2" * 64)

            @staticmethod
            def keyword(use, selection, ref, text):
                observed.append(text)
                return tuple(
                    SimpleNamespace(
                        kind="original",
                        number=n,
                        scenes=(),
                        bounds=w(n),
                        score=4 - n,
                        citation=SimpleNamespace(quote=TEXT[n - 1]),
                    )
                    for n in ((1,) if text == "代为还债" else (1, 3))
                )

            @staticmethod
            def semantic(*args, kind):
                return ()

        class Scorer:
            version = "9" * 64

            @staticmethod
            def score(question, choices):
                return Batches("9" * 64, tuple(Score(1.0, 15, 0, len(q)) for _, q in choices))

        ref = SimpleNamespace(mode=Action.SEARCH, bounds=selected.bounds)
        release = SimpleNamespace(
            batch=edition.batch,
            indexes=(ref,),
            key=(b.grant.catalog, b.grant.fingerprint, edition.batch),
        )
        retriever = Retriever(
            Index(),
            SimpleNamespace(read=lambda use, selection: ()),
            SimpleNamespace(current=lambda *_: release),
            lambda key: access if key == initial.identity else None,
        )
        scorer = Scorer()

        def reopen():
            return from_library(b.db, initial.raw, retriever, scorer, access=lambda _: b.admission)

        yield reopen, b, observed, (retriever.index.encoder, retriever.index.lexicon, scorer)


@pytest.mark.parametrize("separate", [False, True])
def test_case_G07_rephrase_with_actual_retrieval_and_rank_services_binds_initial_question(
    tmp_path, separate
):
    with ranked(tmp_path, separate=separate) as (reopen, b, observed, _):
        books = reopen()
        first = books.find()
        assert quotes(first) == [TEXT[0]]
        old = first.pages[0].ref
        second = books.find("付清", (old,))
        assert observed == ["代为还债", "付清"] and quotes(second) == [TEXT[2]]
        assert [p.ref.number for p in books.current().pages] == [2]
        with pytest.raises(RightsError):
            books.expand(old, (w(2),), "已排除")
        assert books.find("付清", (old,)) == second and len(observed) == 2
        b.ledger.revoke(b.grant)
        with pytest.raises(RightsError):
            books.find("付清", (old,))


@pytest.mark.parametrize("component", [0, 1, 2], ids=["encoder", "lexicon", "scorer"])
def test_case_G07_versions_pin_recovery_and_cached_reads(tmp_path, component):
    with ranked(tmp_path) as (reopen, _, observed, versions):
        books = reopen()
        page = books.find()
        target = versions[component]
        previous = target.version
        target.version = "f" * 64
        with pytest.raises(RightsError, match="changed_retrieval"):
            books.current()
        with pytest.raises(RightsError, match="changed_admission"):
            reopen().find()
        target.version = previous
        assert reopen().find() == page and len(observed) == 1


def test_case_G07_reject_changed_engine_during_ranking_and_wrong_result_version(tmp_path):
    with ranked(tmp_path) as (reopen, _, observed, versions):
        encoder, _, scorer = versions
        books = reopen()
        original = scorer.score

        def swap(question, choices):
            result = original(question, choices)
            encoder.version = "a" * 64
            return result

        scorer.score = swap
        with pytest.raises(RightsError, match="changed_retrieval"):
            books.find()
        encoder.version = "1" * 64
        scorer.score = lambda *args: replace(original(*args), version="b" * 64)
        with pytest.raises(RightsError, match="changed_retrieval"):
            reopen().find()
        scorer.score = original
        result = reopen().find()
        assert quotes(result) == [TEXT[0]] and result.queries == 1
        assert len(observed) == 3


def test_case_G07_reserved_budget_and_action_cannot_reset_on_restart(tmp_path):
    with service(tmp_path, reads=2) as (books, b):
        ref = books.find().pages[0].ref
        books.expand(ref, (w(2),), "动作")
        saved = b.admission
        b.admission = replace(saved, reads=3)
        with pytest.raises(RightsError, match="changed_admission"):
            b.reopen().expand(ref, (w(3),), "试图重新授额")
        b.admission = saved
        b.ledger.revoke(b.grant)
        with pytest.raises(RightsError):
            books.find("付清", (ref,))
        assert len(b.calls) == 1


def test_case_G07_inflight_takeover_fences_late_result_once(tmp_path):
    from novel.library.read import Interrupted

    with service(tmp_path) as (books, b):
        fresh = b.reopen()
        initial = books.search

        def late(*args):
            with pytest.raises(Interrupted):
                fresh.current()
            with pytest.raises(RightsError, match="read_pending"):
                fresh.find()
            with pytest.raises(RightsError, match="inactive_owner"):
                fresh.takeover(lambda *_: False)
            fresh.takeover(lambda c, operation: len(operation) == 64)
            assert quotes(fresh.find()) == [TEXT[0]]
            return initial(*args)

        books.search = late
        with pytest.raises(RightsError, match="read_state_changed"):
            books.find()
        assert fresh.current().queries == 1 and len(b.calls) == 2
        assert (
            b.db.read(lambda c: c.execute("SELECT count(*) FROM library_reads").fetchone()[0]) == 1
        )


def test_case_G07_empty_initial_cannot_spend_an_expansion_without_any_candidate(tmp_path):
    with service(tmp_path) as (_, b):
        b.admission = replace(b.admission, queries=1)
        b.result = ()
        books = b.reopen()
        view = books.find()
        assert not view.pages and view.stopped and view.queries == 0
        assert books.current() == view
        assert b.reopen().find() == view and len(b.calls) == 1


def test_case_G07_story_disjoint_same_edition_reopen_and_requery_cap(tmp_path):
    with service(tmp_path, kind="完整过程") as (books, b):
        (primary,) = b.result

        def arc(n, process):
            return replace(
                primary, target=w(n), hit=w(n), quote=TEXT[n - 1], process=process, complete=True
            )

        b.result = (arc(1, 9), arc(2, 9), arc(3, 10))
        first = books.find()
        assert quotes(first) == [TEXT[0], TEXT[2]]
        assert first.pages[0].group == first.pages[1].group
        other = b.reopen()
        assert other.find() == first
        b.result = (arc(4, 10), arc(5, 11), arc(6, 12))
        assert quotes(other.find("付清")) == [TEXT[4]]
        assert quotes(b.reopen().current()) == [TEXT[0], TEXT[2], TEXT[4]]
        assert other.current().queries == 0 and other.current().expansions == 2
        b.ledger.revoke(b.grant)
        with pytest.raises(RightsError, match="permission_inactive"):
            b.reopen().current()


def test_case_G07_story_local_receipt_keeps_old_bytes_and_disallows_same_group(tmp_path):
    with service(tmp_path, kind="完整过程") as (books, b):
        first = books.find()
        saved = b.db.read(lambda c: c.execute("SELECT result FROM library_reads").fetchone()[0])
        assert '"process"' not in saved
        assert b.reopen().find() == first
        (initial,) = b.result
        b.result = (replace(initial, process=3, complete=True, hit=w(4), target=w(4)),)
        assert not books.find("开口").pages
