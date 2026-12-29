"""Fixed Q01 probes, using a replay service and the production receipt boundaries."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Scope
from novel.gateway.dispatch import DispatchError, journal
from novel.gateway.dispatch.authority import Authority, Denied
from novel.gateway.profiles.registry import Registry
from novel.gateway.providers import compile_request
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from ops.flash import permit_block
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline

CHOICE = dict(
    决定="补查前情", 目标问题号="待办-1", 对象="船票", 旧事="船票交给了谁", 用途="确认谁能验票上船"
)
ANSWER = "“末班船停在芦花渡。认准船头那盏青灯。”"
PART = "风停了。门开了。刚把绳结"
ENDING = "墙根下的小毛驴打了个喷嚏。"


@pytest.fixture
def local(tmp_path):
    path = tmp_path / "q01.toml"
    path.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["probe"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(path, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    queue, seen = [], []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, verified, fingerprint):
            assert verified
            frozen = json.loads(raw)
            body = json.loads(frozen["body"])
            assert "tools" not in body and frozen["context"]["purpose"] == "probe"
            assert body["model"] == "deepseek-flash" and frozen["locator"]["attempt"] == 1
            seen.append(body)
            text, finish = queue.pop(0)
            if body["stream"]:
                usage = METER
                if finish == "length":
                    usage = dict(METER, completion_tokens=12, total_tokens=82)
                assert "response_format" not in body and body["thinking"] == {"type": "disabled"}
                row = dict(
                    id="stream",
                    model="deepseek-flash",
                    choices=[dict(delta=dict(content=text), finish_reason=finish)],
                )
                if finish and text != "风停了。门开了。刚把":
                    row["usage"] = usage
                return (b"data: " + json.dumps(row).encode() + b"\n\n",) + (
                    (b"data: [DONE]\n\n",) if finish else ()
                )
            assert (
                body["response_format"] == dict(type="json_object")
                and body["reasoning_effort"] == "low"
            )
            return (
                json.dumps(
                    dict(
                        id="choice",
                        model="deepseek-flash",
                        usage=METER,
                        choices=[
                            dict(message=dict(content=json.dumps(text)), finish_reason=finish)
                        ],
                    )
                ).encode(),
            )

    def connect(service, job):
        return replay_gateway(
            cfg,
            service,
            Authority(permit_block(job, "a" * 64)),
            replay=Tape(),
            registry=Registry(service),
        )

    def exercise(case):
        from ops.flash_seam import book

        db = Database(tmp_path / "q01.sqlite3", subject=cfg.subject, book_id=book(case))
        return db, LeaseService(db, rt)

    return exercise, connect, queue, seen


@pytest.mark.parametrize("case,value", [("choice", CHOICE), ("echo", ANSWER)])
def test_case_Q01_closed_input_and_committed_reopen(local, case, value):
    from ops.flash_seam import build, exercise

    open_db, connect, queue, seen = local
    db, svc = open_db(case)
    with db:
        assert exercise(case, svc, connect, send=False) is None and not seen
        job = build(svc.runtime.scope, case)
        gw = connect(svc, job)
        for forged in (
            replace(job, blocks=(*job.blocks[:-1], replace(job.blocks[-1], text="另一本书"))),
            replace(job, tools=("查本书",)),
            replace(job, request=replace(job.request, request_id="other")),
            replace(job, stream=not job.stream),
            replace(job, attempt=2),
        ):
            with pytest.raises(DispatchError, match="invalid_probe"):
                gw.prepare(forged)
        queue.append((value, "stop"))
        fp = exercise(case, svc, connect, send=True)
        assert (
            fp
            and exercise(case, svc, connect, send=True)
            == exercise(case, svc, connect, send=False)
            == fp
        )
        assert len(seen) == 1 and "B04" not in seen[0]["messages"][0]["content"]
        assert (
            db.read(
                lambda c: c.execute(
                    "SELECT count(*) FROM receipts WHERE operation='dispatch'"
                ).fetchone()[0]
            )
            == 1
        )
        assert not db.read(lambda c: c.execute("SELECT 1 FROM profile_capabilities").fetchone())


@pytest.mark.parametrize(
    "case,value",
    [("choice", dict(CHOICE, 目标问题号="待办-2")), ("echo", ANSWER.replace("青灯", "红灯"))],
)
def test_case_Q01_wrong_action_or_quote_is_never_retried(local, case, value):
    from ops.flash_seam import exercise

    open_db, connect, queue, seen = local
    db, svc = open_db(case)
    with db:
        queue.append((value, "stop"))
        with pytest.raises(DispatchError, match="schema_error"):
            exercise(case, svc, connect, send=True)
        with pytest.raises(PermissionError):
            exercise(case, svc, connect, send=True)
        saved = journal.load(db, svc.latest(1))
        assert len(seen) == 1 and not saved.result.reply
        assert not db.read(
            lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='dispatch'").fetchone()
        )


def test_case_Q01_length_and_resume_are_separate_bounded_attempts(local):
    from novel.gateway.budget import Accounting
    from novel.prompts.routes import allows
    from ops.flash_seam import build, exercise

    open_db, connect, queue, seen = local
    db, svc = open_db("cut")
    with db:
        assert exercise("resume", svc, connect, send=False) is None
        with pytest.raises(PermissionError):
            exercise("resume", svc, connect, send=True)
        assert not seen
        job = build(svc.runtime.scope, "cut")
        gw = connect(svc, job)
        packet = gw.prepare(job)
        assert not allows(job.schema.key, job.profile.route)
        from novel.gateway.probes.seam import eligible

        assert eligible(job.profile)
        assert job.request.book_id == "FlashSeam_dictation"
        assert not eligible(replace(job.profile, book_id="FlashSeam_cut"))
        assert "先生念道" in packet.compiled.user and packet.compiled.user.endswith("写了下来：")
        assert not eligible(replace(job.profile, purpose="writer"))
        assert not eligible(replace(job.profile, book_id="Other"))
        assert not eligible(replace(job.profile, route=replace(job.profile.route, max_output=13)))
        assert packet.compiled.usage.output == packet.wire.route.max_output == 12
        assert Accounting(None, ()).request(job, packet, 100).max_output == 12
        for item in (
            replace(packet.compiled, user="替换消息"),
            replace(packet.compiled, purpose="writer"),
        ):
            with pytest.raises(Denied):
                gw.authority.check(job.request, item)
            with pytest.raises(ValueError):
                compile_request(gw.config, item, stream=True)
        with pytest.raises(ValueError):
            compile_request(gw.config, packet.compiled, stream=False)
        queue.append((PART, "length"))
        first = exercise("cut", svc, connect, send=True)
        assert first and svc.latest(1).state == "fragment"
        assert not db.read(
            lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='dispatch'").fetchone()
        )
        wrong = build(svc.runtime.scope, "resume", "f" * 64)
        assert wrong.schema.key.mode == "continue"
        with pytest.raises(DispatchError, match="seam_predecessor"):
            connect(svc, wrong).prepare(wrong)
        queue.append((ENDING, "stop"))
        second = exercise("resume", svc, connect, send=True)
        assert second and second != first and svc.latest(2).state == "complete"
        assert exercise("resume", svc, connect, send=True) == second and not queue
        assert [b["max_tokens"] for b in seen] == [12, 16000]
        body = seen[1]["messages"][-1]["content"]
        assert body.endswith("风停了。门开了。") and "刚把绳结" not in body
        assert not db.read(lambda c: c.execute("SELECT 1 FROM writing_candidates").fetchone())


@pytest.mark.parametrize(
    "text,finish",
    [
        (PART, None),
        ("风停了。门开了。刚把", "length"),
        ("风停", "length"),
        ("风从门外一直吹到堂屋的深处", "length"),
        ("屋门开了。", "length"),
        (PART, "stop"),
    ],
)
def test_case_Q01_reject_interrupted_missing_or_changed_seam(local, text, finish):
    from ops.flash_seam import exercise

    open_db, connect, queue, seen = local
    db, svc = open_db("cut")
    with db:
        queue.append((text, finish))
        with pytest.raises(PermissionError):
            exercise("cut", svc, connect, send=True)
        with pytest.raises(PermissionError):
            exercise("resume", svc, connect, send=True)
        assert len(seen) == 1 and not svc.latest(2)
