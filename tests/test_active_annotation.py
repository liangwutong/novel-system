"""Real TXT and registry, synthetic transport. No prior provider or saved permission."""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from novel.bootstrap import config
from novel.bootstrap.database import catalog_database
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import RightsError
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, FlashWindow, Ledger, Limits, deepseek_policy
from novel.prompts.routes import FLASH, PRO
from ops.annotation import RECEIVERS, annotate, prepare, usage
from tests.test_flash_wire import METER
from tests.test_gateway_approval import digest
from tests.test_lease import Clock
from tests.test_library_scenes import mark, piece

pytestmark = pytest.mark.offline


def test_case_G01_active_txt_to_annotated_chapters(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    file = tmp_path / "config.toml"
    template = Path(__file__).resolve().parents[1] / "config/deepseek.example.toml"
    file.write_text(template.read_text().replace("budget_fen = 0", "budget_fen = 10000"))
    cfg = config.load_config(file, environ={})
    clock = Clock()
    window = FlashWindow(clock.utc_now(), clock.utc_now() + timedelta(days=30))
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    sample = prepare(cfg, window, clock.utc_now, edition="night")
    seen = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            req = json.loads(raw)
            key = req["locator"]["card"]
            body = json.loads(req["body"])
            assert body["model"] == FLASH and body["reasoning_effort"] == "low"
            if key == "I01":
                value = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                assert key == "L01"
                batch = sample.batches[len(seen) - 1]
                lines = [
                    sample.reader.package.read(sample.grant.catalog, w).quote for w in batch.slices
                ]
                content = body["messages"][-1]["content"]
                for w, line in zip(batch.slices, lines, strict=True):
                    row = w.first - batch.readable.first + 1
                    assert f"〔行{row}〕{line}" in content
                assert "行号" in content and "接前号填0" in content
                assert "阿禾把钥匙" in body["messages"][0]["content"]
                assert "阿禾把钥匙" not in content
                scene = piece(lines[0])
                scene["尾"] = mark(lines[-1], len(lines))
                value = dict(场景=[scene], 待辨=[])
            seen.append(key)
            clock.seconds += 4
            return (
                json.dumps(
                    dict(
                        id=f"probe-{len(seen)}",
                        model=FLASH,
                        usage=dict(METER, completion_tokens_details=dict(reasoning_tokens=2)),
                        choices=[
                            dict(message=dict(content=json.dumps(value)), finish_reason="stop")
                        ],
                    )
                ).encode(),
            )

    limits = Limits(50, 2000000, 100, 4000000)
    with cfg.activate(), catalog_database(cfg) as cat:
        meter = Accounting(
            Ledger(cat, rt), tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
        )

        def run(**opts):
            return annotate(sample, cfg, meter, receivers=RECEIVERS, replay=Tape(), **opts)[0]

        assert run(through="L02")["modes"] == 7 and not seen
        paused = run(send=True, stop_after=1)
        assert paused["paused"] and paused["covered"] == 1 and not paused["chapters"]
        assert run(send=True, stop_after=1) == paused and seen == ["I01", "L01"]
        report = run(send=True)
        assert report["chapters"] == report["covered"] == 4 and not report["gaps"]
        assert run(send=True) == report
        assert seen == ["I01"] + ["L01"] * 4
        assert usage(meter, sample.book)[FLASH]["calls"] == 5
        sample.reader.authority.revoke(sample.grant)
        with pytest.raises(RightsError, match="permission_inactive"):
            run(send=True)
        assert len(seen) == 5


def test_case_G01_active_l01_example_checks_without_relaxing_evidence():
    from novel.core.rights import Window
    from novel.library.scenes import Answer, Batch
    from novel.library.scenes.evidence import verify

    line = "阿禾把钥匙交给了店主。"
    w = Window(1, 0, 1, len(line))
    batch = Batch(1, 1, 1, w, w, (w,))
    example = Answer.model_validate(Answer.json_example())
    assert verify(example, batch, {1: line}, None) == ((w,), {})
    with pytest.raises(RightsError, match="missing_quote"):
        verify(example, batch, {1: "不同于样例的原文。"}, None)
