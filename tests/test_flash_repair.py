"""Standalone synthetic B04 inputs. No rejected provider response is fabricated."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Scope
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.registry import Registry
from novel.gateway.schema import Reply, ReplyError
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from ops.flash import permit_block
from tests.test_flash_objects import _audit
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


def _exercise(tmp_path, case, card, good, changed, *, bad=False):
    from novel.gateway.probes import repair
    from ops.flash_repair import build, execute, init

    config = tmp_path / "replay.toml"
    config.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["probe"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(config, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    job = build(rt.scope, case)
    assert job.schema.key.card == card
    assert job.request.book_id.startswith("FlashFormat_" + case)
    assert repair.matches(job)
    changed_block = replace(job.blocks[1], text="新写的材料")
    for variant in (
        replace(job, blocks=(job.blocks[0], changed_block, *job.blocks[2:])),
        replace(job, step=2),
        replace(job, attempt=2),
        replace(job, request=replace(job.request, task_id=2)),
        replace(job, request=replace(job.request, payload={"origin": "real"})),
        replace(job, purpose="writer"),
        replace(job, stream=True),
        replace(job, tools=("查本书",)),
    ):
        assert not repair.matches(variant)
        with pytest.raises(ValueError):
            repair.correction(variant)
    fix = repair.correction(job)
    assert (
        fix.prompt.template.parts[-1] == "B04"
        and job.profile.template == fix.prompt.template.digest
    )
    assert fix.prompt.manifest == job.blocks and len(job.blocks) == 4
    assert all(b.scope == "repair" and b.reason == job.blocks[0].reason for b in job.blocks)
    original = job.blocks[1].text.splitlines()
    assert original[0] == "```json" and original[-1] == "```" and json.loads(original[1]) == good
    wrong = Reply(json.dumps(changed), "stop")
    with pytest.raises(ReplyError, match="changed_answer"):
        fix.receive(wrong, approved=fix.prompt.fingerprint, check=lambda _: True)
    with pytest.raises(ReplyError, match="repair_exhausted"):
        fix.receive(
            Reply(json.dumps(good), "stop"), approved=fix.prompt.fingerprint, check=lambda _: True
        )
    seen = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, verified, fingerprint):
            assert verified
            frozen = json.loads(raw)
            assert frozen["locator"]["attempt"] == 1 and "correction_of" not in frozen["context"]
            assert frozen["context"]["retry"] == 0
            body = json.loads(frozen["body"])
            assert body["model"] == "deepseek-flash"
            assert body["response_format"] == {"type": "json_object"}
            mode = {"Q01": "low", "Q02": None, "Q03": "high"}[case]
            assert body["thinking"] == {"type": "enabled" if mode else "disabled"}
            assert body.get("reasoning_effort") == mode
            assert "tools" not in body and not body["stream"]
            assert body["messages"] == [
                {"role": "system", "content": fix.prompt.system},
                {"role": "user", "content": fix.prompt.user},
            ]
            seen.append(fingerprint)
            return (
                json.dumps(
                    dict(
                        id="format-only",
                        model="deepseek-flash",
                        usage=METER,
                        choices=[
                            dict(
                                message=dict(
                                    role="assistant", content=json.dumps(changed if bad else good)
                                ),
                                finish_reason="stop",
                            )
                        ],
                    )
                ).encode(),
            )

    with Database(
        tmp_path / "book.sqlite3", subject=cfg.subject, book_id=job.request.book_id
    ) as db:
        service = LeaseService(db, rt)
        init(service, job)
        gw = replay_gateway(
            cfg,
            service,
            Authority(permit_block(job, "d" * 64)),
            registry=Registry(service),
            replay=Tape(),
        )
        assert execute(gw, job, send=False) is None and not seen and service.latest(1) is None
        with pytest.raises(DispatchError, match="repair_scope"):
            gw.repair(job, None, expected="0" * 64, check=lambda _: True, write=None)
        with pytest.raises(DispatchError, match="format_scope"):
            gw.prepare(replace(job, blocks=(changed_block,)))
        if bad:
            with pytest.raises(DispatchError, match="schema_error"):
                execute(gw, job, send=True)
            with pytest.raises(PermissionError):
                execute(gw, job, send=True)
        else:
            sent = execute(gw, job, send=True)
            assert sent and execute(gw, job, send=True) == sent
            assert execute(gw, job, send=False) == sent
        assert len(seen) == 1 and service.latest(1).input_sha256 == seen[0]
        assert db.read(lambda c: c.execute("SELECT count(*) FROM task_calls").fetchone()[0]) == 1
        assert db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM receipts WHERE operation='dispatch'"
            ).fetchone()[0]
        ) == int(not bad)
        assert (
            db.read(lambda c: c.execute("SELECT count(*) FROM profile_capabilities").fetchone()[0])
            == 0
        )


def test_case_Q01_writer_choice_format_fixture(tmp_path):
    good = dict(
        决定="补查前情",
        目标问题号="待办-1",
        对象="船票",
        旧事="船票交给了谁",
        用途="确认谁能验票上船",
    )
    _exercise(tmp_path, "Q01", "W03", good, dict(good, 目标问题号="待办-2"))


def test_case_Q02_learning_lookup_format_fixture(tmp_path):
    good = dict(决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？")
    _exercise(tmp_path, "Q02", "L04", good, dict(good, 对象="船票"))


@pytest.mark.parametrize("bad", [False, True])
def test_case_Q03_compare_format_cannot_change_quotes_or_issue_retries(tmp_path, bad):
    changed = _audit(False)
    changed["逐项裁定"][0]["原句"][0]["引句"] = "许川收到了原账册。"
    _exercise(tmp_path, "Q03", "V02", _audit(False), changed, bad=bad)


def test_case_Q03_format_uses_the_same_revision_as_its_comparison():
    from novel.gateway.probes import objects, repair

    job, _ = repair.sample("Q03")
    assert job.request.book_id == "FlashFormat_Q03_" + objects.book("audit_b").rsplit("_", 1)[-1]
    assert repair.sample("Q02")[0].request.book_id == "FlashFormat_Q02"
