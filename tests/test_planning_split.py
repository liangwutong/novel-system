"""H09. Controlled B03 → P04 decisions, real H02, T05 and U06 graph."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.runtime import Phase
from novel.gateway.tools import budget
from novel.workflow import graph
from tests.test_gateway_approval import digest, encode
from tests.test_memory_inquiry import BOOK, ORIGINAL, batch, ok
from tests.test_memory_inquiry import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg(tmp_path):
    from tests.test_gateway_approval import URLS

    base, conf = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["summary","planning"]')
    return load_config(conf, base=base, environ={})


class Reply:
    def __init__(self, rt):
        self.runtime = rt
        self.frames = []
        self.calls = []

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        wire = json.loads(raw)
        card, reply = self.frames.pop(0)
        assert card == wire["locator"]["card"]
        self.calls.append(wire)
        return (
            encode(
                dict(
                    id="fixed",
                    model="deepseek-flash",
                    usage=dict(prompt_tokens=100, completion_tokens=30),
                    choices=[
                        dict(
                            message=dict(role="assistant", content=encode(reply).decode()),
                            finish_reason="stop",
                        )
                    ],
                )
            ),
        )


@pytest.fixture
def case(cfg, source):
    from novel.planning.split import Brief, Splitter

    inquiry, secondary, t = source
    service = inquiry.gateway.service
    replay = Reply(service.runtime)
    role = inquiry.search.authority
    inquiry.search.authority = lambda c, r: replace(role(c, r), role=r["acceptance"])
    topic = t(4, "原件")
    hit = inquiry.search.ask(11, topic.query).hits[0]
    brief = Brief(
        "归还决定",
        "两方怎样确认已归还",
        "选择可行交接",
        "归还双方认可",
        ("渡口", "码头"),
        topic=replace(topic, known=(hit,)),
        learning=True,
    )
    gateway = replay_gateway(cfg, service, inquiry.gateway.authority, replay=replay)
    return Splitter(gateway, inquiry), replay, brief, secondary


def apply():
    return dict(
        决定="申请子任务",
        事项="谁愿意作证",
        前提=["M1"],
        决定内容="谁出示原件",
        交付物="双方能执行的决定",
        可改范围=["渡口", "码头"],
        验收条件="不得改变交接事实",
    )


def design(n, *, scope="渡口", after=(), op="设计", optional=False):
    row = dict(
        局部序号=n,
        操作=op,
        问题=f"第{n}人为何在场",
        输入=["M1"],
        前置序号=list(after),
        交付物=f"第{n}人意向",
        核验条件="不得改变持有",
        影响范围=[scope],
        是否可跳过=optional,
    )
    if op == "设计":
        row.update(卡号="普通", 影响类型="普通")
    return row


def issue(*items):
    return [("B03", apply()), ("P04", dict(决定="拆分", 理由="双方须分别判断", 条目=list(items)))]


def direct(item):
    return [("B03", apply()), ("P04", dict(决定="直接设计", 理由="只需一方", 设计项=item))]


def graph_state(s):
    return s.db.read(
        lambda c: tuple(
            tuple(r)
            for r in c.execute(
                "SELECT task_id,parent,state,acceptance FROM tasks WHERE kind='specialty' ORDER BY task_id"
            )
        )
    )


def record(s, task):
    return s.db.read(lambda c: graph.current(c, BOOK, task))


@pytest.mark.parametrize("interrupt", [None, "split_open", "dispatch", "split_install"])
def test_case_H09_atomic_parallel_registration_and_replay(case, interrupt):
    s, replay, brief, _ = case
    replay.frames = issue(design(2, scope="码头"), design(1))
    if interrupt:
        clock = replay.runtime.clock

        def pause(e):
            if e.phase == Phase.AFTER_COMMIT and e.key.operation == interrupt:
                raise InterruptedError

        clock.pause = pause
        with pytest.raises(InterruptedError):
            s.run(11, "决定", brief)
        clock.pause = lambda _: None
        clock.seconds += 100
    plan = s.run(11, "决定", brief)
    assert plan.action == "拆分" and len(plan.nodes) == 2 and plan.merge
    assert [x.number for x in plan.nodes] == [1, 2]
    assert record(s, 11)["state"] == record(s, plan.merge)["state"] == "waiting"
    assert all(record(s, n.task)["state"] == "ready" for n in plan.nodes)
    assert s.db.read(lambda c: budget(c, BOOK, 11, "申请子任务")[1]) == 3
    assert s.run(11, "决定", brief) == plan and len(replay.calls) == 2
    assert replay.calls[1]["context"]["tools"] == []
    assert all("snapshot_id" not in c["body"] for c in replay.calls)
    assert all("S01" not in c["body"] for c in replay.calls[:1])


@pytest.mark.parametrize(
    "bad", ["cycle", "parent", "scope", "input", "learning", "ancestor", "same", "budget"]
)
def test_case_H09_invalid_batch_preserves_existing_specialties(case, bad):
    s, replay, b, _ = case
    original = design(1)
    other = design(2, scope="码头")
    rows = [original, other]
    if bad == "cycle":
        original["前置序号"] = [2]
        other["前置序号"] = [1]
    elif bad == "parent":
        other["前置序号"] = [11]
    elif bad == "scope":
        other["影响范围"] = ["全书"]
    elif bad == "input":
        original["输入"] = ["M99"]
    elif bad == "learning":
        rows[1] = design(2, scope="码头", op="学习", optional=True)
    elif bad == "ancestor":
        other["问题"] = b.question + "？"
    elif bad == "same":
        rows[1] = dict(original, 局部序号=2, 问题="仅仅换个称呼")
    elif bad == "budget":
        rows = [design(i) for i in range(1, 7)]
    replay.frames = issue(*rows)
    prior = graph_state(s)
    with pytest.raises(ValueError):
        s.run(11, "试排", b)
    assert graph_state(s) == prior and record(s, 11)["state"] == "ready"


def test_case_H09_only_fact_uses_inquiry_and_never_design(case):
    s, replay, b, w02 = case
    replay.frames = [
        ("B03", apply()),
        (
            "P04",
            dict(
                决定="补证",
                理由="缺原句",
                对象="原件",
                问题="是谁亲自交回",
                范围=["渡口"],
                用途="核验交接",
            ),
        ),
    ]
    w02.expected = [batch(ok(4, 1, 1, ORIGINAL))]
    result = s.run(11, "证据", b)
    assert result.action == "补证" and result.evidence.answers[0].citations[0].quote == ORIGINAL
    assert not graph_state(s) and len(w02.sent) == 1
    assert s.run(11, "证据", b) == result and len(w02.sent) == 1


def test_case_H09_direct_p05_cannot_repeat_parent_or_widen_read(case):
    s, replay, b, _ = case
    replay.frames = direct(design(1))
    plan = s.run(11, "首次", b)
    child = plan.nodes[0].task
    assert plan.merge is None and record(s, child)["acceptance"] == "P05"
    old = graph_state(s)
    with pytest.raises(ValueError):
        s.run(child, "改名", replace(b, question="换了称呼再问一次", editable=("渡口",)))
    assert graph_state(s) == old and len(replay.calls) == 2


def test_case_H09_no_tool_when_nothing_is_open(case):
    s, replay, b, _ = case
    result = s.run(11, "原岗", replace(b, editable=(), topic=None))
    assert result.action == "继续" and not replay.calls and not graph_state(s)


def test_case_H09_unreadable_extension_cannot_be_sent(case):
    from novel.memory.search import Visible

    s, replay, b, second = case
    search = s.inquiry.search
    base = search.authority
    search.authority = lambda c, r: replace(base(c, r), allowed=(Visible((1, 1), 1, 1),))
    hit = search.ask(11, b.topic.query).hits[0]
    topic = replace(b.topic, known=(hit,))
    replay.frames = [
        (
            "B03",
            dict(
                决定="回读原段",
                条目=[dict(材料编号="M1", 起段偏移=0, 止段偏移=1, 疑点="经手人", 用途="核对")],
            ),
        )
    ]
    with pytest.raises(ValueError, match="outside_scope"):
        s.run(11, "越界", replace(b, topic=topic))
    assert not second.sent and not graph_state(s)


def test_case_H09_child_cannot_gain_unbounded_parent_read(case):
    from novel.memory.search import Visible

    s, replay, b, _ = case
    base = s.inquiry.search.authority

    def narrower(c, r):
        v = base(c, r)
        return replace(v, allowed=(Visible((1, 1), 1, 1),)) if r["task_id"] == 11 else v

    s.inquiry.search.authority = narrower
    hit = s.inquiry.search.ask(11, b.topic.query).hits[0]
    replay.frames = direct(design(1))
    with pytest.raises(ValueError, match="wider_read"):
        s.run(11, "错授", replace(b, topic=replace(b.topic, known=(hit,))))
    assert not graph_state(s) and record(s, 11)["state"] == "ready"


def approve(s, child):
    def write(c):
        graph.claim(c, BOOK, child, s.gateway.service.runtime.clock.utc_now())
        graph.report(c, BOOK, child, "审妥")
        graph.approve(c, BOOK, child)

    s.db.write(write)


def test_case_H09_reuse_requires_identical_basis_and_no_double_creation(case):
    s, replay, b, _ = case
    replay.frames = direct(design(1))
    first = s.run(11, "首次", b).nodes[0].task
    approve(s, first)
    replay.frames = [
        ("B03", apply()),
        ("P04", dict(决定="复用", 理由="同一时点原证仍在", 成果号="R1")),
    ]
    assert s.run(11, "复核", b).reused == first
    replay.frames = [("B03", apply()), ("P04", dict(决定="复用", 理由="试图套用原案", 成果号="R1"))]
    with pytest.raises(ValueError, match="unknown_result"):
        s.run(11, "新条件", replace(b, acceptance="换了验收条件"))
    replay.frames = direct(dict(design(1), 问题="换个名称"))
    with pytest.raises(ValueError, match="duplicate_objective"):
        s.run(11, "换名", replace(b, question="重新起名"))
    assert len(graph_state(s)) == 1


def test_case_H09_two_levels_no_third_and_correction_once(case):
    s, replay, b, _ = case
    replay.frames = direct(design(1))
    parent = s.run(11, "一层", b).nodes[0].task
    request = dict(apply(), 可改范围=["渡口"])
    replay.frames = [
        ("B03", request),
        (
            "P04",
            dict(决定="直接设计", 理由="另核当日可行性", 设计项=dict(design(1), 问题="何时到场")),
        ),
    ]
    second = replace(b, objective="时刻", question="可行时间", editable=("渡口",))
    child = s.run(parent, "二层", second).nodes[0].task
    assert record(s, child)["depth"] == 2
    assert s.db.read(lambda c: budget(c, BOOK, child, "申请子任务")[1]) == 0

    def correction(c):
        graph.claim(c, BOOK, child, s.gateway.service.runtime.clock.utc_now())
        graph.report(c, BOOK, child, "待修")
        graph.correct(c, BOOK, child, "缺时间")

    s.db.write(correction)
    with pytest.raises(graph.GraphError, match="correction_limit"):
        s.db.write(correction)
    assert record(s, child)["corrections"] == 1


def test_case_H09_design_and_optional_local_learning_wait_for_approved_work(case):
    s, replay, b, _ = case
    replay.frames = issue(design(1), design(2, scope="码头", op="学习", after=(1,), optional=True))
    plan = s.run(11, "学习", b)
    design_node, learn = plan.nodes
    assert record(s, learn.task)["state"] == "waiting"
    approve(s, design_node.task)
    assert record(s, learn.task)["state"] == "ready"
    assert record(s, plan.merge)["state"] == "waiting"
    s.db.write(lambda c: graph.skip(c, BOOK, learn.task, "limit"))
    assert record(s, plan.merge)["state"] == "ready"
    approve(s, plan.merge)
    assert record(s, 11)["state"] == "ready"


@pytest.mark.parametrize("role", ["P01", "P03", "P05", "P07"])
def test_case_H09_real_b03_uses_approved_host_and_current_limits(case, role):
    s, replay, b, _ = case

    def attach(c):
        graph.add(c, BOOK, "series", (graph.Task(21, "plan", record_snapshot, "渡口", role),))

    record_snapshot = record(s, 11)["snapshot_id"]
    s.db.write(attach)
    replay.frames = [("B03", dict(决定="继续"))]
    assert s.run(21, "可继续", replace(b, topic=None)).action == "继续"
    assert replay.calls[0]["locator"]["mode"] == role
    assert replay.calls[0]["context"]["tools"] == ["申请子任务"]


def test_case_H09_lookup_is_routed_to_special_decision(case):
    s, replay, b, second = case
    replay.frames = [
        (
            "B03",
            dict(决定="查本书", 对象="老方", 具体问题="谁拿回原件", 用途="确认", 已有线索="交还"),
        )
    ]
    second.expected = [batch(ok(4, 1, 1, ORIGINAL))]
    plan = s.run(11, "直接核实", b)
    assert len(replay.calls) == len(second.sent) == 1
    assert plan.action == "补证" and plan.evidence.answers[0].decision == "依据充分"


def test_case_H09_narrowed_scope_cannot_reuse_wider_delivery(case):
    s, replay, b, _ = case
    replay.frames = direct(design(1))
    item = s.run(11, "原范围", b).nodes[0]
    approve(s, item.task)
    replay.frames = [
        ("B03", dict(apply(), 可改范围=["码头"])),
        ("P04", dict(决定="复用", 理由="沿用此前决定", 成果号="R1")),
    ]
    with pytest.raises(ValueError, match="unknown_result"):
        s.run(11, "收窄", b)


def test_case_H09_checked_graph_load_is_bound_to_scope(case):
    from novel.planning.split import load

    s, replay, b, _ = case
    replay.frames = issue(design(1, op="查证"), design(2, scope="码头", after=(1,)))
    plan = s.run(11, "依赖", b)
    first, second = plan.nodes
    assert first.role == "W02" and second.role == "P05"
    assert record(s, second.task)["state"] == "waiting"
    assert s.db.read(lambda c: load(c, BOOK, first.task)) == first
    s.db.write(
        lambda c: (
            c.execute("UPDATE split_items SET work='{}' WHERE task_id=?", (first.task,)).rowcount
        )
    )
    with pytest.raises(ValueError):
        s.db.read(lambda c: load(c, BOOK, first.task))
