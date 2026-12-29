"""G15. Read an authorized scene, then continue with comparison rights alone."""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.database import book_database
from novel.core.rights import Action, RightsError, Selection, Use
from novel.core.runtime import Phase
from novel.learning.question import Permit
from novel.library.read import Admission
from novel.memory.replay import Replay
from novel.planning.comparison import Comparison
from novel.workflow.lease import LeaseService
from novel.writing.examples import Access
from ops import story_baseline as road
from ops import story_chapter as chapter
from ops.learning_path import writer_selector
from ops.library import database, formal, sandbox
from tests import test_library_checks as checks
from tests import test_review_flow as flow
from tests.continuation_fixtures import action, line
from tests.test_active_intake import commission as commission
from tests.test_active_story_planning import observed_entry as observed_entry
from tests.test_active_story_planning import staged as staged
from tests.test_gateway_approval import ALLOW
from tests.test_library_rights import NOW
from tests.test_story_draft import enqueue_successor

from .collection import collection, issue
from .reading import plan
from .replay import Script

pytestmark = pytest.mark.offline


def _selection(stack, path, cfg, books, raw, meter, tape):
    query = json.loads(raw)
    assert "沈禾" not in raw.decode()
    ident = sha256(raw).hexdigest()
    anonymous = query["匿名请求号"]
    tape.alias = alias = "learning_" + anonymous
    stores = stack.enter_context(sandbox(cfg.subject, alias, lambda: NOW))
    engine = books.access(ident, anonymous, query["用途凭证"])
    allowed = engine.access(ident)
    # The planner exercises a single work. The writer compares two genres.
    admission = Admission(allowed, 2, 3)
    prepared = {
        s.selection.grant.catalog: books.versions[s.selection.grant.catalog].prepared
        for s in allowed.sources
    }

    @contextmanager
    def query_store(scope, project, now):
        assert scope == cfg.library and project in (alias, allowed.use.project)
        yield stores[2] if project == alias else engine.index.library, database

    patch = stack.enter_context(pytest.MonkeyPatch.context())
    patch.setattr(formal, "query", query_store)
    pick = replace(road.RECEIVER, role="L05")
    use = Use(cfg.subject, alias, "summary", Action.DISPLAY, pick)
    choices = []
    for version in prepared:
        source = books.versions[version]
        grant = issue(stack, stores, source, use, extra=((Action.PROVIDER_RETENTION, pick),))
        choices.append(Selection(grant, source.selection.bounds))

    def open_selector():
        return writer_selector(
            cfg,
            meter,
            scope=cfg.library,
            prepared=prepared,
            lexicon=engine.index.lexicon,
            access=lambda q: admission if q == ident else None,
            display=lambda q, target: tuple(choices) if (q, target) == (ident, use) else (),
            replay=tape,
            probe=True,
        )

    # Reopen from the anonymous DB with no prior reader or in-memory shortlist.
    with open_selector() as select:
        selector = select(raw)
        first = selector.reads.find()
        pages = {books.versions[p.ref.version].prepared.manifest.work_id: p for p in first.pages}
        assert len(pages) == len(prepared)
        count = len(tape.runtime.clock.arrivals)
        with pytest.raises(RightsError, match="unapproved_question"):
            select(raw.replace("徒弟".encode(), "学生".encode()))
        assert len(tape.runtime.clock.arrivals) == count
    select = stack.enter_context(open_selector())
    selector = select(raw)
    assert selector is select(raw)
    assert selector.reads.current() == first
    plan(tape, books, pages, dual=False, short=True)
    return selector


@pytest.mark.parametrize("staged", ["study"], indirect=True)
def test_case_G15_active_writer_reads_and_locks(staged, observed_entry, tmp_path, monkeypatch):
    cfg, book, store, meter, tape, calls, queue = staged
    rt = tape.runtime
    monkeypatch.setattr(checks, "load_config", lambda *a, **kw: cfg)
    with ExitStack() as stack:
        initial = stack.enter_context(book_database(cfg, book))
        bootstrap = Script(cfg, LeaseService(initial, rt))
        books = stack.enter_context(collection(tmp_path, bootstrap.gateway(), indices=(3, 4)))
        env = books.checks
        source = env.sources[-1]
        version = source.ref.version
        original = books.originals[version][2]
        use = Use(
            cfg.subject,
            book,
            "writer",
            Action.EXAMPLE,
            replace(road.RECEIVER, role="W04"),
            replace(road.RECEIVER, role="W01"),
        )
        # These synthetic works alone may be used with the configured recipient policies.
        adapters = env.builder, env.publisher, env.library
        incomplete = issue(
            stack, adapters, source, use, extra=((Action.PROVIDER_RETENTION, use.receiver),)
        )
        with pytest.raises(RightsError, match="external_retention"):
            env.library.reader(
                use, (Selection(incomplete, source.selection.bounds),), subranges=True
            )
        grant = issue(
            stack,
            adapters,
            source,
            use,
            extra=tuple((Action.PROVIDER_RETENTION, w) for w in (use.receiver, use.reviewer)),
        )
        reader = env.library.reader(
            use, (Selection(grant, source.selection.bounds),), subranges=True
        )
        comparison = Comparison(store, env.checks, (source,), background=env.background)
        permit = Permit("9" * 64, 2, 3)
        supplied = {}

        def select(raw):
            if not supplied:
                supplied[raw] = _selection(stack, tmp_path, cfg, books, raw, meter, tape)
                sources = supplied[raw].reads.permit.sources
                assert len(sources) == 2
                assert {s.genres for s in sources} == {("市井",), ("都市",)}
                tape.expect("W01", "main", {"条目": [ALLOW]}, original)
                tape.expect("W04", "main", line(1), original, "查清1号船")
                row = action(line(1), "沈禾", "原账册", "查验", "已查清", "查清1号船")
                row["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
                tape.expect("V01", "main", flow.pickup.answer(row))
                tape.expect("V02", "compare", None)
            return supplied[raw]

        study = chapter.WriterStudy(
            reader,
            comparison,
            lambda _: permit,
            select,
            lambda ref: Access(grant, source.selection.grant) if ref.version == version else None,
        )

        def run(study, db=initial, number=1, *, comparison=None):
            svc = LeaseService(db, rt)
            current = road._source(svc, store, single=True, serial=True)
            return chapter.resume(
                cfg,
                meter,
                svc,
                store,
                current,
                number,
                send=True,
                permit=None,
                replay=tape,
                study=study,
                comparison=comparison,
            )

        rt.clock.seconds += 65
        n = len(calls)
        with pytest.raises(PermissionError, match="wrong_study_book"):
            run(replace(study, reader=replace(reader, project="另一书")))
        assert len(calls) == n
        tape.expect(
            "P08",
            "main",
            dict(
                给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。采用白描语体。"
            ),
        )
        tape.expect(
            "L04",
            "main",
            dict(
                决定="请求范例",
                眼前写法="徒弟说师娘住院等着钱，别跟公司拧。",
                关系与处境="徒弟劝师父让步，师父递给他饭盒。",
                需读范围=dict(起="徒弟劝解", 止="师父避答", 粒度="场景"),
                回避条件="无",
            ),
            "白描语体",
        )
        tape.expect("W01", "main", {"条目": [ALLOW]}, "本地作品学习服务")

        def lost(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == "candidate_handoff":
                raise InterruptedError("lost_draft_ack")

        with monkeypatch.context() as fault:
            fault.setattr(rt.clock, "pause", lost)
            with pytest.raises(InterruptedError, match="lost_draft_ack"):
                run(study)
        assert len(supplied) == 1 and queue[0][0] == ("V01", "main")
        assert not Replay(LeaseService(initial, rt), store).resume().frames

        # No cached package or selector may be needed to restore C08 after handoff.
        initial.close()
        renewed = replace(study, selector=lambda raw: pytest.fail("reselected"))
        with book_database(cfg, book) as db:
            result = run(renewed, db)
            assert result["locked"] == 1 and not queue
            state = Replay(LeaseService(db, rt), store).resume()
            assert state.frames[0].version.text.sha256 == sha256(line(1).encode()).hexdigest()
            linked = db.read(
                lambda c: c.execute(
                    """SELECT u.packet,m.version,m.example,m.comparison FROM learning_uses u
                JOIN learning_materials m USING(book_id,packet)
                JOIN task_calls t USING(book_id,task_id,attempt)
                WHERE u.book_id=? AND t.input_sha256=u.packet AND t.state='complete'""",
                    (book,),
                ).fetchall()
            )
            (actual,) = linked
            assert calls.count(actual["packet"]) == 1
            assert actual["version"] == version and actual["example"] == grant.fingerprint
            assert actual["comparison"] == source.selection.grant.fingerprint
            n = len(calls)
            assert run(renewed, db) == result and len(calls) == n
            # A writer-only example must keep its C08 source even without any H06 adoption.
            missing = Comparison(store, env.checks, (), background=env.background)
            changed_stamp = replace(source, ref=replace(source.ref, stamp="e" * 64))
            reissued = replace(source.prepared.edition, batch="其他批次")
            changed_batch = replace(source, prepared=replace(source.prepared, edition=reissued))
            with monkeypatch.context() as no_dispatch:
                no_dispatch.setattr(
                    chapter, "assemble", lambda *a, **kw: pytest.fail("lost_writer_source")
                )
                with pytest.raises(PermissionError, match="missing_study_comparison"):
                    run(None, db, 2, comparison=missing)
                with pytest.raises(PermissionError, match="missing_study_comparison"):
                    run(None, db, 2)
                for invalid in (changed_stamp, changed_batch):
                    wrong = Comparison(store, env.checks, (invalid,), background=env.background)
                    with pytest.raises(PermissionError, match="missing_study_comparison"):
                        run(None, db, 2, comparison=wrong)
            assert len(calls) == n

        # Reopen without an EXAMPLE reader. Later W04 calls cannot reuse the first disclosure.
        for number in (2, 3):
            with book_database(cfg, book) as db:
                rt.clock.seconds += 65
                svc = LeaseService(db, rt)
                prior = state.frames
                opening = (None, (None, (cfg, svc, store, None), None, tape.opened), None, None)
                enqueue_successor(tape, opening, prior[-1], number)
                assert run(None, db, number, comparison=comparison)["locked"] == number
                assert not queue and calls.count(actual["packet"]) == 1
                state = Replay(svc, store).resume()
                assert state.frames[:-1] == prior
                assert (
                    state.frames[-1].version.text.sha256
                    == sha256(line(number).encode()).hexdigest()
                )
                assert {
                    (v, b, stamp) for v, b, _, stamp in state.frames[-1].request.payload["sources"]
                } == {(version, source.prepared.edition.batch, source.ref.stamp)}
                assert (
                    db.read(
                        lambda c: c.execute(
                            "SELECT count(*) FROM learning_uses WHERE book_id=?", (book,)
                        ).fetchone()[0]
                    )
                    == 1
                )
