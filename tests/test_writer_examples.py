"""H15. The author only reads the particular authorized scene, in the actual W04 call."""

import json
from dataclasses import replace

import pytest

from novel.core.rights import Action, Receiver, Rule
from novel.learning.question import Desk, Permit
from tests import test_draft as draft
from tests import test_library_selection as short
from tests import test_release as public
from tests.integration.learning.replay import Script
from tests.test_commission_extract import meter
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source

pytestmark = pytest.mark.offline
TASK = {"给主笔的任务": public.PUBLIC + "采用白描语体。"}
PERMIT = Permit("9" * 64, 2, 3)


def setup(assigned, *, task=TASK):
    from novel.writing.examples import Examples

    public.send(assigned, "P08", task)
    release, (cfg, svc, store, _), s, _ = assigned
    main = Script(cfg, svc)
    gw = main.gateway()
    desk = Desk(
        gw,
        gw,
        lambda _: PERMIT,
        Receiver("L04", "deepseek", "cn", 0, False, False),
        public.REVIEWER,
    )
    run = release(gw, store, public.ROLES, s, examples=Examples(desk))
    return run, main


def test_case_H15_unspecified_voice_keeps_the_book_packet_unchanged(assigned):
    run, main = setup(assigned, task=public.TASK)
    assert run.status() == "learning"
    assert run.execute() is None
    assert not main.calls and run.status() == "W01"
    plain = public.prepare(assigned).job().review_items[0][1]
    assert run.job().review_items[0][1].frozen.fingerprint == plain.frozen.fingerprint


def test_case_H15_question_uses_the_public_assignment_without_local_names(assigned):
    run, main = setup(assigned)
    reply = short.recall().question.model_dump()
    reply["眼前写法"] = "沈 禾当场还债。"
    main.expect("L04", "main", reply, "白描语体")
    assert run.execute() is None
    assert [key for key, _, _ in main.calls] == [("L04", "main")]
    message = main.calls[0][1]
    assert "船主等着结账" not in message
    assert "同题材" in message and "跨题材" in message and "回避条件" in message
    assert run.status() == "W01"
    assert not run.job().review_items[0][0].external


def test_case_H15_followup_question_keeps_only_the_visible_voice_and_seam(assigned):
    from novel.planning import scale

    run, main = setup(assigned)
    plan, view, row, step = run._state()
    width = next(b.text for b in view.blocks if b.slot == "篇幅")
    addition = scale.SCENE_STATE + "另起现场，先前视角的私知不可沿用。"
    blocks = tuple(
        replace(b, text=b.text + addition) if b.slot == "叙述" else b for b in view.writer_blocks
    )
    # Emulate a second scene's approved projection without modifying the signed P08.
    run._state = lambda: (plan, replace(view, writer_blocks=blocks), row, step)
    main.expect("L04", "main", {"决定": "直接继续"}, "白描语体")
    run.execute()
    message = main.calls[0][1]
    assert width not in message and addition in message
    assert "船主等着结账" not in message and "范例不作前情" not in message


@pytest.fixture
def queried(assigned, request, monkeypatch):
    run, main = setup(assigned)
    question = short.recall().question.model_dump()
    question["需读范围"]["粒度"] = "场景"
    main.expect("L04", "main", question, "白描语体")
    main.expect("W01", "main", public.PASS, "本地作品学习服务")
    with monkeypatch.context() as patch:
        if getattr(request, "param", "") == "prior":
            from novel.writing import examples

            patch.setattr(examples, "_scoped", lambda run, view, topic: topic)
        raw = run.execute()
    assert run.status() == "L05" and set(json.loads(raw)) == {
        "眼前写法",
        "关系与处境",
        "需读范围",
        "回避条件",
        "匿名请求号",
        "用途凭证",
        "预算",
    }
    assert "沈禾" not in raw.decode() and run.book not in raw.decode()
    return run, main, raw


@pytest.fixture
def channel(queried, tmp_path, monkeypatch, request):
    from novel.writing.examples import Access, Examples

    run, main, raw = queried
    anon = json.loads(raw)["匿名请求号"]
    monkeypatch.setattr(short, "ID", anon)
    monkeypatch.setattr(short, "BOOK", "learning_" + anon)
    if getattr(request, "param", "") == "extended":
        monkeypatch.setattr(short, "TEXT", (short.TEXT[0] + "雨落水面。" * 290, *short.TEXT[1:]))
    path = tmp_path / "anonymous"
    path.mkdir()
    with short.session(path) as learning:
        reader = replace(learning.selector.reader, project=run.book)
        assert reader.subject == main.cfg.subject
        display = next(iter(learning.display.values()))
        bounds = display.rules[0].bounds
        grant = replace(
            display,
            name="读例",
            project=run.book,
            purpose="writer",
            rules=tuple(
                Rule(mode, bounds, who)
                for mode, who in (
                    (Action.READ, None),
                    (Action.DISPLAY, public.WRITER),
                    (Action.SEND, public.WRITER),
                    (Action.JOINT, public.REVIEWER),
                    (Action.SEND, public.REVIEWER),
                )
            ),
        )
        comparison = replace(
            grant,
            name="比对",
            purpose="review",
            rules=tuple(Rule(mode, bounds) for mode in (Action.READ, Action.COMPARE)),
        )
        learning.ledger.issue(grant)
        learning.ledger.issue(comparison)
        learning.tape.frames = [(short.GATHER, short.STOP), (short.SELECT, short.used())]

        def select(message):
            assert message == raw
            return learning.selector

        def resume(gateway=None):
            ex = Examples(
                run.examples.desk, select, lambda _: Access(grant, comparison), focus="停顿"
            )
            return type(run)(
                gateway or main.gateway(reader), run.store, public.ROLES, run.snapshot, examples=ex
            )

        yield resume, main, learning, reader, display


def _approve(channel, *, guided=True):
    resume, main, learning, _, _ = channel
    run = resume()
    run.execute()
    assert run.status() == "W01"
    target, packet = run.job().review_items[0]
    compiled = packet.compiled
    assert compiled.template.parts == ("B02", "W04", "L08")
    assert target.external and not target.tools and compiled.reading
    assert compiled.user.index(TASK["给主笔的任务"]) < compiled.user.index(short.TEXT[0])
    assert compiled.user.endswith("沈禾持有原账册。")
    assert ("范例不作前情" in compiled.user) is guided
    if guided:
        assert compiled.user.index("范例不作前情") < compiled.user.index(short.TEXT[0])
        assert "视角所知" in compiled.user and "本书的口吻" in compiled.user
    assert all(
        secret not in compiled.user for secret in ("不得借用物件", "动作先于请求", "船主等着结账")
    )
    main.expect("W01", "main", public.PASS, compiled.user)
    run.execute()
    assert resume().draft().fingerprint == packet.frozen.fingerprint
    assert len(learning.tape.calls) == 2
    return target, packet


def _story(assigned, packet, reader):
    from novel.bootstrap.dispatch import replay_gateway
    from novel.gateway.approval import Approvals
    from novel.gateway.dispatch.authority import Authority
    from tests import test_gateway_approval as w
    from tests.transport import Replay

    _, (cfg, svc, _, _), _, _ = assigned
    request = json.loads(packet.frozen.data)
    body = json.loads(request["body"])
    model = body["model"]
    assert body["stream"] and not body.get("tools")
    frame = dict(
        id="short",
        model=model,
        choices=[dict(index=0, delta=dict(content=draft.PROSE), finish_reason="stop")],
        usage=meter(120, 55),
    )
    event = dict(
        name="读例",
        request=request,
        sha256=packet.frozen.fingerprint,
        frames=["data: " + w.encode(frame).decode() + "\n\n", "data: [DONE]\n\n"],
        after=[],
        bindings={},
        output_marks=[],
        fault=None,
        evidence=False,
    )
    deps = dict(
        rules="H15",
        models=model,
        materials=w.digest(w.encode(request["context"]["materials"])),
        protocol="W04-text",
        prompts=request["context"]["template"],
    )
    raw = w.encode(
        dict(
            schema=1,
            case="H15",
            reviewed=True,
            dependencies=deps,
            initial="draft",
            assertions=["reading"],
            events=[event],
        )
    )
    transport = Replay(svc.runtime, raw, w.digest(raw), dependencies=deps)
    return replay_gateway(
        cfg, svc, Authority(lambda *_: w.GRANT, reader), approval=Approvals(svc), replay=transport
    ), transport


@pytest.mark.parametrize("queried", ["prior", "current"], indirect=True)
def test_case_H15_frozen_example_consumed_with_candidate_and_then_revoked(
    channel, assigned, queried
):
    from novel.learning.receipts import guard_candidate
    from novel.writing.draft import DraftRun

    resume, _, learning, reader, display = channel
    target, packet = _approve(channel, guided="跨题材" in queried[1].calls[0][1])
    gw, transport = _story(assigned, packet, reader)
    run = resume(gw)
    outcome = DraftRun(run).execute()
    transport.finish()
    assert outcome.text == draft.PROSE and outcome.writer == target.request.task_id
    assert outcome.manifest["calls"][0]["origins"]["reading"] == packet.compiled.reading.fingerprint
    pin = packet.frozen.fingerprint
    assert run.db.read(lambda c: guard_candidate(c, run.book, outcome.writer)) == pin
    assert DraftRun(resume()).result() == outcome and len(learning.tape.calls) == 2
    ledger = run.examples.ledger
    assert ledger.trace(pin).transport == "complete"
    learning.ledger.revoke(display)
    assert ledger.stop(display.catalog, display.fingerprint, "display") == (pin,)
    with pytest.raises((ValueError, PermissionError)):
        DraftRun(resume()).result()
    with pytest.raises((ValueError, PermissionError)):
        resume().examples.withdraw(resume())


def test_case_E14_restore_writer_windows_with_independent_comparison(channel, assigned):
    from types import SimpleNamespace

    from novel.core.rights import RightsError, Selection
    from novel.planning.comparison import Comparison
    from novel.verify.overlap.external import provenance
    from novel.writing.draft import DraftRun
    from ops.story_draft import runner

    resume, main, learning, reader, _ = channel
    _, packet = _approve(channel)
    gw, transport = _story(assigned, packet, reader)
    release = resume(gw)
    candidate = DraftRun(release).execute()
    transport.finish()
    grant = release.examples.rights(None).comparison
    sent = packet.compiled.reading
    assert sent.selections[0].bounds != grant.rules[0].bounds

    # W01 can review a later change against the actual first disclosure even
    # after the selector and example composer have been released.
    from novel.verify.revise.writer import history

    fresh = resume(main.gateway(reader))
    fresh.examples.selector = lambda _: pytest.fail("unexpected_search")
    plan, view, row, _ = fresh.db.read(lambda c: fresh.restore(c, candidate.parent))
    first = candidate.manifest["calls"][0]

    def disclosed(received=first):
        original = fresh._draft(plan, view, row, received=received)
        return history(fresh, original, candidate)[-1]

    prior = disclosed()
    from novel.writing.scenes.ledger import disclosure

    assert prior.text == disclosure(packet.compiled)
    assert TASK["给主笔的任务"] in prior.text and short.TEXT[0] not in prior.text
    assert "怎样用停顿表现犹豫" not in prior.text
    assert prior.reason == packet.frozen.fingerprint and prior.scope == "private"
    with pytest.raises(ValueError, match="changed_writer_call"):
        disclosed(dict(first, attempt=first["attempt"] + 1))
    original_access = fresh.examples.rights
    fresh.examples.rights = lambda ref: None
    with pytest.raises(ValueError, match="changed_access"):
        disclosed()
    fresh.examples.rights = original_access

    def reopen(permission, *, delivery=False, examples=reader):
        ref = SimpleNamespace(version=permission.catalog, stamp=permission.fingerprint)
        source = SimpleNamespace(
            ref=ref, selection=Selection(permission, permission.rules[0].bounds)
        )
        port = Comparison(
            release.store, SimpleNamespace(library=reader), (source,), background=None
        )
        run = runner(main.gateway(examples), release.store, public.ROLES, port)
        return run.against(release.snapshot, candidate.parent, delivery=delivery)

    # No Examples, composer or draft ledger is passed to the restarted runner.
    wrong = replace(grant, name="另一比对许可")
    learning.ledger.issue(wrong)
    with pytest.raises(PermissionError):
        reopen(wrong)
    recovered = reopen(grant)
    (copy,) = recovered.receipts
    assert copy.use.mode is Action.COMPARE and copy.citations == sent.citations
    assert copy.selections == (Selection(grant, sent.selections[0].bounds),)
    assert not release.db.read(lambda c: provenance(c, release.book, candidate, ()))
    assert release.db.read(lambda c: provenance(c, release.book, candidate, recovered.receipts))
    assert reopen(grant).receipts == recovered.receipts and len(learning.tape.calls) == 2
    assert reopen(grant, delivery=True).receipts == recovered.receipts
    # The later delivery task has only a local C08 reader. It cannot show examples to models.
    assert reopen(grant, delivery=True, examples=None).receipts == recovered.receipts
    with pytest.raises(PermissionError):
        reopen(wrong, delivery=True, examples=None)
    learning.ledger.revoke(grant)
    with pytest.raises(RightsError):
        reopen(grant)
    with pytest.raises(RightsError):
        reopen(grant, delivery=True, examples=None)


def test_case_H15_withdraw_unsent_requires_a_new_review(channel, assigned):
    from novel.writing.draft import DraftRun

    resume, main, learning, reader, display = channel
    target, old = _approve(channel)
    run = resume()
    run.draft()
    learning.ledger.revoke(display)
    run.examples.ledger.stop(display.catalog, display.fingerprint, "display")
    with pytest.raises(PermissionError):
        run.gateway.approval.require(target, old)
    run.examples.withdraw(run)
    current = resume()
    assert current.status() == "W01"
    job, packet = current.job().review_items[0]
    assert packet.frozen.fingerprint != old.frozen.fingerprint
    assert (
        not job.external
        and not packet.compiled.reading
        and "L08" not in packet.compiled.template.parts
    )
    assert short.TEXT[0] not in packet.compiled.user and packet.compiled.user.endswith(
        "沈禾持有原账册。"
    )
    with pytest.raises(PermissionError):
        current.gateway.approval.require(job, packet)
    main.expect("W01", "main", public.PASS, packet.compiled.user)
    current.execute()
    assert resume().draft().fingerprint == packet.frozen.fingerprint
    gw, transport = _story(assigned, packet, reader)
    candidate = DraftRun(resume(gw)).execute()
    transport.finish()
    assert candidate.text == draft.PROSE
    assert not candidate.manifest["calls"][0]["origins"]["reading"]


def test_case_H15_lookup_must_be_resolved_before_any_author_request(assigned):
    run, main = setup(assigned)
    main.expect("L04", "main", dict(决定="先查本书", 对象="账册", 问题="谁持有账册？"))
    assert run.execute() is None and run.status() == "W02"
    topic = run.examples.lookup(run)
    assert topic.hard and "账册" in topic.query.text and "开篇" in topic.condition
    for instance in (run, public.prepare(assigned)):
        with pytest.raises(ValueError, match="examples_pending"):
            instance.job()
    assert len(main.calls) == 1


def test_case_H15_no_external_permission_sends_only_this_book(assigned):
    from novel.writing.draft import DraftRun

    run, main = setup(assigned)
    run.examples.desk.access = lambda _: None
    assert run.execute() is None and not main.calls
    assert run.status() == "W01"
    job, packet = run.job().review_items[0]
    assert not job.external and not packet.compiled.reading
    assert "L08" not in packet.compiled.template.parts
    main.expect("W01", "main", public.PASS, packet.compiled.user)
    run.execute()
    gw, transport = _story(assigned, packet, None)
    fresh = type(run)(gw, run.store, public.ROLES, run.snapshot, examples=run.examples)
    assert DraftRun(fresh).execute().text == draft.PROSE
    transport.finish()


def test_case_H15_uncertain_author_delivery_never_falls_back_to_plain(channel, assigned):
    from novel.core.runtime import Phase
    from novel.writing.draft import DraftRun

    resume, _, _, reader, _ = channel
    _, packet = _approve(channel)
    gw, _ = _story(assigned, packet, reader)
    clock = assigned[1][-1]

    def stop(event):
        if event.phase == Phase.AFTER_SEND:
            raise RuntimeError("uncertain")

    clock.pause = stop
    with pytest.raises(RuntimeError, match="uncertain"):
        DraftRun(resume(gw)).execute()
    clock.pause = lambda *_: None
    clock.seconds += 91
    run = resume()
    assert DraftRun(run).status() == "reconcile"
    with pytest.raises(ValueError, match="already_sent"):
        run.examples.withdraw(run)


@pytest.mark.parametrize("channel", ["extended"], indirect=True)
def test_case_H15_a_narrow_window_reads_only_the_preverified_short_unit(
    channel, assigned, monkeypatch
):
    from novel.core.rights import Window
    from novel.prompts.compile import Budget
    from novel.writing import receive
    from novel.writing.draft import DraftRun

    resume, main, _, reader, _ = channel
    run = resume()
    base = run._plain(*run._state()[:3])
    budget = Budget(
        effective_limit=run.writing.prepare(base.job).compiled.usage.input_tokens + 20000
    )
    original = receive.prepare
    monkeypatch.setattr(receive, "prepare", lambda *a, **kw: original(*a, **kw, budget=budget))
    unit = short.TEXT[0].split("雨落")[0]
    window = Window(1, 0, 1, len(unit))
    rights = run.examples.rights
    run.examples.rights = lambda ref: replace(rights(ref), compact=window)
    run.execute()
    _, packet = run.job().review_items[0]
    assert packet.compiled.reading.selections[0].bounds == window
    assert unit in packet.compiled.user and "雨落" not in packet.compiled.user
    main.expect("W01", "main", public.PASS, packet.compiled.user)
    run.execute()
    gw, transport = _story(assigned, packet, reader)
    fresh = type(run)(gw, run.store, public.ROLES, run.snapshot, examples=run.examples)
    assert DraftRun(fresh).execute().text == draft.PROSE
    transport.finish()


@pytest.mark.parametrize("revoke", [False, True])
def test_case_H15_drafting_selection_survives_restart_or_renews_review(channel, assigned, revoke):
    from novel.core.runtime import Phase
    from novel.workflow.continue_book.run import Continuation, DraftContext
    from novel.writing.draft import DraftRun

    resume, main, learning, reader, display = channel
    _, (_, _, store, clock), snapshot, plan = assigned

    def draft_chapter(release):
        def choose(unit):
            assert unit is None
            return release.examples

        run = Continuation(
            release.gateway,
            store,
            public.ROLES,
            None,
            policy=None,
            against=None,
            drafting=lambda *_: DraftContext(examples=choose),
        )
        return run._draft(snapshot, plan)

    def approve(run, *snippets):
        main.expect("W01", "main", public.PASS, *snippets)

        def interrupt(event):
            if (
                event.phase == Phase.AFTER_COMMIT
                and event.key.operation == "dispatch"
                and not main.queue
            ):
                raise InterruptedError("approved")

        clock.pause = interrupt
        try:
            with pytest.raises(InterruptedError, match="approved"):
                draft_chapter(run)
        finally:
            clock.pause = lambda _: None
        return resume().draft()

    current = resume()
    selected = approve(current, short.TEXT[0])
    assert selected.job.external
    if revoke:
        learning.ledger.revoke(display)
        current.examples.ledger.stop(display.catalog, display.fingerprint, "display")
        fresh = resume()
        assert fresh.status() == "withdraw"
        replacement = approve(fresh, TASK["给主笔的任务"])
        assert not replacement.job.external and replacement.fingerprint != selected.fingerprint
        assert short.TEXT[0] not in main.calls[-1][1]
        assert "范例不作前情" not in main.calls[-1][1]
        selected = replacement
    packet = resume().gateway.prepare(selected.job)
    assert bool(packet.compiled.reading) is (not revoke)
    gw, transport = _story(assigned, packet, reader)
    actual = DraftRun(draft_chapter(resume(gw))).result()
    transport.finish()
    assert actual.text == draft.PROSE and len(learning.tape.calls) == 2
    assert bool(actual.manifest["calls"][0]["origins"]["reading"]) is (not revoke)
