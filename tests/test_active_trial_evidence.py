"""A replayed approval and the recorded template must each bind the chosen W04 trial."""

import json
from dataclasses import replace

import pytest

from novel.core.runtime import LogicalKey
from novel.gateway.profiles.registry import ProfileError
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry, routes
from ops.story_gateway import Role, standard_roles
from ops.tasks import audit
from tests import test_active_examples as examples

pytestmark = pytest.mark.offline
TRIAL = RoundKey("W04", "trial")


def test_case_T04_active_trial_packets_and_approval(tmp_path, monkeypatch, active_evidence):
    def roles(who):
        yield from standard_roles(who)
        yield Role(ReplySchema(TRIAL), "writer", replace(who["deepseek"], role="W04"), stream=True)

    # Extend only the synthetic book fixture with an explicitly selected OFF trial.
    monkeypatch.setattr(examples, "standard_roles", roles)
    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True) as (
        story,
        create,
        _,
        tape,
    ):
        gateway = story.gateway
        writer = create(RoundKey("W04"))[0]
        req = replace(writer.request, branch="trial")
        off = story.bind(replace(writer, request=req, schema=ReplySchema(TRIAL)))
        original = gateway.prepare(off)
        route = replace(off.profile.route, reasoning="high")
        digest = load_registry().resolve(TRIAL, route=route).digest
        high = replace(
            off,
            schema=ReplySchema(TRIAL, route=route),
            profile=replace(off.profile, route=route, template=digest),
        )
        # Compare two compiled packets, without binding or sending HIGH in the OFF book.
        changed = gateway._routes[off.profile].prepare(high)
        with pytest.raises(PermissionError, match="unbound_profile"):
            gateway.prepare(high)
        assert original.compiled.user == changed.compiled.user
        assert original.compiled.system == changed.compiled.system
        assert original.frozen.fingerprint != changed.frozen.fingerprint
        assert off.profile.mode != high.profile.mode
        for packet, mode in ((original, "disabled"), (changed, "enabled")):
            body = json.loads(packet.wire.body)
            assert body["model"] == routes.PRO and body["stream"] and body["max_tokens"] == 16384
            assert body["thinking"] == {"type": mode}
            if mode == "enabled":
                assert body["reasoning_effort"] == "high"
            else:
                assert "reasoning_effort" not in body

        # Both variants can be compiled. Only the ordinary OFF trial may be bound here.
        with pytest.raises(ProfileError, match="migration_required"):
            story.registry.freeze(high.profile, 1, authorization="b" * 64)
        story.probe("W01", send=True)
        claim = LogicalKey(f"{req.book_id}.task", req.run_id, "root", "turn", "trial", 18)
        examples.review(story, off).submit(gateway, gateway.service.claim(18, "执行", claim))
        gateway.approval.require(off, original)
        with pytest.raises(PermissionError, match="missing_approval"):
            gateway.approval.require(high, changed)
        assert len(tape) == 2  # Synthetic W01 probe and approval only.
        for packet in (original, changed):
            active_evidence(packet.compiled, packet.wire)


def test_case_U10_active_trial_recovery_and_crossed_modes():
    registry = load_registry()
    base = registry.resolve(TRIAL)
    high = registry.resolve(TRIAL, route=replace(base.route, reasoning="high"))
    off_row, high_row = [audit.observe_template(t) for t in (base, high)]
    assert off_row["reasoning"] == "off" and high_row["reasoning"] == "high"
    assert off_row["template"] != high_row["template"]
    assert audit.observe_template(base) == json.loads(json.dumps(off_row))
    assert audit.observe_template(high) == json.loads(json.dumps(high_row))


def test_case_U10_active_trial_cannot_change_other_routes_or_limits():
    registry = load_registry()
    for key in (
        RoundKey("W04"),
        RoundKey("W04", "continue"),
        RoundKey("V04"),
        RoundKey("V04", "trial"),
    ):
        template = registry.resolve(key)
        altered = replace(template.route, reasoning="high")
        with pytest.raises(ValueError):
            registry.resolve(key, route=altered)
        with pytest.raises(ValueError):
            audit.observe_template(replace(template, route=altered))
    base = registry.resolve(TRIAL)
    for change in (
        dict(model=routes.FLASH),
        dict(reasoning="max"),
        dict(max_output=8192),
        dict(format="json_object"),
    ):
        with pytest.raises(ValueError):
            audit.observe_template(replace(base, route=replace(base.route, **change)))


def test_case_T10_active_pro_trials_with_and_without_examples(
    tmp_path, monkeypatch, active_evidence
):
    from novel.bootstrap import config
    from novel.bootstrap.database import book_database
    from novel.core.material import Request
    from novel.core.rights import Action, RightsError, Rule, Selection, Use
    from novel.gateway.dispatch.authority import Authority
    from novel.prompts.compile import External
    from novel.workflow.lease import LeaseService
    from novel.writing import receive
    from ops.flash_voice import setup
    from ops.story_gateway import assemble, voice_roles
    from ops.voice_samples import SAMPLES
    from tests import test_rights as original
    from tests.test_active_approval_receive import TEXT, claim

    sample = SAMPLES[1]
    assert sample.scene.chapter > 1
    with examples.registered(tmp_path, monkeypatch, "deepseek") as (base, _, _, base_tape):
        cfg = config.load_config(tmp_path / "deepseek.toml", environ={})
        current = base.gateway.committer.current()
        meter, _ = base.gateway.billing(RoundKey("W04"), base.profiles["W04"])
        was = meter.ledger.balance(current.book_id)
        messages = {}

        for n, (high, example) in enumerate(
            ((False, False), (True, False), (False, True), (True, True))
        ):
            book = f"DeepSeekVoice_{n:032x}"
            folder = tmp_path / book
            folder.mkdir()
            index, pin = original.bundle(folder / "pack")
            reader, ledger = original.reader(folder, (pin,))
            reader = replace(reader, subject=cfg.subject, project=book)
            tape = _voice_transport(base)
            with book_database(cfg, book) as db:
                svc = LeaseService(db, tape.runtime)
                snap = setup(svc, sample)
                auth = Authority(lambda *_: "a" * 64, reader)
                who = base.receivers["W04"]
                roles = voice_roles(who, high=high, example=example)
                story = assemble(cfg, svc, auth, meter, roles, replay=tape)
                gw = story.gateway
                with pytest.raises(ProfileError, match="profile_changed"):
                    assemble(
                        cfg,
                        svc,
                        auth,
                        meter,
                        voice_roles(who, high=not high, example=example),
                        replay=tape,
                    )
                with pytest.raises(PermissionError, match="trial_scope"):
                    assemble(cfg, svc, auth, meter, roles[:1], replay=tape)
                with pytest.raises(ProfileError, match="probe_required"):
                    story.probe(TRIAL)
                story.probe("W01", send=True)
                cap = story.probe(TRIAL, send=True)
                template = load_registry().resolve(
                    TRIAL,
                    route=roles[1].schema.route,
                    external=example,
                )
                trial = story.profiles[TRIAL, template.digest]
                assert trial.isolated_trial and trial.mode == cap.mode
                assert trial.route.reasoning == ("high" if high else "off")
                assert trial.route.model == routes.PRO and trial.variant == example
                assert trial.scope.space == "replay" and trial.credential_ref is None
                assert replace(
                    trial,
                    scope=replace(trial.scope, space="live"),
                    credential_ref="novel/live/gateway/deepseek",
                ).isolated_trial
                assert not replace(trial, book_id=current.book_id).isolated_trial
                ext = None
                if example:
                    use = Use(
                        cfg.subject, book, "writer", Action.EXAMPLE, who, story.receivers["W01"]
                    )
                    grant = replace(
                        original.grant(index),
                        subject=cfg.subject,
                        project=book,
                        purpose="writer",
                        rules=tuple(
                            Rule(action, original.MID, recipient)
                            for action, recipient in use.needed()
                        ),
                    )
                    ledger.issue(grant)
                    ext = External(reader, use, (Selection(grant, original.MID),), "借哪个转折？")
                request = Request(book, "R03", 4, "write", snap, {}, branch="trial")
                draft = receive.prepare(
                    gw,
                    request,
                    sample.scene,
                    blocks=sample.blocks(book),
                    receiver=who,
                    reviewer=story.receivers["W01"],
                    viewpoint=sample.viewpoint,
                    cutoff=0,
                    moment=0,
                    external=ext,
                    profile=trial,
                )
                packet = gw.prepare(draft.job)
                active_evidence(packet.compiled, packet.wire)
                with pytest.raises(PermissionError, match="missing_approval"):
                    gw.approval.require(draft.job, packet)
                with pytest.raises(PermissionError, match="unbound_profile"):
                    base.gateway.prepare(draft.job)
                review = examples.review(story, draft.job, number=3)
                lease = claim(gw, review.job)
                altered = replace(draft.job, chapter=sample.scene.chapter + 1)
                wrong = examples.review(story, altered, number=3)
                with pytest.raises(PermissionError, match="trial_scope"):
                    wrong.submit(gw, lease)
                assert len(tape.calls) == 2 and gw.service.latest(3) is None
                review.submit(gw, lease)
                gw.approval.require(draft.job, packet)
                if example:
                    removed = replace(draft.job, external=None, profile=story.profiles[TRIAL])
                    with pytest.raises(PermissionError, match="missing_approval"):
                        gw.approval.require(removed, gw.prepare(removed))
                delivery = draft.submit(gw, claim(gw, draft.job))
                assert draft.read_trial(gw, delivery) == TEXT
                if example:
                    ledger.revoke(grant)
                    with pytest.raises(RightsError, match="permission_inactive"):
                        gw.prepare(draft.job)
                assert gw.committer.current() == snap and meter.ledger.balance(book).settled > 0
                assert len(tape.calls) == 4 and tape.calls[-1] == json.loads(packet.frozen.data)
                for w in (tape.calls[1], tape.calls[3]):
                    body = json.loads(w["body"])
                    assert body["thinking"] == {"type": "enabled" if high else "disabled"}
                    assert body.get("reasoning_effort") == ("high" if high else None)
                assert ("灯亮。" in packet.compiled.user) == example
                assert ("灯亮。" in review.job.blocks[3].text) == example
                assert "小桥外" not in packet.compiled.user
                assert not db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
                messages[high, example] = body["messages"]
        assert messages[False, False] == messages[True, False]
        assert messages[False, True] == messages[True, True]
        assert messages[False, True] != messages[False, False]
        assert not base_tape and base.gateway.committer.current() == current
        assert was == meter.ledger.balance(current.book_id)


def test_case_T10_active_seam_notice_and_approval_restart(tmp_path, monkeypatch, active_evidence):
    from novel.bootstrap import config
    from novel.bootstrap.database import book_database
    from novel.gateway.dispatch import Gateway
    from novel.workflow.lease import LeaseService
    from ops import story_seam

    original_prepare = Gateway.prepare

    def capture(self, job):
        packet = original_prepare(self, job)
        if job.purpose in ("writer", "review") and job.request.run_id == "R03":
            active_evidence(packet.compiled, packet.wire)
        return packet

    monkeypatch.setattr(Gateway, "prepare", capture)
    from tests.test_active_approval_receive import TEXT

    with examples.registered(tmp_path, monkeypatch, "deepseek") as (base, _, _, _):
        cfg = config.load_config(tmp_path / "deepseek.toml", environ={})
        meter, _ = base.gateway.billing(RoundKey("W04"), base.profiles["W04"])

        for high, carry in ((False, False), (True, False), (True, True)):
            tape = _voice_transport(base)
            with book_database(cfg, story_seam.identity(high, carry)) as db:

                def execute(tape=tape, high=high, carry=carry, **options):
                    svc = LeaseService(db, tape.runtime)
                    return story_seam.trial(
                        cfg, svc, meter, replay=tape, high=high, carry=carry, **options
                    )

                result = execute(send=True)
                assert result["state"] == "accepted" and result["mode"] == (
                    "high" if high else "off"
                )
                assert execute(read=True) == TEXT
                assert execute(send=True) == result and len(tape.calls) == 4
                for packet, card in zip(tape.calls[-2:], ["W01", "W04"], strict=True):
                    assert packet["locator"]["card"] == card
                    user = json.loads(packet["body"])["messages"][-1]["content"]
                    assert ("物件按最后状态来写" in user) is carry
                    assert all(
                        s in user
                        for s in ("今夜开船", "临时停运", "妹妹渡河", "涟漪", "还是来讨人的")
                    )
                assert not db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def _voice_transport(base):
    from tests import test_rights as original
    from tests.test_active_approval_receive import TEXT
    from tests.test_flash_wire import METER
    from tests.test_provider_response import DONE, event, sse

    class Tape:
        runtime = base.gateway.service.runtime

        def __init__(self):
            self.calls = []

        def __call__(self, raw, *, fingerprint, verified):
            packet = json.loads(raw)
            body = json.loads(packet["body"])
            assert verified and original.sha(raw) == fingerprint
            self.calls.append(packet)
            card = packet["locator"]["card"]
            index = "local" + fingerprint[:18]
            if card == "W04":
                assert body["model"] == routes.PRO and body["stream"]
                text = "春雨" if packet["context"]["purpose"] == "probe" else TEXT
                start = event(routes.PRO, text) | {"id": index}
                end = event(routes.PRO, "", "stop", usage=METER) | {"id": index}
                return sse(start), sse(end), DONE
            assert card == "W01" and body["model"] == routes.FLASH
            text = '{"条目":[{"范围":"件1","决定":"可发送"}]}'
            response = event(routes.FLASH, text, "stop", stream=False, usage=METER)
            return (json.dumps(response | {"id": index}).encode(),)

    return Tape()


@pytest.mark.parametrize("guided", [False, True])
def test_case_T10_single_scene_receipt_and_local_overlap(tmp_path, monkeypatch, guided):
    """A reviewed excerpt is not a global send grant or a comparison approval."""
    from datetime import timedelta

    from novel.bootstrap import config
    from novel.bootstrap.database import book_database
    from novel.core.rights import (
        Action,
        Grant,
        Reader,
        Receiver,
        RightsError,
        Rule,
        Selection,
        Use,
        Window,
    )
    from novel.library.ingest import Chapter, Manifest, ingest
    from novel.storage.material import LocalMaterialStore
    from novel.storage.rights import LocalLedger, LocalPackage
    from novel.workflow.lease import LeaseService
    from ops import story_seam as seam
    from ops.study_packages import Source
    from tests.test_active_approval_receive import TEXT
    from tests.test_library_ingest import EVIDENCE, permit
    from tests.test_rights import NOW, sha

    raw = ("未选的上段。\n" + TEXT + "\n未选的下段。").encode()
    pack = tmp_path / "originals"
    prepared = ingest(
        Manifest(
            "试灯",
            "自拟",
            1,
            "试灯",
            "测试",
            "本机",
            "撤回",
            EVIDENCE,
            True,
            1,
            (Chapter(1, "a", sha(raw), None),),
        ),
        {"a": raw},
        lambda k: LocalMaterialStore(pack, k, external=True),
        permit,
    )
    window = Window(2, 0, 3, len(TEXT.splitlines()[1]))
    book = seam.identity(True, example=(prepared.version, window), guided=guided)
    assert (book == seam.identity(True, example=(prepared.version, window))) is (not guided)
    assert book != seam.identity(True)
    ledger = LocalLedger(tmp_path / "ledger")
    with examples.registered(tmp_path, monkeypatch, "deepseek") as (base, _, _, _):
        cfg = config.load_config(tmp_path / "deepseek.toml", environ={})
        reader = Reader(LocalPackage(pack, (prepared.pin,)), ledger, cfg.subject, book, lambda: NOW)
        who = Receiver("W04", "deepseek", "cn", None, True, True)
        use = Use(cfg.subject, book, "writer", Action.EXAMPLE, who, replace(who, role="W01"))
        check = Use(cfg.subject, book, "review", Action.COMPARE)

        def source(u, name, rules):
            grant = Grant(
                name,
                1,
                prepared.version,
                cfg.subject,
                book,
                u.purpose,
                NOW,
                NOW + timedelta(days=1),
                EVIDENCE,
                rules,
            )
            ledger.issue(grant)
            return Source(reader, Selection(grant, window), (u,))

        rules = tuple(Rule(a, window, r) for a, r in use.needed())
        denied = source(use, "缺留存", rules)
        approved = source(
            use,
            "阅读",
            rules + tuple(Rule(Action.PROVIDER_RETENTION, window, r) for r in (who, use.reviewer)),
        )
        comparison = source(check, "本地", tuple(Rule(a, window, r) for a, r in check.needed()))
        tape = _voice_transport(base)
        meter, _ = base.gateway.billing(RoundKey("W04"), base.profiles["W04"])
        with book_database(cfg, book) as db:

            def run(example, **kwargs):
                return seam.trial(
                    cfg,
                    LeaseService(db, tape.runtime),
                    meter,
                    replay=tape,
                    high=True,
                    example=example,
                    guided=guided,
                    **kwargs,
                )

            with pytest.raises(RightsError, match="external_retention"):
                run(denied, send=True)
            with pytest.raises(PermissionError, match="trial_scope"):
                run(None, send=True)
            assert not tape.calls
            result = run(approved, send=True)
            assert result["state"] == "accepted" and result["source"]["sha256"] == sha(
                TEXT.encode()
            )
            assert result["source"]["status"] == "pending"
            assert result["source"]["block"] > 0 and TEXT not in json.dumps(
                result, ensure_ascii=False
            )
            assert result == run(approved, send=True)
            assert run(approved, read=True) == TEXT
            for entry in tape.calls[-2:]:
                user = json.loads(entry["body"])["messages"][-1]["content"]
                assert TEXT in user and "未选的" not in user
                assert seam.SAMPLE.previous.splitlines()[-1] in user
                assert ("范例不作前情" in user) is guided
            assert user.index(TEXT) < user.index(seam.SAMPLE.previous.splitlines()[0])
            assert seam.SAMPLE.rule in user and "第三人称限知" in user
            assert user.endswith(seam.SAMPLE.previous.splitlines()[-1])

            def compare():
                return seam.compare_trial(
                    cfg,
                    LeaseService(db, tape.runtime),
                    meter,
                    prepared=prepared,
                    comparison=comparison,
                    example=approved,
                    guided=guided,
                    high=True,
                    replay=tape,
                )

            findings = compare()
            assert any(h["size"] >= 12 for h in findings)
            assert TEXT not in json.dumps(findings, ensure_ascii=False)
            ledger.revoke(comparison.selection.grant)
            with pytest.raises(RightsError, match="permission_inactive"):
                compare()
            ledger.revoke(approved.selection.grant)
            with pytest.raises(RightsError, match="permission_inactive"):
                run(approved, send=True)
            assert len(tape.calls) == 4
            assert not db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
