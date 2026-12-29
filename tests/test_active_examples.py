"""Plan-scoped replays through book registration, U12, G12, W01 and the frozen dispatch packet."""

import json
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal

import pytest

from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Domain, RecordRef, Request
from novel.core.rights import Action, Receiver, RightsError, Rule, Selection, Use, Window
from novel.core.runtime import LogicalKey, Scope
from novel.gateway.budget import Accounting, Ledger, Limits, Policy, deepseek_policy
from novel.gateway.budget.gemini import global_price
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.learning.compose import Composer, Link, Offer, Target, compile_material
from novel.library.read import Ref
from novel.planning.design.protocol import Proposal
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, Budget, External
from novel.prompts.routes import ARGON, CARBON, FLASH, PRO, current_plan, primary
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from ops.story_gateway import Role, assemble, standard_roles
from tests import test_rights as original
from tests.test_commission_extract import TASK
from tests.test_flash_wire import METER
from tests.test_gemini_flow import WHO
from tests.test_gemini_wire import TEMPLATE, sample
from tests.test_lease import Clock
from tests.test_provider_response import DONE, event, sse

pytestmark = pytest.mark.offline
KEYS = (RoundKey("W04"), RoundKey("W04", "continue"), RoundKey("P07", "merge"))


@pytest.fixture(params=("deepseek", "gemini"))
def bench(tmp_path, monkeypatch, request):
    if request.param == "gemini":
        request.node.model_context = "retained_gemini"
    with registered(tmp_path, monkeypatch, request.param) as bundle:
        yield bundle


@contextmanager
def registered(tmp_path, monkeypatch, name, *, reopen=False, full=False, plan=None):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    plan = plan or name
    path = tmp_path / f"{plan}.toml"
    if not path.exists():
        sample_path = TEMPLATE.with_name(f"{plan}.example.toml")
        path.write_text(sample_path.read_text().replace("budget_fen = 0", "budget_fen = 1000"))
    cfg = config.load_config(path, environ={})
    assert cfg.model_plan == plan and cfg.gateway.replay and not cfg.gateway.outbound
    assert all(not entry.credential_ref for entry in cfg.gateway.endpoints)
    with cfg.activate():
        yield from _registered(tmp_path, cfg, name, reopen, full)


def _registered(tmp_path, cfg, name, reopen, full):
    deepseek = current_plan() == "deepseek"
    who = Receiver("I01", "deepseek", "cn", 3600, True, True) if deepseek else WHO
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    outline, attachments = tmp_path / "book.txt", tmp_path / "attachments.json"
    outline.write_text(TASK)
    attachments.write_text("[]")
    book = intake.submit(cfg, name, outline, attachments, tmp_path / f"{name}_out", runtime=rt)[
        "book_id"
    ]
    if reopen:
        intake.resume(cfg, book, runtime=rt)
    sent = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            envelope = json.loads(raw)
            card = envelope["locator"]["card"]
            assert verified and original.sha(raw) == fingerprint
            assert card in ("W04", "W01")
            sent.append(envelope)
            if deepseek:
                body = json.loads(envelope["body"])
                assert body["model"] == primary(RoundKey(card)).model
                row = dict(id=f"synthetic{len(sent)}", model=body["model"], usage=METER)
                if card == "W04":
                    start = event(PRO, "春雨") | {"id": row["id"]}
                    end = event(PRO, "", "stop", usage=METER) | {"id": row["id"]}
                    return sse(start), sse(end), DONE
                row["choices"] = [
                    dict(
                        message=dict(content='{"条目":[{"范围":"件1","决定":"可发送"}]}'),
                        finish_reason="stop",
                    )
                ]
                return (json.dumps(row).encode(),)
            if card == "W04":
                row = sample("春雨", model=ARGON)
            else:
                row = sample('{"条目":[{"范围":"件1","决定":"可发送"}]}', model=CARBON)
            row["responseId"] = "replay" + str(len(sent))
            return ((b"data: " if card == "W04" else b"") + json.dumps(row).encode(),)

    materials = tmp_path / name
    materials.mkdir(exist_ok=True)
    index, pin = original.bundle(materials / "pack")
    reader, ledger = original.reader(materials, (pin,))
    reader = replace(reader, subject=cfg.subject, project=book)
    limits = Limits(50, 2000000, 100, 4000000)
    if deepseek:
        policies = tuple(deepseek_policy(model, limits, limits) for model in (FLASH, PRO))
    else:
        policies = (Policy("replay", "google", limits, limits, global_price(Decimal("7.25"))),)
    with book_database(cfg, book) as db, catalog_database(cfg) as cat:
        service = LeaseService(db, rt)
        meter = Accounting(Ledger(cat, rt), policies)
        roles = tuple(
            r
            for r in standard_roles({who.provider: who})
            if full or r.schema.key in (*KEYS, RoundKey("W01"))
        )
        design = Role(ReplySchema(RoundKey("P05"), Proposal), "planning", replace(who, role="P05"))
        roles = (*roles, replace(design, addons=("S01",)), design)
        authority = Authority(lambda *_: "c" * 64, reader)
        story = assemble(cfg, service, authority, meter, roles, replay=Tape())
        head = story.gateway.committer.current()
        req = Request(book, "planning", 19, "目标", head, {})

        def register(c):
            graph.create(c, book, req.run_id, head.snapshot_id)
            graph.add(
                c,
                book,
                req.run_id,
                tuple(
                    graph.Task(n, "check", head.snapshot_id, "自拟", "核对") for n in (17, 18, 19)
                ),
            )

        if not reopen:
            db.write(register)

        def create(key):
            role = next(r for r in roles if r.schema.key == key and not r.external)
            blocks = tuple(
                Block(slot, "本书材料" + slot, RecordRef(book, "任务", i, 1))
                for i, slot in enumerate(load_registry().rounds[key].required, 1)
            )
            job = Job(
                req,
                role.schema,
                blocks,
                role.receiver,
                role.purpose,
                "沈禾",
                0,
                1,
                reviewer=story.receivers["W01"],
                stream=role.stream,
                chapter=1,
                scene=1,
            )
            if key not in KEYS:
                return replace(job, reviewer=None), None
            use = Use(cfg.subject, book, job.purpose, Action.EXAMPLE, job.receiver, job.reviewer)
            grant = replace(
                original.grant(index),
                subject=cfg.subject,
                project=book,
                purpose=job.purpose,
                rules=tuple(Rule(action, original.MID, who) for action, who in use.needed()),
            )
            if not reopen:
                ledger.issue(grant)
            return job, External(reader, use, (Selection(grant, original.MID),), "从哪个动作转折？")

        yield story, create, ledger, sent


def review(story, target, number=18):
    req = replace(target.request, task_id=number, request_id=f"审件{number}")
    ref = RecordRef(req.book_id, "审件", number, 1)
    return story.gateway.approval.prepare(
        story.gateway,
        req,
        (target,),
        limits=Block("限制", "仅限当下。", ref),
        basis=Block("私有依据", "桥头。", ref, "private"),
        profile=story.profiles["W01"],
    )


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("example", [False, True])
def test_case_T10_active_example_authorized_profiles(bench, key, example):
    story, create, _, sent = bench
    base, ext = create(key)
    job = story.bind(replace(base, external=ext if example else None))
    packet = story.gateway.prepare(job)
    reviewed = review(story, job)
    assert reviewed.job.review_items == ((job, packet),)
    assert packet.compiled.usage.input_tokens == packet.wire.input_bound == len(packet.wire.body)
    assert job.profile.variant is example
    assert job.profile.template == packet.compiled.template.digest
    assert packet.wire.route.model == (
        PRO if current_plan() == "deepseek" else ARGON if key.card == "W04" else CARBON
    )
    assert packet.wire.stream == (key.card == "W04")
    body = json.loads(packet.wire.body)
    if current_plan() == "deepseek":
        system, message = (entry["content"] for entry in body["messages"])
    else:
        system = body["systemInstruction"]["parts"][0]["text"]
        message = body["contents"][0]["parts"][0]["text"]
    assert (load_registry().cards["L08"].text in system) == example
    assert ("从哪个动作转折？" in message) == ("灯亮。" in message) == example
    assert "小桥外" not in message and "收伞" not in message
    assert system in reviewed.job.blocks[3].text and message in reviewed.job.blocks[3].text
    assert tuple(b for b in packet.compiled.manifest if b.scope == "visible") == tuple(
        b for b in packet.compiled.manifest if b in base.blocks
    )
    if example:
        (source,) = [b.source for b in packet.compiled.manifest if b.scope == "external"]
        assert source.source.domain is Domain.EXTERNAL
    assert not sent


@pytest.mark.parametrize("key", KEYS)
def test_case_T10_active_example_composer_and_budget(bench, key):
    story, create, _, sent = bench
    job, ext = create(key)
    plain = story.bind(job)
    grant = ext.selections[0].grant
    ref = Ref("a" * 64, 1, grant.catalog)
    receipt = Link(ref, "b" * 64, "c" * 64, (original.MID,), True, None)
    base = next((b.source for b in job.blocks if b.slot == "本案"), None)
    target = Target(plain, ref.request, (Offer(ref, grant),), original=base, focus="对白")
    composer = Composer(
        story.gateway.authority, resolve=lambda *_: target, learned=lambda _: (receipt,)
    )
    example = composer.prepare(job.request, key)
    assert example.job.profile.variant
    packet = story.gateway.prepare(example.job)
    example.verify(packet)
    assert example == composer.recheck(example)
    assert review(story, example.job).job.review_items[0][1] == packet
    clean = composer.prepare(job.request, key, withdraw=True)
    assert clean.job == plain
    with pytest.raises(ValueError, match="stale_approval"):
        composer.prepare(job.request, key, withdraw=True, approved=example.fingerprint)

    expected = story.gateway.prepare(plain)
    usage = expected.compiled.usage
    size = usage.input_tokens + usage.output
    window = max(size * 20 // 19 + 1, size + (3000 if key.card == "W04" else 0))
    budget = Budget(effective_limit=window)
    candidate = replace(job, external=ext, budget=budget)
    selected = story.bind(candidate)
    assert selected.profile == plain.profile and selected.external is None
    trimmed = story.gateway.prepare(selected)
    assert trimmed.frozen == expected.frozen and trimmed.wire == expected.wire
    assert trimmed.compiled.usage.input_tokens == trimmed.wire.input_bound == len(trimmed.wire.body)
    assert not trimmed.compiled.reading and "L08" not in trimmed.compiled.template.parts
    assert not ({"阅读问题", "外部范例"} & {b.slot for b in trimmed.compiled.manifest})
    assert "灯亮。" not in trimmed.compiled.user and "从哪个动作转折？" not in trimmed.compiled.user
    assert review(story, selected).expected != review(story, example.job).expected
    assert not sent


def test_case_T10_active_example_wrong_profile_receiver_or_range(bench):
    story, create, _, sent = bench
    base, ext = create(KEYS[0])
    job = replace(base, external=ext)
    plain = story.bind(base)
    learned = story.bind(job)
    for candidate in (
        replace(learned, profile=plain.profile),
        replace(plain, profile=learned.profile),
    ):
        with pytest.raises(PermissionError):
            story.bind(candidate)
        with pytest.raises(PermissionError, match="profile_packet"):
            story.gateway.prepare(candidate)
    wrong = replace(ext, use=replace(ext.use, receiver=story.receivers["P07"]))
    with pytest.raises(ValueError, match="wrong_use"):
        story.bind(replace(job, external=wrong))
    extra = replace(ext, selections=(Selection(ext.selections[0].grant, original.FULL),))
    with pytest.raises(ValueError, match="not_permitted"):
        story.bind(replace(job, external=extra))
    assert not sent


@pytest.mark.parametrize("withdraw", [False, True])
def test_case_T10_active_example_w01_approval_changes_and_fences(bench, withdraw):
    story, create, ledger, sent = bench
    base, ext = create(KEYS[0])
    gw = story.gateway

    def claim(n):
        req = base.request
        return gw.service.claim(
            n, "执行", LogicalKey(f"{req.book_id}.task", req.run_id, "root", "turn", "main", n)
        )

    story.probe("W01", send=True)
    story.probe("W04", send=True)
    original_job = story.bind(replace(base, external=ext))
    first = review(story, original_job)
    first.submit(gw, claim(18))
    packet = first.job.review_items[0][1]
    gw.approval.require(original_job, packet)
    lease = claim(19)

    def send(job, pin):
        return gw.dispatch(
            job,
            lease,
            expected=pin,
            check=lambda text: text == "春雨",
            write=lambda c, h, value, ref: Change(h, (RecordRef(h.book_id, "候选", 19, 1),)),
        )

    no_question = story.bind(replace(base, external=replace(ext, question=None)))
    kept = gw.prepare(no_question)
    assert kept.compiled.reading == packet.compiled.reading
    assert kept.frozen != packet.frozen and "【阅读问题】" not in kept.compiled.user
    with pytest.raises(PermissionError, match="request_changed"):
        send(no_question, packet.frozen.fingerprint)
    with pytest.raises(PermissionError, match="missing_approval"):
        send(no_question, kept.frozen.fingerprint)

    grant = ext.selections[0].grant
    changed = replace(ext, selections=(Selection(grant, Window(3, 0, 3, 4)),))
    revised = story.bind(replace(base, external=changed))
    second = gw.prepare(revised)
    assert packet.frozen != second.frozen and packet.compiled.user != second.compiled.user
    with pytest.raises(PermissionError, match="request_changed"):
        send(revised, packet.frozen.fingerprint)
    with pytest.raises(PermissionError, match="missing_approval"):
        send(revised, second.frozen.fingerprint)
    ledger.revoke(grant)
    with pytest.raises(RightsError, match="permission_inactive"):
        send(original_job, packet.frozen.fingerprint)
    successor = replace(grant, revision=grant.revision + 1)
    ledger.issue(successor)
    renewed = story.bind(
        replace(base, external=replace(ext, selections=(Selection(successor, original.MID),)))
    )
    current = gw.prepare(renewed)
    assert current.wire == packet.wire and current.frozen != packet.frozen
    with pytest.raises(PermissionError, match="missing_approval"):
        send(renewed, current.frozen.fingerprint)
    assert len(sent) == 3 and gw.service.latest(19) is None
    revised_reading = story.bind(
        replace(
            base, external=replace(changed, selections=(Selection(successor, Window(3, 0, 3, 4)),))
        )
    )
    fresh = story.bind(base) if withdraw else revised_reading
    new = gw.prepare(fresh)
    with pytest.raises(PermissionError, match="missing_approval"):
        send(fresh, new.frozen.fingerprint)
    last = review(story, fresh, 17)
    last.submit(gw, claim(17))
    delivery = send(fresh, new.frozen.fingerprint)
    assert delivery.fingerprint == original.sha(new.frozen.data)
    assert sent[-1] == json.loads(new.frozen.data)
    assert "灯亮。" not in sent[-2]["body"] and "灯亮。" not in sent[-1]["body"]
    assert ("外部范例" in sent[-1]["body"]) == (not withdraw)


def test_case_T10_active_example_dynamic_slots_and_binding(bench):
    from novel.library.reading.protocol import Batch
    from ops.g16_gateway import _STAGES

    story, create, _, sent = bench
    job, _ = create(RoundKey("P05"))
    source = load_registry()
    gw = story.gateway

    def attach(name):
        (slot,) = source.rounds[RoundKey(name)].required
        block = Block(slot, "核准依据。", RecordRef(job.request.book_id, "任务", 99, 1))
        return replace(job, reviewer=None, blocks=(*job.blocks, block), addons=(name,))

    plain = story.bind(replace(job, reviewer=None))
    special = story.bind(attach("S01"))
    assert gw.prepare(plain).compiled.template.parts == ("B01", "P05")
    assert gw.prepare(special).compiled.template.parts == ("B01", "P05", "S01")
    assert plain.profile.slot != special.profile.slot
    with pytest.raises(PermissionError, match="unbound_profile"):
        story.bind(attach("S02"))
    with pytest.raises(PermissionError, match="profile_packet"):
        gw.prepare(replace(special, profile=plain.profile))
    endpoint = gw.config.endpoints[0]
    for key, model in [
        (RoundKey("L02"), _STAGES["L02"][RoundKey("L02")]),
        (RoundKey("L06", "batch"), Batch),
    ]:
        role = Role(ReplySchema(key, model), "summary", replace(job.receiver, role=key.card))
        base = role.profile(gw.service, "replay", endpoint)
        focused = replace(role, focus="双向关系").profile(gw.service, "replay", endpoint)
        assert base.slot != focused.slot and base.mode == focused.mode
        story.registry.freeze(base, 1, authorization="1" * 64)
        story.registry.freeze(focused, 1, authorization="2" * 64)
        with pytest.raises(PermissionError, match="invalid_template"):
            story.registry.freeze(replace(focused, template="a" * 64), 1, authorization="3" * 64)
    assert not sent


@pytest.mark.parametrize("key", KEYS[:2])
def test_case_T02_active_example_question_is_optional_before_dropping_text(bench, key):
    story, create, ledger, sent = bench
    job, ext = create(key)
    grant = ext.selections[0].grant
    # A short optional summary only fits again once the longer question is gone.
    summary = Block(
        "本书原段", "略。", RecordRef(job.request.book_id, "前情", 93, 1), trim="summary"
    )
    original_job = job
    job = replace(job, blocks=(*job.blocks, summary))
    whole, short = Window(2, 1, 3, 4), Window(3, 0, 3, 4)
    ref = Ref("a" * 64, 1, grant.catalog)
    receipt = Link(ref, "b" * 64, "c" * 64, (whole,), True, short)
    target = Target(story.bind(job), ref.request, (Offer(ref, grant),), focus="对白")
    composer = Composer(
        story.gateway.authority, resolve=lambda *_: target, learned=lambda _: (receipt,)
    )

    def prepare():
        package = composer.prepare(job.request, key)
        packet = story.gateway.prepare(package.job)
        package.verify(packet)
        assert review(story, package.job).job.review_items[0][1] == packet
        assert package == composer.recheck(package)
        return package

    asked = prepare()
    assert asked.job.external.question and "【阅读问题】" in asked.compiled.user
    target = replace(target, focus="")
    direct = prepare()
    assert direct.job.external.question is None and "【阅读问题】" not in direct.compiled.user
    assert asked.compiled.reading == direct.compiled.reading
    assert asked.fingerprint != direct.fingerprint
    with pytest.raises(RightsError, match="stale_approval"):
        composer.recheck(asked)

    usage = direct.compiled.usage
    limit = usage.input_tokens + usage.output + 3000
    tight = replace(job, budget=Budget(effective_limit=limit))
    # A caller offering a single complete scene directly has the same T02 fallback as G12.
    offered = story.bind(replace(tight, external=asked.job.external))
    assert offered.external == direct.job.external
    target = replace(target, job=story.bind(tight), focus="对白")
    fitted = prepare()
    assert fitted.job == offered and fitted.compiled.user == direct.compiled.user
    assert fitted.compiled.user.endswith("本书材料接缝")
    assert fitted.compiled.reading.selections == (Selection(grant, whole),)

    assert summary in fitted.compiled.manifest
    # Force the complete scene to miss by a byte even without that summary.
    minimal = compile_material(original_job, direct.job.external).usage
    tighter = replace(
        job, budget=Budget(effective_limit=minimal.input_tokens + minimal.output + 3000 - 1)
    )
    target = replace(target, job=story.bind(tighter))
    compact = prepare()
    assert compact.compiled.reading.selections == (Selection(grant, short),)
    assert compact.compiled.reading.citations[0].quote == "甲停步。"
    assert "灯亮。" not in compact.compiled.user and "L08" in compact.compiled.template.parts
    with pytest.raises(RightsError, match="outside_receipt"):
        replace(receipt, compact=original.FULL)
    receipt = replace(receipt, compact=None)
    plain = prepare()
    assert not plain.links and plain.job.external is None and plain.compiled.reading is None
    assert plain.compiled.template.parts == ("B02", "W04")
    assert "阅读问题" not in plain.compiled.user and "外部范例" not in plain.compiled.user
    # Withdrawing the whole example also leaves room to restore the summary.
    assert summary in plain.compiled.manifest
    assert compile_material(tighter, asked.job.external) == plain.compiled
    ledger.revoke(grant)
    with pytest.raises(RightsError, match="permission_inactive"):
        composer.recheck(plain)
    clean = composer.prepare(job.request, key, withdraw=True)
    assert clean.job == plain.job and clean.compiled == plain.compiled
    assert not sent


def test_case_T02_active_example_merge_needs_changes_or_reading(bench):
    from novel.learning.compose import KeepOriginal
    from novel.prompts.compile import CompileError, compile_prompt

    story, create, _, sent = bench
    key = KEYS[2]
    job, ext = create(key)
    blocks = tuple(b for b in job.blocks if b.slot != "获准变化或阅读材料")
    bare = replace(job, blocks=blocks)
    origin = next(b.source for b in blocks if b.slot == "本案")
    grant = ext.selections[0].grant
    ref = Ref("a" * 64, 1, grant.catalog)
    receipt = Link(ref, "b" * 64, "c" * 64, (original.MID,), True, None)
    target = Target(bare, ref.request, (Offer(ref, grant),), original=origin)
    composer = Composer(
        story.gateway.authority, resolve=lambda *_: target, learned=lambda _: (receipt,)
    )
    assert composer.prepare(job.request, key).compiled.reading
    with pytest.raises(KeepOriginal):
        composer.prepare(job.request, key, withdraw=True)
    with pytest.raises(CompileError, match="missing_original"):
        compile_prompt(
            job.request,
            RoundKey("L06", "batch"),
            (),
            receiver=replace(job.receiver, role="L06"),
            purpose="summary",
            cutoff=0,
            moment=1,
        )
    assert not sent
