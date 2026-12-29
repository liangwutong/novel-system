"""T06. One decision child of a real running parent, across U05/U06 and U07."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, RecordRef, Request, Source, TextVersion, Versions
from novel.core.rights import Receiver, Window
from novel.core.runtime import LogicalKey
from novel.gateway.schema import Reply, ReplyError
from novel.prompts import RoundKey
from novel.prompts.compile import Block, compile_prompt
from novel.prompts.routes import primary
from novel.storage.commit import Change, Committer
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database, sources
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
BOOK = "内部书号"
SNAP = Versions(BOOK, "s1", 1, 0, 1, 1, 1, 1, 1)
GATE = Receiver("B03", "qwen", "cn", 0, False, False)


def key(i):
    return LogicalKey(BOOK + ".task", "取证", f"node{i}", "查证", "main", 1)


@pytest.fixture
def cfg(tmp_path):
    from novel.bootstrap.config import load_config

    base, profile = tmp_path / "base.toml", tmp_path / "replay.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\nqwen="https://dashscope.aliyuncs.com/compatible-mode/v1"\n'
    )
    profile.write_text('space="replay"\nbudget_fen=100\npurposes=["summary"]\n')
    return load_config(profile, base=base, environ={})


@pytest.fixture
def env(tmp_path, cfg):
    from novel.bootstrap.runtime import ReplayPorts, build_runtime
    from novel.core.runtime import Scope
    from novel.gateway import tools

    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    store = LocalMaterialStore(tmp_path / "data", BOOK)
    source = Source(Domain.COMMISSION, BOOK, 1, 1)
    data = "沈禾到门前。\n账册在手。\n许川伸手。\n\n后续私密。".encode()
    original = store.put(source, Kind.ORIGINAL, data)
    text = store.put(source, Kind.TEXT, data)
    version = TextVersion.load(store, original, text)

    def accept(c, current):
        sources.register(c, store, original, text)
        graph.create(c, BOOK, "run", "s1")
        graph.add(c, BOOK, "run", (graph.Task(1, "plan", "s1", "开篇", "核证"),))
        return Change(SNAP, (RecordRef(BOOK, "委托", 1, 1),))

    ticket = ["a" * 64]
    with Database(tmp_path / "book.db", subject=runtime.scope.subject, book_id=BOOK) as db:
        req = Request(BOOK, "run", 1, "accept", Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0), {})
        Committer(db, runtime).accept(req, reserved_book=BOOK, write=accept)
        service = LeaseService(db, runtime)
        broker = tools.Broker(service, store, lambda q, source: ticket[0])
        passage = tools.Passage(version.excerpt(2, 0, 2, 5), Window(1, 0, 5, 1))
        query = tools.Inquiry(
            Request(BOOK, "run", 2, "问2", SNAP, {}, parent=1),
            "I04",
            replace(GATE, provider=primary(RoundKey("B03", "I04")).provider),
            "summary",
            "沈禾",
            0,
            1,
            Block("任务", "交接前谁拿着原件？", RecordRef(BOOK, "委托", 1, 1)),
            (passage,),
            ("回读原段", "申请子任务", "查本书"),
        )
        yield tools, broker, query, ticket


def test_case_T06_denied_unknown_and_specialized_decisions(env):
    tools, broker, q, ticket = env
    for host in ("W03", "W02", "L04", "L05", "P04"):
        with pytest.raises(ValueError):
            broker.open(replace(q, host=host), None)
    with pytest.raises(ValueError):
        broker.open(replace(q, request=replace(q.request, run_id="伪造")), None)
    ticket[0] = None
    with pytest.raises(PermissionError):
        broker.open(q, broker.service.claim(1, "工甲", key(1)))


def ask(*indices):
    return {
        "决定": "回读原段",
        "条目": [
            {
                "材料编号": "M1",
                "起段偏移": i,
                "止段偏移": i,
                "疑点": f"核对相邻第{i}段",
                "用途": "查是否已交付",
            }
            for i in indices
        ],
    }


def receive(turn, value):
    import json

    j = turn.job
    msg = compile_prompt(
        j.request,
        j.schema.key,
        j.blocks,
        receiver=j.receiver,
        purpose=j.purpose,
        cutoff=j.cutoff,
        moment=j.moment,
        tools=j.tools,
        output_format=j.schema.output_format,
    )
    return j.schema.receive(
        msg, Reply(json.dumps(value, ensure_ascii=False), "stop"), check=turn.check
    )


def approve(turn, broker, value):
    """Only the model response is synthetic here. A separate test covers T05 dispatch."""
    job = turn.job
    req = job.request
    service = broker.service
    lease = service.claim(req.task_id, "工乙", key(req.task_id))
    result = receive(turn, value)
    ref = "c" * 64
    service.save(lease, ref)

    def write(c, now):
        change = turn.write(c, now, result, ref)
        graph.approve(c, BOOK, req.task_id)
        return change

    return Committer(service.db, service.runtime).apply(
        "dispatch", req, guard=service.guard(lease, req), write=write
    )


def follow(q, i):
    return replace(q, request=replace(q.request, task_id=i, request_id=f"问{i}"))


def test_case_T06_b03_one_action_no_identity_or_prose(env):
    _, b, q, _ = env
    turn = b.open(q, b.service.claim(1, "父", key(1)))
    assert turn.job.tools == ("回读原段",)
    assert receive(turn, {"决定": "继续"}).choice == "继续"
    assert (
        receive(
            turn,
            {
                "决定": "退回",
                "受影响的事": "无法判定",
                "依据": [{"材料编号": "M1", "段号": 2, "引句": "账册在手。"}],
            },
        ).choice
        == "退回"
    )
    forged = ask(0)
    forged["条目"][0]["书号"] = "他书"
    for obj in (
        forged,
        ask(0) | {"真实身份": BOOK},
        ask(0, 1, 2, 3),
        ask(0, 0),
        ask(-2),
        ask(4),
        {"决定": "查本书"},
        "请回读原段",
        {"决定": "继续", "条目": []},
    ):
        with pytest.raises(ReplyError):
            receive(turn, obj)
    assert (
        b.service.db.read(lambda c: c.execute("SELECT count(*) FROM tool_rounds").fetchone()[0])
        == 0
    )


def test_case_T06_three_questions_shared_limit_and_reuse(env):
    _, b, q, ticket = env

    def claim():
        return b.service.claim(1, "父", key(1))

    parent = claim()
    for i, questions in ((2, ask(-1, 0, 1)), (3, ask(1, 0, -1)), (4, ask(2))):
        item = follow(q, i)
        turn = b.open(item, parent)
        assert BOOK not in str([block.text for block in turn.job.blocks])
        approve(turn, b, questions)
        parent = claim()
        findings = b.resolve(item, parent)
        assert b.resolve(item, parent) == findings
        if i == 2:
            assert [f.citation.quote for f in findings] == [
                "沈禾到门前。",
                "账册在手。",
                "许川伸手。",
            ]
        if i == 3:
            assert all(f.reused for f in findings)
            assert findings[0].citation.quote == "许川伸手。"
        if i == 4:
            assert findings[0].status == "empty" and findings[0].citation is None
        ticket[0] = None
        with pytest.raises(PermissionError):
            b.resolve(item, parent)
        ticket[0] = "a" * 64
    assert b.open(follow(q, 5), parent) is None
    assert b.service.db.read(
        lambda c: [
            tuple(r)
            for r in c.execute("SELECT charged,remaining FROM tool_rounds ORDER BY task_id")
        ]
    ) == [(1, 1), (0, 1), (1, 0)]
    assert graph_status(b, 1) == "blocked"


def graph_status(b, id_):
    return b.service.db.read(lambda c: graph.current(c, BOOK, id_)["state"])


def test_case_T06_timeout_never_becomes_empty(env, monkeypatch):
    _, b, q, _ = env
    turn = b.open(q, b.service.claim(1, "父", key(1)))
    approve(turn, b, ask(0))

    def offline(*args):
        raise TimeoutError

    monkeypatch.setattr(type(b.reader), "read", offline)
    (finding,) = b.resolve(q, b.service.claim(1, "父", key(1)))
    assert finding.status == "timeout" and finding.citation is None
    assert graph_status(b, 1) == "blocked"


@pytest.mark.parametrize("change", ("permission", "cue", "cutoff", "range"))
def test_case_T06_changed_permissions_and_cue_are_not_repeats(env, change):
    _, b, q, ticket = env
    parent = b.service.claim(1, "父", key(1))
    for i in (2, 3):
        item = follow(q, i)
        value = ask(0)
        if i == 3:
            if change == "permission":
                ticket[0] = "b" * 64
            elif change == "cue":
                value["条目"][0]["疑点"] = "核对对方是否已经拿到"
            elif change == "cutoff":
                item = replace(item, cutoff=1)
            else:
                item = replace(item, materials=(replace(q.materials[0], limit=Window(2, 0, 3, 2)),))
        turn = b.open(item, parent)
        approve(turn, b, value)
        parent = b.service.claim(1, "父", key(1))
        assert not b.resolve(item, parent)[0].reused
    assert b.open(follow(q, 4), parent) is None


def decision_vector():
    """Written independently of Broker.open and T05 dispatch."""
    import json
    from dataclasses import asdict

    from novel.core.material import Citation, Span
    from novel.gateway.schema import ReplySchema
    from novel.gateway.tools.protocol import Proceed, Read, Return
    from tests.transport.test_provider_integration import URLS, digest, encode

    text = digest("沈禾到门前。\n账册在手。\n许川伸手。\n\n后续私密。".encode())
    focus = Citation(
        Source(Domain.COMMISSION, BOOK, 1, 1),
        text,
        text,
        (Span(2, 0, 5),),
        "账册在手。",
        digest("账册在手。".encode()),
    )
    req = Request(BOOK, "run", 2, "问2", SNAP, {}, parent=1)
    key_ = RoundKey("B03", "I04")
    schema = ReplySchema(key_, (Proceed, Return, Read))
    prompt = compile_prompt(
        req,
        key_,
        (
            Block("任务", "交接前谁拿着原件？", RecordRef(BOOK, "委托", 1, 1)),
            Block("可见依据", "M1 第2段，偏移范围 -1 至 3", RecordRef(BOOK, "可读范围", 2, 1)),
            Block("可见依据", focus.quote, focus),
            Block(
                "回执和余额",
                encode({"既有回执": [], "剩余轮数": 2, "本轮最多题数": 3}).decode(),
                RecordRef(BOOK, "取证余额", 2, 1),
            ),
        ),
        receiver=GATE,
        purpose="summary",
        cutoff=0,
        moment=1,
        tools=("回读原段",),
        output_format=schema.output_format,
    )
    body = encode(
        dict(
            model="qwen4-max",
            messages=[
                dict(role="system", content=prompt.system),
                dict(role="user", content=prompt.user),
            ],
            enable_thinking=False,
            max_completion_tokens=4000,
            stream=False,
            response_format=dict(type="json_schema", json_schema=json.loads(schema.output_format)),
        ),
        sort=False,
    )
    assert all(
        hidden.encode() not in body
        for hidden in (BOOK, "后续私密", "申请子任务", "查本书", "snapshot_id")
    )
    context = dict(
        scope="replay",
        snapshot=asdict(SNAP),
        materials=[asdict(b) for b in prompt.manifest],
        permission=["c" * 64] * len(prompt.manifest),
        prerequisites=req.fingerprint,
        budget=100,
        retry=0,
        purpose="summary",
        receiver=asdict(GATE),
        reviewer=None,
        viewpoint="沈禾",
        template=prompt.template.digest,
        cutoff=0,
        moment=1,
        tools=["回读原段"],
        contract=digest(schema.output_format.encode()),
        url=URLS["qwen"] + "/chat/completions",
        compiled=prompt.fingerprint,
    )
    packet = dict(
        locator=dict(
            schema=1,
            card="B03",
            mode="I04",
            revision=1,
            parent=1,
            chapter=0,
            scene=0,
            branch="main",
            step=1,
            attempt=1,
        ),
        context=context,
        body=body.decode(),
        body_sha256=digest(body),
        marks=[],
    )
    frame = encode(
        dict(
            model="qwen4-max",
            id="tool",
            usage=dict(prompt_tokens=300, completion_tokens=90),
            choices=[
                dict(
                    index=0,
                    message=dict(role="assistant", content=encode(ask(-1, 0, 1)).decode()),
                    finish_reason="stop",
                )
            ],
        )
    )
    event = dict(
        name="range",
        request=packet,
        sha256=digest(encode(packet)),
        frames=[frame.decode()],
        after=[],
        bindings={},
        output_marks=[],
        fault=None,
        evidence=False,
    )
    deps = dict(
        rules="T06",
        prompts=prompt.template.digest,
        protocol=context["contract"],
        models="qwen4-max",
        materials=text,
    )
    bundle = encode(
        dict(
            schema=1,
            reviewed=True,
            case="T06",
            dependencies=deps,
            initial="s1",
            assertions=["evidence"],
            events=[event],
        )
    )
    return bundle, deps, event["sha256"]


@pytest.mark.usefixtures("archived_plan")
def test_case_T06_real_gateway_replay_and_clean_formal_session(cfg, env):
    from novel.bootstrap.dispatch import replay_gateway
    from novel.gateway.dispatch import Job
    from novel.gateway.dispatch.authority import Authority
    from novel.gateway.schema import ReplySchema, StrictModel
    from tests.transport import Replay

    _, b, q, _ = env
    s = b.service
    turn = b.open(q, s.claim(1, "父", key(1)))
    bundle, deps, expected = decision_vector()
    replay = Replay(
        s.runtime,
        bundle,
        "6fcaaaf3f554f638ecc38ff8cc638144371af1b6bb58628ea25736929c350385",
        dependencies=deps,
    )
    gateway = replay_gateway(cfg, s, Authority(lambda *_: "c" * 64), replay=replay)
    lease = s.claim(2, "子", key(2))
    delivery = gateway.dispatch(
        turn.job, lease, expected=expected, check=turn.check, write=turn.write
    )
    replay.finish()
    assert delivery.receipt.outputs == (RecordRef(BOOK, "工具决定", 2, 1),)
    assert graph_status(b, 2) == "done"
    parent = s.claim(1, "父", key(1))

    class Intention(StrictModel):
        事项: str

    schema = ReplySchema(RoundKey("I04"), Intention)
    formal = Job(
        replace(q.request, task_id=1, parent=None, request_id="工作"),
        schema,
        tuple(
            Block(slot, slot, RecordRef(BOOK, "核准", i, 1))
            for i, slot in enumerate(("委托", "核准条目", "未定项", "公开范围"), 1)
        ),
        replace(GATE, role="I04"),
        "summary",
        "沈禾",
        0,
        1,
    )
    with pytest.raises(ValueError):
        b.formal(q, parent, formal, "委托")
    assert len(b.resolve(q, parent)) == 3
    again = follow(q, 3)
    next_turn = b.open(again, parent)
    assert any(x.text == "许川伸手。" for x in next_turn.job.blocks)
    approve(next_turn, b, {"决定": "继续"})
    parent = s.claim(1, "父", key(1))
    clean = b.formal(again, parent, formal, "委托")
    msg = compile_prompt(
        clean.request,
        schema.key,
        clean.blocks,
        receiver=clean.receiver,
        purpose=clean.purpose,
        cutoff=clean.cutoff,
        moment=clean.moment,
        output_format=schema.output_format,
        tools=clean.tools,
    )
    assert not msg.tools and msg.template.parts == ("B01", "I04")
    assert "许川伸手。" in msg.user and "回执和余额" not in msg.user and "核对相邻" not in msg.user


def test_case_T06_shared_chapter_quota_and_optional_parent(env):
    tools, b, q, _ = env

    def prepare(c):
        graph.add(
            c,
            BOOK,
            "run",
            tuple(
                graph.Task(n, "check", "s1", "章一", "补读", chapter=1, optional=n == 12)
                for n in (10, 11, 12)
            ),
        )
        assert tools.budget(c, BOOK, 10, "请求范例", decision=1)[1] == 1
        for name in ("查范例", "扩读原作"):
            assert tools.budget(c, BOOK, 10, name, decision=1)[1] == 2
        assert tools.budget(c, BOOK, 1, "申请子任务")[1] == 6

    b.service.db.write(prepare)
    for node in (10, 11, 12):
        child = replace(
            q, request=replace(q.request, parent=node, task_id=node + 10, request_id=f"问{node}")
        )
        turn = b.open(child, b.service.claim(node, "父", key(node)))
        if node == 12:
            assert turn is None
            break
        approve(turn, b, ask(0))
        b.resolve(child, b.service.claim(node, "父", key(node)))
    assert b.service.db.read(lambda c: graph.current(c, BOOK, 12)["outcome"]) == "limit"
    assert b.service.db.read(lambda c: tools.budget(c, BOOK, 12, "查本书")) == ("chapter/1", 0)


def test_case_T06_no_implicit_authority_or_request_substitution(env):
    _, b, q, _ = env
    parent = b.service.claim(1, "父", key(1))
    assert b.open(replace(q, allowed=("查本书",)), parent) is None
    turn = b.open(q, parent)
    approve(turn, b, ask(0))
    parent = b.service.claim(1, "父", key(1))
    forged = replace(q, request=replace(q.request, request_id="冒名重领"))
    with pytest.raises(ValueError):
        b.resolve(forged, parent)
    valid = b.resolve(q, parent)
    assert valid[0].citation.quote == "账册在手。"
