"""MB. One synthetic book, a scoped B03 inquiry, W01, W04 and a cold restart."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.material import book_store
from novel.core.material import Domain, RecordRef, Source
from novel.core.rights import RightsError, Window
from novel.gateway.dispatch import DispatchError, journal
from novel.gateway.profiles.live import _exchange
from novel.gateway.tools import Broker, Inquiry, Passage
from novel.prompts import RegistryError, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO
from novel.storage.commit import Change
from novel.storage.sqlite import sources
from novel.workflow import graph
from ops.story_gateway import assemble
from tests import test_active_examples as examples
from tests.test_active_approval_receive import TEXT, claim, prose, scene
from tests.test_commission_extract import NEGATIVE, TASK
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW
from tests.test_gateway_tools import ask
from tests.test_provider_response import event

pytestmark = pytest.mark.offline


def structured(model, answer):
    return (
        json.dumps(
            event(model, json.dumps(answer, ensure_ascii=False), "stop", stream=False, usage=METER)
        ).encode(),
    )


@pytest.fixture
def exchange(monkeypatch, active_evidence):
    """Match every business packet before mimicking a response at the HTTP boundary."""
    pending = []
    sent = []
    monkeypatch.setattr(examples, "TASK", TASK + "\n" + NEGATIVE)

    def connect(*args, replay):
        class Local:
            runtime = replay.runtime

            def __call__(self, data, *, fingerprint, verified):
                msg = json.loads(data)
                card = msg["locator"]["card"]
                if msg["context"]["purpose"] == "probe":
                    if card == "B03":
                        return structured(PRO, {"决定": "继续"})
                    return replay(data, fingerprint=fingerprint, verified=verified)
                packet, frames = pending.pop()
                assert verified and packet.frozen.fingerprint == fingerprint
                assert packet.frozen.data == data
                active_evidence(packet.compiled, packet.wire)

                def intercept(request):
                    assert str(request.url) == "https://api.deepseek.com/chat/completions"
                    assert request.content == msg["body"].encode() == packet.wire.body
                    sent.append(card)
                    if frames is None:
                        raise httpx.ReadError("simulated lost connection")
                    return httpx.Response(200, content=b"".join(frames))

                async def deliver():
                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(intercept), trust_env=False
                    ) as client:
                        return await _exchange(client, packet.wire, "synthetic", 5)

                return asyncio.run(deliver())

        return assemble(*args, replay=Local())

    monkeypatch.setattr(examples, "assemble", connect)

    def expect(gw, job, frames):
        assert not pending
        packet = gw.prepare(job)
        pending.append((packet, frames))
        return packet

    yield expect, sent
    assert not pending


def evidence(story, cfg, draft, expect):
    gw = story.gateway
    svc = gw.service
    store = book_store(cfg, svc.book)
    src = Source(Domain.COMMISSION, svc.book, 1, 1)
    version = svc.db.read(lambda c: sources.load(c, store, src))
    focus = version.excerpt(1, 0, 1, len(TASK))
    broker = Broker(svc, store, lambda *_: "a" * 64)
    parent = replace(draft.job.request, task_id=19, request_id="核时点", branch=None, payload={})
    query = Inquiry(
        replace(parent, task_id=21, request_id="问时点", parent=19),
        "I03",
        story.receivers["B03"],
        "summary",
        "委托",
        0,
        0,
        Block("任务", "核对取回签条的最早章位。", RecordRef(svc.book, "委托", 1, 1)),
        (Passage(focus, Window(1, 0, 2, len(NEGATIVE))),),
        ("回读原段",),
        True,
    )

    def acquire(n):
        return claim(gw, replace(draft.job, request=replace(parent, task_id=n)))

    profiles = story.profiles["B03", "I03"]
    for profile in profiles:
        story.probe(profile, send=True)
    owner = acquire(19)
    for final, answer in ((False, ask(1)), (True, {"决定": "继续"})):
        if final:
            query = replace(
                query, request=replace(query.request, task_id=22, request_id="确认时点")
            )
        turn = broker.open(query, owner, final=final)
        job = story.bind(turn.job)
        packet = expect(gw, job, structured(PRO, answer))
        assert (NEGATIVE in packet.compiled.user) == final
        result = broker.inquire(query, None, gw, acquire, profile=profiles)
        owner = result.lease
        if not final:
            citation = result.findings[0].citation
            assert citation.quote == NEGATIVE
    assert result.action == "继续" and owner.task_id == 19
    svc.save(owner, citation.sha256)

    def complete(c, head):
        version.verify(citation)
        graph.approve(c, svc.book, 19)
        return Change(head, (RecordRef(svc.book, "委托限制", 19, 1),))

    gw.committer.apply("核时点", parent, guard=svc.guard(owner, parent), write=complete)
    return citation


def review(story, draft, citation, number, expect, *, malformed=False):
    gw = story.gateway
    req = replace(draft.job.request, task_id=number, request_id=f"审核{number}", payload={})
    check = gw.approval.prepare(
        gw,
        req,
        (draft.job,),
        limits=Block("限制", "照委托的时点核对。", RecordRef(req.book_id, "核准", 19, 1)),
        basis=Block("私有依据", citation.quote, citation, "private"),
        profile=story.profiles["W01"],
    )
    verdicts = [{"范围": "件1"}] if malformed else [ALLOW]
    packet = expect(gw, check.job, structured(FLASH, {"条目": verdicts}))
    assert packet.frozen.fingerprint == check.expected and NEGATIVE in packet.compiled.user
    target = check.job.review_items[0][1]
    for part in json.loads(target.wire.body)["messages"]:
        assert part["content"] in packet.compiled.user
    assert target.frozen.fingerprint == draft.fingerprint and NEGATIVE not in target.compiled.user
    check.submit(gw, claim(gw, check.job))
    return target


@pytest.mark.parametrize("case", ["done", "unknown", "fragment", "bad_review", "unsent"])
def test_case_MB_active_inquiry_review_draft_reopen(tmp_path, monkeypatch, exchange, case):
    expect, sent = exchange
    reg = load_registry()
    assert set(reg.cards) == {k.card for k in reg.rounds}
    for key, spec in reg.rounds.items():
        if spec.route is None:
            with pytest.raises(RegistryError, match="not_independent_or_reserved"):
                reg.require_dispatch(key)
    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True) as (
        story,
        create,
        rights,
        _,
    ):
        gw = story.gateway
        svc = gw.service
        story.probe("W01", send=True)
        story.probe("W04", send=True)
        build, ext = scene((story, create, rights, None))
        draft = build(ext if case == "done" else None)
        req = draft.job.request
        svc.db.write(
            lambda c: graph.add(
                c,
                svc.book,
                req.run_id,
                (graph.Task(23, "check", req.expected.snapshot_id, "审稿", "复核候选"),),
                (graph.Edge(23, 20),),
            )
        )
        with pytest.raises(DispatchError, match="unbound_profile"):
            gw.prepare(replace(draft.job, profile=None))
        cfg = load_config(tmp_path / "deepseek.toml", environ={})
        citation = evidence(story, cfg, draft, expect)
        owner = claim(gw, draft.job)
        if case == "bad_review":
            with pytest.raises(DispatchError, match="schema_error"):
                review(story, draft, citation, 18, expect, malformed=True)
            with pytest.raises(DispatchError, match="missing_approval"):
                draft.submit(gw, owner)
            assert svc.latest(20) is None and sent == ["B03", "B03", "W01"]
            return
        approved = review(story, draft, citation, 18, expect)
        if case == "done":
            rights.revoke(ext.selections[0].grant)
            with pytest.raises(RightsError):
                draft.submit(gw, owner)
            draft = build(None)
            with pytest.raises(DispatchError, match="missing_approval"):
                draft.submit(gw, owner)
            assert svc.latest(20) is None
            approved = review(story, draft, citation, 17, expect)
        meter, _ = gw.billing(draft.job.schema.key, draft.job.profile)
        before = meter.ledger.balance(svc.book)
        assert before.settled and not before.held
        if case != "unsent":
            frames = (
                None if case == "unknown" else prose(finish=None if case == "fragment" else "stop")
            )
            packet = expect(gw, draft.job, frames)
            assert packet.frozen == approved.frozen
            if case == "done":
                result = draft.submit(gw, owner)
                assert draft.submit(gw, owner) == result
            elif case == "unknown":
                with pytest.raises(ConnectionError, match="acceptance_unknown"):
                    draft.submit(gw, owner)
            else:
                with pytest.raises(DispatchError, match="interrupted"):
                    draft.submit(gw, owner)
        balance = meter.ledger.balance(svc.book)
        assert sent == ["B03", "B03", "W01"] + ["W01"] * (case == "done") + ["W04"] * (
            case != "unsent"
        )
        if case in ("unknown", "fragment"):
            assert balance.held > 0 and balance.settled == before.settled
        elif case == "done":
            assert balance.settled - before.settled == 64 * 150 + 6 * 4500 + 6 * 13500
            assert not balance.held
        else:
            assert balance == before

    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True, reopen=True) as (
        story,
        _,
        _,
        probes,
    ):
        gw = story.gateway
        svc = gw.service
        svc.runtime.clock.seconds = 120
        steps = {t.task_id: t for t in svc.recover().tasks}
        assert (
            steps[20].action
            == {
                "done": "done",
                "unknown": "reconcile",
                "fragment": "fragment",
                "unsent": "execute",
            }[case]
        )
        assert steps[23].action == ("execute" if case == "done" else "waiting")
        assert (
            gw.billing(draft.job.schema.key, draft.job.profile)[0].ledger.balance(svc.book)
            == balance
        )
        rows = svc.db.read(
            lambda c: c.execute("SELECT count(*) FROM writing_candidates").fetchone()[0]
        )
        assert rows == int(case == "done")
        if case == "done":
            assert journal.load(svc.db, svc.latest(20)).result.reply.content == TEXT
            assert draft.submit(gw, owner) == result
        elif case == "unknown":
            with pytest.raises(DispatchError, match="stale"):
                draft.submit(gw, owner)
            with pytest.raises(DispatchError, match="reconcile_required"):
                draft.submit(gw, claim(gw, draft.job))
        elif case == "unsent":
            assert svc.latest(20) is None and not sent.count("W04")
            gw.approval.require(draft.job, gw.prepare(draft.job))
            with pytest.raises(DispatchError, match="stale"):
                draft.submit(gw, owner)
            current = claim(gw, draft.job)
            assert current.fence > owner.fence
            assert expect(gw, draft.job, prose()).frozen == approved.frozen
            restored = draft.submit(gw, current)
            assert restored.receipt.outputs[0].category == "待核稿"
            assert any(t.task_id == 23 and t.action == "execute" for t in svc.recover().ready)
        assert not probes and sent.count("W04") == 1
