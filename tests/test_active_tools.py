"""Real B03 gateway handoff, scoped rereads and clean host messages on the active plan."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.core.rights import Window
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.authority import Authority
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO
from ops.story_gateway import standard_roles
from tests.test_active_receipts import config
from tests.test_flash_wire import METER
from tests.test_gateway_tools import BOOK, ask, follow, graph_status, key
from tests.test_gateway_tools import env as env

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg():
    selected = config()
    with selected.activate():
        yield selected


class Decisions:
    """Accept only the previously frozen child. A mismatch cannot consume another answer."""

    def __init__(self, svc):
        self.runtime = svc.runtime
        self.expected = None

    def __call__(self, data, *, fingerprint, verified):
        frozen, model, reply = self.expected
        assert verified and data == frozen.data and fingerprint == frozen.fingerprint
        self.expected = None
        message = {"content": json.dumps(reply, ensure_ascii=False)}
        response = dict(
            id=f"local-{fingerprint[:12]}",
            model=model,
            usage=METER,
            choices=[dict(message=message, finish_reason="stop")],
        )
        return (json.dumps(response).encode(),)


@pytest.fixture
def inquiry(env, cfg, active_evidence):
    _, broker, _, _ = env
    svc = broker.service
    tape = Decisions(svc)
    gw = replay_gateway(cfg, svc, Authority(lambda *_: "c" * 64), replay=tape)

    def claim(n):
        return svc.claim(n, "查证", key(n))

    def decide(q, owner, reply, *, final=False):
        turn = broker.open(q, owner, final=final)
        packet = gw.prepare(turn.job)
        active_evidence(packet.compiled, packet.wire)
        model = {"I03": PRO, "I04": FLASH}[q.host]
        body = json.loads(packet.wire.body)
        assert packet.compiled.template.parts == ("B01", "B03")
        assert body["model"] == model and body["reasoning_effort"] == "low"
        assert not body["stream"] and body["max_tokens"] == 4096 and "tools" not in body
        assert body["response_format"] == {"type": "json_object"}
        assert packet.compiled.tools == (() if final else ("回读原段",))
        assert broker.open(q, None).job.tools == turn.job.tools
        summary = json.loads(turn.job.blocks[-1].text)
        assert summary["本轮最多题数"] == (0 if final else 3)
        assert (summary["剩余轮数"] == 0) == final
        assert all(s not in packet.wire.body.decode() for s in (BOOK, "后续私密", "snapshot_id"))
        assert tape.expected is None
        tape.expected = packet.frozen, model, reply
        try:
            # Resume from tool_open so the transmitted bytes must survive reconstruction.
            return broker.inquire(q, None, gw, claim)
        finally:
            assert tape.expected is None

    return gw, claim, decide


@pytest.mark.parametrize("host", ["I03", "I04"])
def test_case_T06_active_host_reread_and_resume(env, inquiry, host):
    _, broker, q, _ = env
    gw, claim, decide = inquiry
    q = replace(q, host=host)
    result = decide(q, claim(1), ask(-1, 0, 1))
    quotes = ["沈禾到门前。", "账册在手。", "许川伸手。"]
    assert [f.citation.quote for f in result.findings] == quotes
    again = decide(follow(q, 3), result.lease, ask(1, 0, -1))
    assert all(f.reused for f in again.findings)
    assert [f.citation.quote for f in again.findings] == quotes[::-1]
    empty = decide(follow(q, 4), again.lease, ask(2))
    assert empty.findings[0].status == "empty" and empty.lease is not None
    last = follow(q, 5)
    done = decide(last, empty.lease, {"决定": "继续"}, final=True)
    assert done.action == "继续" and done.lease.task_id == 1
    debits = broker.service.db.read(
        lambda c: [
            tuple(r)
            for r in c.execute("SELECT charged,remaining FROM tool_rounds ORDER BY task_id")
        ]
    )
    assert debits == [(1, 1), (0, 1), (1, 0), (0, 0)]

    target = RoundKey("I03", "independent") if host == "I03" else RoundKey("I04")
    role = next(r for r in standard_roles(q.receiver) if r.schema.key == target)
    formal = Job(
        replace(q.request, task_id=1, parent=None, request_id="重新核验"),
        role.schema,
        tuple(
            Block(slot, slot, RecordRef(BOOK, "线索", i, 1))
            for i, slot in enumerate(load_registry().rounds[target].required, 1)
        ),
        role.receiver,
        role.purpose,
        q.viewpoint,
        q.cutoff,
        q.moment,
    )
    slot = "委托原段" if host == "I03" else "委托"
    compiled = gw.prepare(broker.formal(last, done.lease, formal, slot)).compiled
    assert compiled.template.parts == ("B01", host) and not compiled.tools
    assert all(quote in compiled.user for quote in quotes)
    assert all(s not in compiled.user for s in (BOOK, "回执和余额", "核对相邻", "后续私密"))
    assert broker.open(follow(q, 6), done.lease) is None
    assert graph_status(broker, 1) == "blocked"


def test_case_T06_active_resuming_final_turn_cannot_reopen_unused_reads(env, inquiry):
    _, broker, q, _ = env
    _, claim, decide = inquiry
    # A rerun may reach its own last decision before the shared pool is exhausted.
    result = decide(q, claim(1), {"决定": "继续"}, final=True)
    assert result.lease.task_id == 1
    assert not broker.open(q, None).job.tools


def test_case_T06_active_mispaired_coverage_cannot_answer_another_question(env, inquiry):
    _, broker, q, _ = env
    _, claim, decide = inquiry
    answers = decide(q, claim(1), ask(-1, 0, 1))
    changed = broker.service.db.write(
        lambda c: (
            c.execute(
                """UPDATE tool_evidence SET coverage=(
                SELECT coverage FROM tool_evidence WHERE book_id=? AND task_id=2 AND position=3
            ) WHERE book_id=? AND task_id=2 AND position=1""",
                (BOOK, BOOK),
            ).rowcount
        )
    )
    assert changed == 1
    with pytest.raises(ValueError, match="stale_citation"):
        broker.resolve(q, answers.lease)


def test_case_T06_active_cross_book_argument_does_not_authorize_read(env, inquiry):
    _, broker, q, _ = env
    _, claim, decide = inquiry
    forged = ask(0)
    forged["条目"][0]["书号"] = "另一本书"
    with pytest.raises(DispatchError, match="schema_error"):
        decide(q, claim(1), forged)
    assert graph_status(broker, 2) == "blocked"
    assert not broker.service.db.read(lambda c: c.execute("SELECT * FROM tool_rounds").fetchone())


@pytest.mark.parametrize(
    "case", ["complete", "intent", "return", "partial", "other_source", "offset", "empty", "issued"]
)
def test_case_T06_active_gather_requires_full_reread_before_final(env, inquiry, case):
    _, broker, q, _ = env
    gw, claim, decide = inquiry
    first = replace(q.materials[0], limit=Window(1, 1, 2, 5))
    other = replace(first, limit=Window(2, 0, 2, 5))
    if case == "other_source":
        other = replace(
            other, focus=replace(other.focus, source=replace(other.focus.source, local_id=2))
        )
    if case == "offset":
        other = replace(other, limit=Window(1, 0, 2, 5))
    materials = q.materials if case == "empty" else (first, other)
    q = replace(
        q, host="I04" if case == "intent" else "I03", materials=materials, hard=case != "empty"
    )
    read = ask(-1)
    read["条目"][0]["止段偏移"] = 0
    result = decide(q, claim(1), {"partial": ask(0), "empty": ask(2)}.get(case, read))
    second = replace(
        q, request=replace(q.request, task_id=3, request_id=q.request.request_id + "_2")
    )
    if case == "issued":
        # A previous implementation could already have issued a second read-capable turn.
        broker.open(second, result.lease)

    def pause(n):
        if n == 3:
            raise InterruptedError
        return claim(n)

    broker.service.runtime.clock.seconds += 91
    with pytest.raises(InterruptedError):
        broker.gather(q, gw, pause)
    final = case in ("complete", "intent", "return")
    frozen = broker.open(second, None).job
    assert frozen.tools == (() if final else ("回读原段",))
    assert broker.open(second, None, final=not final).job.tools == frozen.tools
    if case == "return":
        reply = {
            "决定": "退回",
            "受影响的事": "持有人",
            "依据": [{"材料编号": "M1", "段号": 2, "引句": "账册在手。"}],
        }
        assert decide(second, None, reply, final=True).lease is None
        with pytest.raises(ValueError, match="read_blocked"):
            broker.gather(q, gw, claim)
        return
    decide(second, None, {"决定": "继续"}, final=final)
    broker.service.runtime.clock.seconds += 91
    owner, quotes = broker.gather(q, gw, claim)
    assert owner.task_id == 1
    assert quotes == tuple(f.citation for f in result.findings if f.status == "ok")
