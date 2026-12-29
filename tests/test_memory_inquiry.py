"""H02. A real locked prefix and dispatch path, scripted self-authored replies only."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import Phase, Scope
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.tools import budget
from novel.storage.commit import Committer
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_gateway_approval import GRANT, digest, encode
from tests.test_history_search import lock
from tests.test_inquiry import cfg as cfg
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
BOOK = "查证书"
WHO = Receiver("W02", "deepseek", "cn", 0, False, False)
ORIGINAL = "老方当面交还了原件。"
COPY = "阿柳只拿走副本。"
LAST = "次日又把副本还回来了。"


class Fixed:
    def __init__(self, runtime):
        self.runtime = runtime
        self.sent = []
        self.expected = []

    def __call__(self, data, *, fingerprint, verified):
        assert verified and digest(data) == fingerprint
        raw = json.loads(data)
        assert raw["locator"]["card"] == "W02"
        self.sent.append(raw)
        return (
            encode(
                dict(
                    id="synthetic",
                    model="deepseek-flash",
                    usage={"prompt_tokens": 75, "completion_tokens": 32},
                    choices=[
                        dict(
                            message={
                                "role": "assistant",
                                "content": encode(self.expected.pop(0)).decode(),
                            },
                            finish_reason="stop",
                        )
                    ],
                )
            ),
        )


@pytest.fixture
def source(tmp_path, cfg, request):
    from novel.bootstrap.runtime import ReplayPorts, build_runtime
    from novel.memory import inquiry as i
    from novel.memory import search as h

    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    with Database(tmp_path / "local.db", subject=cfg.subject, book_id=BOOK) as db:
        co = Committer(db, rt)
        req = Request(BOOK, "run", 1, "accept", Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0), {})
        from novel.core.material import RecordRef
        from novel.storage.commit import Change

        co.accept(
            req,
            reserved_book=BOOK,
            write=lambda c, v: Change(
                replace(v, snapshot_id="s1", instruction=1, commission=1, permission=1, service=1),
                (RecordRef(BOOK, "委托", 1, 1),),
            ),
        )
        store = LocalMaterialStore(tmp_path / "files", BOOK)
        snap = lock(co, store, 1, "\n".join((ORIGINAL, COPY, LAST)))
        writer = getattr(request, "param", None) == "writer"
        role = "P08" if writer else "P07"

        def bind(c):
            graph.create(c, BOOK, "series", snap.snapshot_id)
            items = [
                graph.Task(k, "plan", snap.snapshot_id, "渡口", role, chapter=2) for k in (11, 12)
            ]
            if writer:
                items.extend(
                    graph.Task(k, "check", snap.snapshot_id, "渡口", label, chapter=2)
                    for k, label in ((71, "W01"), (72, "W04"), (73, "W01"))
                )
            graph.add(c, BOOK, "series", tuple(items))

        db.write(bind)

        def auth(c, row):
            if writer:
                return h.View(
                    snap,
                    row["task_id"],
                    role,
                    1,
                    1,
                    day=3,
                    allowed=(h.Visible((1, 1), 1, 1),),
                    address="老方",
                )
            return h.View(snap, row["task_id"], role, 1, None)

        search = h.Search(db, store, auth)
        replay = Fixed(rt)
        gw = replay_gateway(cfg, LeaseService(db, rt), Authority(lambda *_: GRANT), replay=replay)

        def topic(n, word, **kw):
            return i.Topic(n, "交付的是什么？", "核对" + word, h.Query(word), anchors=(word,), **kw)

        yield i.Inquiry(gw, search, WHO), replay, topic
        search.close()


def batch(*items, action="结束判定"):
    return dict(操作=action, 条目=list(items))


def more(n, word):
    return dict(
        题号=n,
        决定="继续查本书",
        已证内容="",
        引句位置=[],
        缺口="未核实",
        影响="无变化",
        请求=dict(
            操作="查本书", 对象="文书", 问题="谁交付", 用途="交接", 已有线索="柜台", 新线索=word
        ),
    )


def ok(n, m, p, text, impact="仅补证据"):
    return dict(
        题号=n,
        决定="依据充分",
        已证内容="当面交付",
        引句位置=[dict(材料编号=f"Q{n}M{m}", 段号=p, 引句=text)],
        缺口="",
        影响=impact,
        可用结论=text,
        支持范围="仅此事",
    )


def unresolved(n, alternate=""):
    return dict(
        题号=n,
        决定="保留未知",
        已证内容="",
        引句位置=[],
        缺口="未核实",
        影响="无变化",
        可行替代=alternate,
        被卡前提="" if alternate else "交付未核",
    )


def left(service, parent=11):
    return service.db.read(lambda c: budget(c, BOOK, parent, "查本书")[1])


@pytest.mark.parametrize("interrupt", [None, "inquiry_open", "dispatch", "inquiry_read"])
def test_case_H02_reversed_batch_restart_and_reapproval(source, interrupt):
    svc, replay, t = source
    topics = (t(4, "原件"), t(9, "副本"))
    replay.expected = [
        batch(more(9, "副本"), more(4, "原件"), action="查本书"),
        batch(ok(9, 1, 2, COPY), ok(4, 1, 1, ORIGINAL)),
    ]
    if interrupt:
        clock = replay.runtime.clock

        def pause(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == interrupt:
                raise InterruptedError

        clock.pause = pause
        with pytest.raises(InterruptedError):
            svc.run(11, "决定甲", topics)
        clock.pause = lambda _: None
        clock.seconds += 100
    result = svc.run(11, "决定甲", topics)
    assert result.action == "reapprove"
    assert [a.number for a in result.answers] == [4, 9]
    assert [a.citations[0].quote for a in result.answers] == [ORIGINAL, COPY]
    assert len(replay.sent) == 2 and left(svc) == left(svc, 12) == 1
    assert svc.run(11, "决定甲", topics) == result and len(replay.sent) == 2
    with pytest.raises(ValueError):
        svc.run(11, "决定甲", (topics[0],))


@pytest.mark.parametrize("wrong", ["号", "段", "句", "同批异类"])
def test_case_H02_reject_misbound_evidence_and_tools(source, wrong):
    svc, replay, t = source
    q = t(4, "原件")
    entry = ok(4, 1, 1, ORIGINAL)
    if wrong == "同批异类":
        replay.expected = [batch(more(4, "原件"), action="回读原段")]
    else:
        if wrong == "号":
            entry["题号"] = 9
        if wrong == "段":
            entry["引句位置"][0]["段号"] = 2
        if wrong == "句":
            entry["引句位置"][0]["引句"] = COPY
        replay.expected = [batch(more(4, "原件"), action="查本书"), batch(entry)]
    with pytest.raises(DispatchError):
        svc.run(11, "拒收", (q,))
    assert left(svc) == (2 if wrong == "同批异类" else 1)


def test_case_H02_no_gain_stops_and_chapter_quota_does_not_reset(source):
    svc, replay, t = source
    replay.expected = [batch(more(2, s), action="查本书") for s in ("原件", "当面")]
    result = svc.run(11, "重复", (t(2, "原件"),))
    assert result.action == "proceed" and result.answers[0].decision == "保留未知"
    assert left(svc, 12) == 0 and len(replay.sent) == 2
    replay.expected = [batch(unresolved(7))]
    assert svc.run(12, "另场", (t(7, "副本"),)).answers[0].decision == "保留未知"
    assert not replay.sent[-1]["context"]["tools"]


def test_case_H02_hard_cover_once_then_replan_or_hold(source):
    svc, replay, t = source
    q = t(2, "原件", hard=True, coverage=((1, 1, 3),))
    replay.expected = [batch(unresolved(2)), batch(ok(2, 1, 1, ORIGINAL, "改变前提"))]
    result = svc.run(11, "硬疑点", (q,))
    assert result.action == "replan" and left(svc) == 2
    assert all(text in replay.sent[-1]["body"] for text in (ORIGINAL, COPY, LAST))
    assert not replay.sent[-1]["context"]["tools"]
    replay.expected = [batch(unresolved(2)), batch(unresolved(2))]
    assert svc.run(12, "仍缺", (q,)).action == "hold"
    assert svc.db.read(lambda c: graph.current(c, BOOK, 12))["state"] == "blocked"


def test_case_H02_expands_only_selected_material_as_second_round(source):
    svc, replay, t = source
    q = t(2, "原件")
    second = more(2, "原件")
    second["请求"] = dict(
        操作="回读原段", 材料编号="Q2M1", 起段偏移=0, 止段偏移=1, 疑点="经手人是谁"
    )
    replay.expected = [
        batch(more(2, "原件"), action="查本书"),
        batch(second, action="回读原段"),
        batch(ok(2, 1, 1, ORIGINAL)),
    ]
    result = svc.run(11, "扩读", (q,))
    assert result.action == "reapprove" and left(svc) == 0
    assert all(s in replay.sent[-1]["body"] for s in (ORIGINAL, COPY))
    assert LAST not in replay.sent[-1]["body"]


def test_case_H02_denies_out_of_order_basis_and_changed_views(source):
    svc, replay, t = source
    actual = svc.search.authority
    hit = svc.search.ask(11, t(2, "原件").query).hits[0]
    wrong = replace(hit, scope="0" * 64)
    with pytest.raises(ValueError):
        svc.run(11, "错视图", (t(2, "原件", known=(wrong,)),))
    assert not replay.sent
    replay.expected = [batch(ok(2, 1, 1, ORIGINAL))]
    assert svc.run(11, "原权限", (t(2, "原件", known=(hit,)),)).action == "reapprove"
    svc.search.authority = lambda c, r: replace(actual(c, r), allowed=())
    with pytest.raises(ValueError):
        svc.run(11, "原权限", (t(2, "原件", known=(hit,)),))
    assert len(replay.sent) == 1


def test_case_H02_empty_is_unknown_and_cannot_certify_partial_cover(source):
    svc, replay, t = source
    actual = svc.search.authority
    svc.search.authority = lambda c, r: replace(actual(c, r), allowed=())
    q = t(2, "原件", hard=True, coverage=((1, 1, 3),))
    replay.expected = [batch(more(2, "原件"), action="查本书"), batch(unresolved(2))]
    result = svc.run(11, "空视角", (q,))
    assert result.action == "hold" and result.answers[0].decision == "保留未知"
    assert left(svc) == 1 and len(replay.sent) == 2 and ORIGINAL not in replay.sent[-1]["body"]
    assert "未找到" in replay.sent[-1]["body"]


def test_case_H02_repeated_clue_does_not_suppress_new_question(source):
    svc, replay, t = source
    replay.expected = [
        batch(more(2, "原件"), more(6, "原件"), action="查本书"),
        batch(more(2, "原件"), more(6, "副本"), action="查本书"),
        batch(ok(6, 2, 2, COPY)),
    ]
    result = svc.run(11, "分题", (t(2, "原件"), replace(t(6, "副本"), query=t(6, "文书").query)))
    assert [a.decision for a in result.answers] == ["保留未知", "依据充分"]
    assert left(svc) == 0 and len(replay.sent) == 3


def test_case_H02_hard_after_duplicate_lookup_demands_whole_window(source):
    svc, replay, t = source
    q = t(2, "原件", hard=True, coverage=((1, 1, 3),))
    replay.expected = [batch(more(2, s), action="查本书") for s in ("原件", "当面")] + [
        batch(ok(2, 1, 1, ORIGINAL))
    ]
    result = svc.run(11, "两轮后完整", (q,))
    assert result.action == "reapprove" and left(svc) == 0
    assert all(s in replay.sent[-1]["body"] for s in (ORIGINAL, COPY, LAST))
    assert svc.run(11, "两轮后完整", (q,)) == result and len(replay.sent) == 3


def test_case_H02_planner_readings_cannot_enter_writer_context(source):
    from novel.gateway.dispatch import Job
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey

    svc, replay, t = source
    replay.expected = [batch(more(4, "原件"), action="查本书"), batch(ok(4, 1, 1, ORIGINAL))]
    result = svc.run(11, "规划引用", (t(4, "原件"),))
    req = Request(BOOK, "series", 13, "写作", svc.gateway.committer.current(), {})
    job = Job(
        req,
        ReplySchema(RoundKey("W04")),
        (),
        Receiver("W04", "deepseek", "cn", 0, False, False),
        "writer",
        "老方",
        1,
        3,
        chapter=2,
    )
    with pytest.raises(ValueError, match="wrong_handoff"):
        result.for_writer(job)


def test_case_H02_same_clue_stops_without_spending_and_failure_is_not_empty(source, monkeypatch):
    svc, replay, t = source
    replay.expected = [batch(more(2, "原件"), action="查本书") for _ in range(2)]
    lookup = svc.search.ask
    from novel.core.material import Status
    from novel.memory.search import Result

    monkeypatch.setattr(svc.search, "ask", lambda *_: Result(Status.TIMEOUT))
    with pytest.raises(TimeoutError):
        svc.run(11, "暂缓", (t(2, "原件"),))
    assert left(svc) == 1 and len(replay.sent) == 1
    monkeypatch.setattr(svc.search, "ask", lookup)
    response = svc.run(11, "暂缓", (t(2, "原件"),))
    assert response.answers[0].decision == "保留未知" and left(svc) == 1 and len(replay.sent) == 2


@pytest.mark.parametrize("source", ["writer"], indirect=True)
def test_case_H02_writer_target_rechecked_after_retrieval(source):
    from novel.gateway.dispatch import Job
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey

    svc, replay, t = source
    replay.expected = [batch(more(4, "原件"), action="查本书"), batch(ok(4, 1, 1, ORIGINAL))]
    result = svc.run(11, "前提", (t(4, "原件"),))
    req = Request(BOOK, "series", 72, "执笔", svc.gateway.committer.current(), {})
    job = Job(
        req,
        ReplySchema(RoundKey("W04")),
        (),
        Receiver("W04", "deepseek", "cn", 0, False, False),
        "writer",
        "老方",
        1,
        3,
        chapter=2,
    )
    assert [b.text for b in result.for_writer(job).blocks] == [ORIGINAL]
    for mismatched in (
        replace(job, viewpoint="阿柳"),
        replace(job, moment=4),
        replace(job, chapter=3),
    ):
        with pytest.raises(ValueError, match="wrong_handoff"):
            result.for_writer(mismatched)
    svc.search.authority = lambda *_: None
    with pytest.raises(ValueError, match="wrong_handoff"):
        result.for_writer(job)


def test_case_H02_dual_w02_supplement_refers_to_real_evidence_despite_literal_distraction(source):
    from tests.test_history_ranking import Counted

    class Handover(Counted):
        def encode(self, texts):
            self.called.extend(texts)
            return tuple((1.0, 0.0) if "归还" in t or "交还" in t else (0.0, 1.0) for t in texts)

    service, replay, topic = source
    worker = Handover()
    service.search.encoder = worker
    question = replace(topic(2, "正本归还"), anchors=("原件",))
    assert not question.query.semantic
    replay.expected = [batch(more(2, "副本"), action="查本书"), batch(ok(2, 1, 1, ORIGINAL))]
    result = service.run(11, "辨别原件", (question,))
    assert result.action == "reapprove" and result.answers[0].citations[0].quote == ORIGINAL
    assert "正本归还" in worker.called[0] and "副本" in worker.called[0]
    assert ORIGINAL not in replay.sent[0]["body"] and ORIGINAL in replay.sent[1]["body"]
    assert COPY in replay.sent[1]["body"]
