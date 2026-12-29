"""Full Q02 calls via controlled replay including previous-receipt binding."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Scope
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.registry import Registry
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from ops.flash import permit_block
from ops.flash_tools import execute, plan, setup
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


def test_case_Q02_two_calls_and_recovery_through_gateway(tmp_path):
    f = tmp_path / "replay.toml"
    f.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["probe"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(f, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    seen = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, verified, fingerprint):
            assert verified
            msg = json.loads(json.loads(raw)["body"])["messages"]
            i = len(seen) + 1
            assert len(msg) == 2 * i
            if i > 1:
                assert msg[-1]["tool_call_id"] == f"id{i - 1}"
            seen.append(fingerprint)
            part = {"role": "assistant", "content": None}
            if i < 3:
                part["tool_calls"] = [
                    dict(
                        type="function",
                        id=f"id{i}",
                        function=dict(name="lookup_shelf", arguments=json.dumps(dict(index=6 + i))),
                    )
                ]
            else:
                part["content"] = "南窗、北窗"
            return (
                json.dumps(
                    dict(
                        model="deepseek-flash",
                        id=f"reply{i}",
                        usage=METER,
                        choices=[
                            dict(message=part, finish_reason="tool_calls" if i < 3 else "stop")
                        ],
                    )
                ).encode(),
            )

    with Database(tmp_path / "book.sqlite3", subject=cfg.subject, book_id="FlashTools_ok_v2") as db:
        service = LeaseService(db, rt)
        snap = setup(service)
        registry = Registry(service)
        with pytest.raises(ValueError, match="tool_predecessor"):
            plan(service, snap, "ok", 2)
        for i in (1, 2, 3):
            job = plan(service, snap, "ok", i)
            gw = replay_gateway(
                cfg,
                service,
                Authority(permit_block(job, "d" * 64)),
                registry=registry,
                replay=Tape(),
            )
            with pytest.raises(PermissionError):
                gw.prepare(replace(job, blocks=(replace(job.blocks[0], text="另加材料"),)))
            done = execute(gw, job, send=True)
            assert done == execute(gw, job, send=True)
            assert len(seen) == i
        assert done.reply.content == "南窗、北窗"
        assert len(set(seen)) == 3
