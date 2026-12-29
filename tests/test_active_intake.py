"""Long commission on the frozen development plan. Real intake and dispatch, synthetic replies."""

import json
from contextlib import contextmanager
from dataclasses import replace

import pytest

from novel.book import extract
from novel.book.intake import analysis
from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import DispatchError, Gateway
from novel.gateway.dispatch.authority import Authority
from novel.planning.book.materials import specification
from novel.prompts import RoundKey, load_registry
from novel.prompts.routes import FLASH, PRO
from novel.workflow.lease import LeaseService
from ops.story_gateway import assemble, standard_roles
from tests.test_commission_extract import FIRST, SECOND, THIRD, answer, entry, meter
from tests.test_gemini_wire import TEMPLATE
from tests.test_lease import Clock
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline
SUGGESTION = "不妨让沈禾借船。"
OPENING = FIRST.replace("阴。", SUGGESTION, 1)


def replay_config(tmp_path, plan):
    path = tmp_path / f"{plan}.toml"
    source = TEMPLATE.with_name(f"{plan}.example.toml").read_text()
    path.write_text(source.replace("budget_fen = 0", "budget_fen = 1000"))
    return config.load_config(path, target_chars=1_500_000, environ={})


@pytest.fixture
def commission(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    cfg = replay_config(tmp_path, "deepseek")
    assert cfg.model_plan == "deepseek" and cfg.gateway.replay and not cfg.gateway.outbound
    outline, listing = tmp_path / "book.txt", tmp_path / "files.json"
    outline.write_bytes((OPENING + "\r\n" + SECOND).encode())
    listing.write_text('["setting.txt"]')
    (tmp_path / "setting.txt").write_text(THIRD)
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )

    def submit(**options):
        return intake.submit(
            cfg,
            "委托",
            outline,
            listing,
            tmp_path / "output",
            form="长篇",
            viewpoint="沈禾限知",
            runtime=rt,
            **options,
        )

    with cfg.activate():
        yield cfg, rt, submit


@pytest.mark.parametrize("explicit", [False, True])
def test_case_D01_active_size_provenance_and_frozen_long_book(commission, explicit, tmp_path):
    cfg, rt, submit = commission
    options = {"target_chars": 1_500_000} if explicit else {}
    accepted = submit(**options)
    assert submit(**options) == accepted
    book = accepted["book_id"]
    assert intake.resume(cfg, book, runtime=rt)["last_chapter"] == 0
    with book_database(cfg, book) as db:
        fixed = db.read(lambda c: analysis(c, book))
        assert fixed.template == load_registry().resolve(RoundKey("I01")).digest
        assert fixed.route.model == FLASH and fixed.budget_fen == 1000
        assert db.read(lambda c: c.execute("SELECT count(*) FROM tasks").fetchone()[0]) == 1
        row = db.read(
            lambda c: c.execute("SELECT manifest,input_sha256 FROM submissions").fetchone()
        )
        data = json.loads(row["manifest"])
        spec = specification(row)
        assert spec["target_chars"] == 1_500_000 and spec["chapters"] is None
        assert spec["form"] == "长篇" and spec["viewpoint"] == "沈禾限知"
        assert spec["choices"]["target_chars"] == ("submit" if explicit else "config")
        assert [f["name"] for f in data["files"]] == ["book.txt", "setting.txt"]
        assert set(spec) == {"target_chars", "chapters", "viewpoint", "choices", "form"}
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        submit(**({} if explicit else {"target_chars": 1_500_000}))
    with pytest.raises(intake.IntakeError, match="changed_configuration"):
        intake.resume(replace(cfg, budget_fen=999), book, runtime=rt)
    other = replay_config(tmp_path, "gemini")
    with pytest.raises(intake.IntakeError, match="changed_configuration"):
        intake.resume(other, book, runtime=rt)


@pytest.mark.parametrize("response", ["repair", "length", "unbilled", "unknown"])
def test_case_D02_active_two_batch_restart(commission, monkeypatch, active_evidence, response):
    cfg, rt, submit = commission
    book = submit(target_chars=1_500_000)["book_id"]
    who = Receiver("I01", "deepseek", "cn", 3600, True, True)
    roles = tuple(r for r in standard_roles(who) if r.schema.key == RoundKey("I01"))
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    calls = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
            assert packet.compiled.template.parts == (
                ("B01", "I01", "B04") if packet.correction else ("B01", "I01")
            )
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            body = json.loads(envelope["body"])
            route = roles[0].schema.route
            assert body["model"] == FLASH and body["max_tokens"] == route.max_output
            assert body["stream"] is False and body["response_format"] == {"type": "json_object"}
            assert body["reasoning_effort"] == route.reasoning == "low"
            assert body["thinking"]["type"] == "enabled"
            ctx = envelope["context"]
            assert envelope["locator"]["card"] == "I01"
            assert ctx["scope"] == "replay" and ctx["snapshot"]["book_id"] == book
            calls.append(fingerprint)
            finish = "stop"
            usage = meter(350, 80)
            if len(calls) == 1:
                assert ctx["purpose"] == "probe"
                text = encode({"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}).decode()
            else:
                assert ctx["purpose"] == "summary"
                batch = 1 if len(calls) == 2 else 2
                reply = answer(batch)
                if batch == 1:
                    reply["条目"].append(entry(3, 1, SUGGESTION, "可选办法", "借船"))
                    reply["段落覆盖"][0]["条目序号"].append(3)
                text = encode(reply).decode()
                if len(calls) <= 3:
                    message = body["messages"][1]["content"]
                    assert all(item in message for item in (OPENING, SECOND, THIRD))
                    assert "试读停点" not in message
                if len(calls) == 3:
                    if response == "unknown":
                        raise ConnectionError("uptake_unknown")
                    if response in ("length", "unbilled"):
                        finish, text = "length", ""
                        usage = meter(350, route.max_output)
                        if response == "unbilled":
                            del usage["prompt_cache_miss_tokens"]
                        usage["completion_tokens_details"] = {"reasoning_tokens": route.max_output}
                    else:
                        text = "```json\n" + text + "\n```"
                if len(calls) > 3:
                    link = "reread_of" if response == "length" else "correction_of"
                    assert len(calls) == 4 and ctx[link] == calls[2]
            frame = event(FLASH, text, finish, stream=False, usage=usage)
            return (encode(frame | {"id": f"synthetic{len(calls)}"}),)

    @contextmanager
    def reader():
        with book_database(cfg, book) as db, catalog_database(cfg) as cat:
            service = LeaseService(db, rt)
            account = Accounting(Ledger(cat, rt), policies)
            story = assemble(
                cfg, service, Authority(lambda *_: "c" * 64), account, roles, replay=Tape()
            )
            story.probe("I01", send=True)
            yield extract.Extraction(
                story.gateway,
                book_store(cfg, book),
                who,
                profile=story.profiles["I01"],
                batch_budget=7000,
            )

    with reader() as start:
        assert start.schedule() == (1, 2)
        first = start.execute(1)
        assert len(calls) == 2
    intake.resume(cfg, book, runtime=rt)
    with reader() as resumed:
        assert resumed.schedule() == (2,)
        assert resumed.execute(1) == first and len(calls) == 2
        if response != "repair":
            with pytest.raises(
                ConnectionError if response == "unknown" else DispatchError,
                match="uptake_unknown|truncated",
            ):
                resumed.execute(2)
            rt.clock.seconds += 100
            resumed.service.recover()
            with pytest.raises(DispatchError, match="reconcile_required|truncated"):
                resumed.execute(2)
            assert resumed.pending() == (2,) and len(calls) == 3
            with pytest.raises(ValueError, match="incomplete_extraction"):
                resumed.db.read(lambda c: extract.results(c, book))
            rt.clock.seconds += 100
            resumed.service.recover()
            if response == "unknown":
                with pytest.raises(DispatchError, match="reread_source"):
                    resumed.execute(2, reread_length=True)
                assert len(calls) == 3
                return
            if response == "unbilled":

                def held():
                    with catalog_database(cfg) as cat:
                        return Ledger(cat, rt).balance(book).held

                before = held()
                assert before > 0
                with pytest.raises(DispatchError, match="unreconciled"):
                    resumed.execute(2, reread_length=True)
                assert len(calls) == 3 and resumed.pending() == (2,)
                assert held() == before
                return
        assert (
            resumed.execute(2, reread_length=response == "length") != first
            and not resumed.pending()
        )
        assert resumed.execute(2, reread_length=response == "length") != first and len(calls) == 4
        a, b = resumed.db.read(lambda c: extract.results(c, book))
        assert len(calls) == 4 and (a.attempt, b.attempt) == (1, 2)
        assert a.model == b.model == FLASH
        assert [(i.local_no, i.state) for i in a.candidates] == [
            (1, "待办"),
            (2, "待办"),
            (3, "候选"),
        ]
        assert a.candidates[-1].item.类别 == "可选办法"
        assert a.candidates[-1].item.适用时点或章位.叙述章位 == "未说明"
        assert b.coverage[0].段号 == 3 and b.coverage[0].条目序号 == []
        assert b.candidates[0].item.类别 == "禁令" and b.candidates[0].evidence[0].paragraph == 2


@pytest.mark.parametrize("single", [False, True])
def test_case_D02_active_road_first_batch_only(commission, monkeypatch, active_evidence, single):
    from ops import story_serial as serial
    from tests.test_story_baseline import frames

    cfg, rt, _ = commission
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    calls = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            purpose = envelope["context"]["purpose"]
            calls.append(purpose)
            assert envelope["locator"]["card"] == "I01"
            body = json.loads(envelope["body"])
            assert body["model"] == FLASH
            if purpose == "probe":
                reply = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                assert "罗峥" in body["messages"][1]["content"]
                reply = frames()[len(calls) - 1][1]
                if single:
                    reply["段落覆盖"] = reply["段落覆盖"][:1]
                    reply["条目"] = reply["条目"][:1]
            frame = event(FLASH, encode(reply).decode(), "stop", stream=False, usage=meter(350, 80))
            return (encode(frame | {"id": f"synthetic{len(calls)}"}),)

    with catalog_database(cfg) as cat:
        account = Accounting(Ledger(cat, rt), policies)
        tape = Tape()
        info = serial.run(cfg, account, single=single, replay=tape)
        assert not calls and info["remaining"][0] == 1
        first = serial.run(cfg, account, single=single, replay=tape, send=True)
        assert first["remaining"] == info["remaining"][1:]
        assert serial.run(cfg, account, single=single, replay=tape, send=True) == first
        assert calls == ["probe", "summary"]
        with pytest.raises(PermissionError, match="incomplete_extraction"):
            serial.run(cfg, account, single=single, replay=tape, send=True, through="D06")
        assert calls == ["probe", "summary"]
        path = cfg.run_dir / serial.road._request(single, False, True) / "大纲.txt"
        path.write_text("其他文本")
        with pytest.raises(PermissionError, match="changed_road"):
            serial.run(cfg, account, single=single, replay=tape, send=True)
        assert len(calls) == 2


def test_case_D02_registered_book_does_not_grant_outbound_or_cross_identity(commission):
    from types import SimpleNamespace

    from ops import story_serial

    cfg, rt, submit = commission
    book = submit()["book_id"]

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected_transport")

    forbidden.runtime = rt
    with catalog_database(cfg) as cat:
        limits = Limits(50, 2_000_000, 100, 4_000_000)
        policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
        meter = Accounting(Ledger(cat, rt), policies)
        with pytest.raises(PermissionError, match="registered_replay_only"):
            story_serial.run(
                SimpleNamespace(space="live"), meter, book_id=book, permit=object(), send=True
            )
        with pytest.raises(PermissionError, match="registered_replay_only"):
            story_serial.run(cfg, meter, book_id=book, single=True, replay=forbidden)
        with pytest.raises(intake.IntakeError, match="not_found"):
            story_serial.run(cfg, meter, book_id=book + "1", replay=forbidden)
        with pytest.raises(intake.IntakeError, match="changed_configuration"):
            story_serial.run(replace(cfg, budget_fen=999), meter, book_id=book, replay=forbidden)
        assert (
            story_serial.run(cfg, meter, book_id=book, replay=forbidden)["stage"] == "D02_pending"
        )


@pytest.mark.parametrize("form", [None, "超长篇", "独立故事单元"])
def test_case_D02_registered_resume_truncated_once_without_resubmitting(
    commission, tmp_path, form, monkeypatch, active_evidence
):
    from ops import story_serial
    from tests import test_story_intake as script

    cfg, rt, _ = commission
    outline, listing = tmp_path / "赴约.txt", tmp_path / "附件.json"
    outline.write_text(script.FIRST + script.SECOND + "\n" + script.book.QUOTE)
    listing.write_text("[]")

    def register(label, value):
        return intake.submit(
            cfg,
            label,
            outline,
            listing,
            tmp_path / label,
            form=value,
            target_chars=12000 if value == "独立故事单元" else None,
            runtime=rt,
        )["book_id"]

    book = register("单元委托" if form == "独立故事单元" else "长篇委托", form)
    short = register("短篇委托", "短篇")
    calls = []
    send = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
        return send(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def expect(self, card, mode, value, *required):
            if card == "I01":
                self.answer = value

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            context = envelope["context"]
            assert context["snapshot"]["book_id"] == book and envelope["locator"]["card"] == "I01"
            usage = meter(350, 80)
            finish = "stop"
            if context["purpose"] == "probe":
                text = encode({"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}).decode()
            elif not calls:
                calls.append(fingerprint)
                finish, text = "length", ""
                maximum = json.loads(envelope["body"])["max_tokens"]
                usage = meter(350, maximum)
                usage["completion_tokens_details"] = {"reasoning_tokens": maximum}
            else:
                assert len(calls) == 1 and context["reread_of"] == calls[0]
                calls.append(fingerprint)
                text = encode(self.answer).decode()
            frame = event(FLASH, text, finish, stream=False, usage=usage)
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    tape = Tape()
    script.commission(tape)
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    with catalog_database(cfg) as cat:
        account = Accounting(Ledger(cat, rt), policies)

        def run(target, **options):
            return story_serial.run(
                cfg, account, book_id=target, replay=tape, send=True, through="I01", **options
            )

        with pytest.raises(PermissionError, match="long_story_required"):
            run(short)
        with pytest.raises(DispatchError, match="truncated"):
            run(book)
        rt.clock.seconds += 100
        with book_database(cfg, book) as db:
            LeaseService(db, rt).recover()
        assert run(book, reread_length=1)["stage"] == "D02"
        assert run(book)["stage"] == "D02" and len(calls) == 2


def test_case_D02_live_commission_requires_bound_scope(tmp_path):
    from ops.story_serial import _check_release

    pin = tmp_path / "release.toml"
    info = dict(book="b17", subject="test", manifest="a" * 64, permit="b" * 64)
    scope = "synthetic"
    with pytest.raises(PermissionError, match="commission_not_released"):
        _check_release(pin, scope, **info)

    def issue(**changes):
        pin.write_text(
            "".join(f'{k}="{v}"\n' for k, v in (info | {"scope": scope} | changes).items())
        )

    issue()
    _check_release(pin, scope, **info)
    for key in info:
        issue(**{key: "different"})
        with pytest.raises(PermissionError, match="commission_not_released"):
            _check_release(pin, scope, **info)
    issue()
    for other in ("confirmed", None, "arbitrary"):
        with pytest.raises(PermissionError, match="commission_not_released"):
            _check_release(pin, other, **info)
    issue(scope="confirmed")
    _check_release(pin, "confirmed", **info)
    issue(scope="arbitrary")
    with pytest.raises(PermissionError, match="commission_not_released"):
        _check_release(pin, "arbitrary", **info)


def test_case_D02_complete_item_survives_soft_budget(commission, tmp_path):
    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_text("天黑了。有人来敲门。屋里没点灯。\n客人等了半夜。")
    book = submit()["book_id"]
    limits = Limits(50, 2_000_000, 100, 4_000_000)

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected_transport")

    forbidden.runtime = rt
    with book_database(cfg, book) as db, catalog_database(cfg) as cat:
        service = LeaseService(db, rt)
        policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
        meter = Accounting(Ledger(cat, rt), policies)
        who = Receiver("I01", "deepseek", "cn", None, True, True)
        roles = tuple(r for r in standard_roles(who) if r.receiver.role == "I01")
        story = assemble(
            cfg, service, Authority(lambda *_: "c" * 64), meter, roles, replay=forbidden
        )
        worker = extract.Extraction(
            story.gateway,
            book_store(cfg, book),
            who,
            profile=story.profiles["I01"],
            batch_budget=740,
        )
        assert worker.schedule() == (1, 2, 3)
        assert worker.schedule() == (1, 2, 3)
