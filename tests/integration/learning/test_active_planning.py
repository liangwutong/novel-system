"""G15. An authorized scene reaches the volume planner; P07 reopens the chosen story."""

import json
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.database import book_database
from novel.core.rights import Action, Selection, Use
from novel.core.runtime import Phase
from novel.learning.question import Permit
from novel.memory.replay import Replay
from novel.planning import chapter, volume
from novel.planning.comparison import Comparison
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from novel.writing.examples import Access
from ops import story_baseline as road
from ops import story_chapter as drafting
from ops import story_planning as planning
from tests import test_library_checks as checks
from tests import test_planning_chapter as scene
from tests import test_planning_volume as opening
from tests import test_review_flow as flow
from tests.continuation_fixtures import action, line
from tests.test_active_intake import commission as commission
from tests.test_active_story_planning import observed_entry as observed_entry
from tests.test_active_story_planning import staged as staged
from tests.test_alternatives import ballot
from tests.test_gateway_approval import ALLOW

from .collection import collection, issue
from .replay import Script
from .test_active_chapter import _selection

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("staged", ["volume_study"], indirect=True)
def test_case_G15_active_planning_alternate_to_chapter(
    staged, tmp_path, monkeypatch, observed_entry
):
    cfg, book, store, meter, tape, calls, queue, main = staged
    rt = tape.runtime
    monkeypatch.setattr(checks, "load_config", lambda *a, **kw: cfg)
    # After a local dependency is clarified, both the optional example and the
    # resumed ballot must bind the reviewed proposal, never the blocked draft.
    second = main["近期行动"][1]["有序行动"][0]
    second["前提"] = [[dict(引用="结果:查验1:1", 条件="无")]]
    initial_draft = deepcopy(main)
    condition = "查清1号船"
    initial_draft["近期行动"][1]["有序行动"][0]["前提"][0][0]["条件"] = condition
    alternate = deepcopy(main)
    first = main["近期行动"][0]["有序行动"][0]["行动"]["描述"]
    chosen = "沈禾叫船夫停桨，亲手翻检1号船的名册。"
    decision = alternate["近期行动"][0]["有序行动"][0]
    decision["行动"]["描述"] = chosen
    decision["可改范围"]["可变处"] = "停桨后的查验手法"
    alternate["本卷问题与各方选择"]["各方"][0].update(选择="拦船核名", 代价="全船滞留半日")

    def pick(text):
        # Choose the concrete decision, regardless of its anonymous position.
        assert "匿名双案" in text and "全船滞留半日" in text
        # JSON keys are serialized in Unicode order. Never use display position as the label.
        pair, _ = json.JSONDecoder().raw_decode(text.split("【匿名双案】", 1)[1].strip())
        a, b = (pair[k]["决定"][0] for k in ("甲", "乙"))
        assert {a, b} == {chosen, first}
        return ballot(a, b, "甲" if a == chosen else "乙")

    with ExitStack() as stack:
        initial = stack.enter_context(book_database(cfg, book))
        bootstrap = Script(cfg, LeaseService(initial, rt))
        books = stack.enter_context(collection(tmp_path, bootstrap.gateway(), indices=(4,)))
        env = books.checks
        (source,) = env.sources
        version = source.ref.version
        original = books.originals[version][2]
        use = Use(
            cfg.subject,
            book,
            "planning",
            Action.EXAMPLE,
            replace(road.RECEIVER, role="P03"),
            replace(road.RECEIVER, role="W01"),
        )
        grant = issue(
            stack,
            (env.builder, env.publisher, env.library),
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
        reopened = False

        def select(raw):
            assert not reopened, "已采纳卷案不应重新选例"
            if not supplied:
                supplied[raw] = _selection(stack, tmp_path, cfg, books, raw, meter, tape)
                tape.expect("W01", "main", {"条目": [ALLOW]}, original)
                tape.expect("P03", "alternate", alternate, original, "开篇或交接")
                tape.expect("P02", "volume", opening.review(alternate), chosen, "须亲手")
                tape.expect("P09", "main", pick, first, chosen)
            return supplied[raw]

        study = planning.PlanStudy(
            reader,
            comparison,
            lambda _: permit,
            select,
            lambda ref: Access(grant, source.selection.grant) if ref.version == version else None,
        )

        def run(db, stage, **options):
            service = LeaseService(db, rt)
            current = road._source(service, store, single=True, serial=True)
            return planning.resume(
                cfg,
                meter,
                service,
                store,
                current,
                stage,
                send=True,
                permit=None,
                replay=tape,
                **options,
            )

        rt.clock.seconds += 65
        tape.expect("P03", "main", initial_draft, "开篇或交接")
        tape.expect("P03", "replan", main, "逐条判断", "结果:查验1:1")
        tape.expect(
            "L04",
            "main",
            dict(
                决定="请求范例",
                眼前写法="徒弟劝师父别跟公司拧，师父怎样用一个动作避开回答？",
                关系与处境="师娘住院等着钱，徒弟催促师父，师父手里拿着饭盒。",
                需读范围=dict(起="徒弟劝解", 止="师父避答", 粒度="场景"),
                回避条件="无",
            ),
            "开卷",
        )
        tape.expect("W01", "main", {"条目": [ALLOW]}, "本地作品学习服务")
        audit = opening.review(main)
        audit["核对项"][2]["必要前提"] = [condition]
        tape.expect("P02", "volume", audit, first, "原条件", condition)

        def paused(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == "alternate_open":
                raise InterruptedError("paused_before_approval")

        with monkeypatch.context() as fault:
            fault.setattr(rt.clock, "pause", paused)
            with pytest.raises(InterruptedError, match="paused_before_approval"):
                run(initial, "D10", study=study)
        assert len(supplied) == 1
        mark = len(calls)
        with monkeypatch.context() as missing:
            missing.setattr("ops.plan_study.events", lambda db: ())
            with pytest.raises(PermissionError, match="missing_selection"):
                run(initial, "D10", study=study)
        assert len(calls) == mark

        def lost(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == "adopt_volume":
                raise InterruptedError("lost_volume_ack")

        with monkeypatch.context() as fault:
            fault.setattr(rt.clock, "pause", lost)
            with pytest.raises(InterruptedError, match="lost_volume_ack"):
                run(initial, "D10", study=study)
        assert not queue and len(supplied) == 1
        assert sum(key == ("P03", "replan") for key, _ in tape.messages) == 1
        reopened = True
        initial.close()

        with book_database(cfg, book) as db:
            count = len(calls)
            assert run(db, "D10", study=study)["stage"] == "D10"
            assert not queue and len(calls) == count
            adopted = db.read(lambda c: volume.results(c, graph.head(c, book)))
            assert adopted.proposal.model_dump() == alternate
            (link,) = db.read(
                lambda c: c.execute(
                    """SELECT u.packet,u.adoption,m.version,m.example,m.comparison,a.version AS graph
                    FROM learning_uses u JOIN learning_materials m USING(book_id,packet)
                    JOIN alternative_rounds a USING(book_id,packet,task_id)
                    JOIN task_calls t ON t.book_id=u.book_id AND t.task_id=u.task_id
                      AND t.attempt=u.attempt AND t.input_sha256=u.packet
                    WHERE u.book_id=? AND t.state='complete'""",
                    (book,),
                ).fetchall()
            )
            assert calls.count(link["packet"]) == 1 and link["graph"] == adopted.graph.version
            assert link["version"] == version and link["example"] == grant.fingerprint
            assert link["comparison"] == source.selection.grant.fingerprint
            assert json.loads(link["adoption"])["basis"]["category"] == "择案"

            rt.clock.seconds += 65
            with pytest.raises(PermissionError, match="missing_study_comparison"):
                run(db, "D12")
            missing = Comparison(store, env.checks, (), background=env.background)
            with pytest.raises(PermissionError, match="missing_study_comparison"):
                run(db, "D12", comparison=missing)
            assert len(calls) == count
            plan = scene.proposal((alternate,))
            tape.expect("P07", "main", plan, chosen, "全船滞留半日", "查清1号船", "须亲手")
            tape.expect("P02", "chapter", scene.report(plan), chosen)
            status = run(db, "D12", comparison=comparison)
            assert not queue and status["stage"] == "D12" and status["next_role"] == "P08"
            chapter_plan = db.read(lambda c: chapter.results(c, graph.head(c, book)))
            assert chapter_plan.proposal.model_dump() == plan

            # No writer example grant. Only the adopted book-side choice crosses that boundary.
            rt.clock.seconds += 65
            body = line(1).replace("沈禾翻开", "沈禾叫船夫停桨，翻开")
            tape.expect(
                "P08",
                "main",
                dict(
                    给主笔的任务="从沈禾持有原账册写起，叫船夫停桨，让他在许川面前亲手查验名册，查清1号船，写到目送渡船。"
                ),
                "停桨后的查验手法",
            )
            tape.expect("W01", "main", {"条目": [ALLOW]})
            tape.expect("W04", "main", body, "叫船夫停桨", "查清1号船")
            row = action(body, "沈禾", "原账册", "查验", "已查清", "查清1号船")
            row["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
            tape.expect("V01", "main", flow.pickup.answer(row))
            tape.expect("V02", "compare", None)
            service = LeaseService(db, rt)
            current = road._source(service, store, single=True, serial=True)
            count = len(calls)
            with pytest.raises(PermissionError, match="missing_study_comparison"):
                drafting.resume(
                    cfg, meter, service, store, current, 1, send=True, permit=None, replay=tape
                )
            assert len(calls) == count
            final = drafting.resume(
                cfg,
                meter,
                service,
                store,
                current,
                1,
                send=True,
                permit=None,
                replay=tape,
                comparison=comparison,
            )
            assert final["locked"] == 1 and not queue and observed_entry
            locked = Replay(service, store).resume().frames[0]
            assert locked.version.text.sha256 == sha256(body.encode()).hexdigest()

        recipients = [k for k, text in tape.messages if k[0] != "L05" and original in text]
        assert recipients == [("W01", "main"), ("P03", "alternate")]
        for (card, mode), text in tape.messages:
            if card in {"P02", "P09", "P07"}:
                assert all(s not in text for s in ("陈师傅", "不得借用人物与物件", "徒弟劝师父"))
            if (card, mode) == ("P03", "alternate") or card == "P07":
                assert first not in text
