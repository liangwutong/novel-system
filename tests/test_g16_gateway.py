"""Offline T10 → G01 rehearsal. Never counted as G16 live evidence."""

import json
from datetime import timedelta

import pytest

from novel.bootstrap import config
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.flash import tariff
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import RightsError
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, FlashWindow, Ledger
from tests.test_flash_wire import METER
from tests.test_gateway_approval import digest
from tests.test_lease import Clock
from tests.test_library_scenes import piece

pytestmark = pytest.mark.offline


@pytest.fixture
def bench(tmp_path, monkeypatch):
    from ops.g16_gateway import run
    from ops.g16_sample import prepare

    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "config.toml"
    path.write_text(
        'space="replay"\nbudget_fen=1000\npurposes=["probe","summary"]\n'
        '[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = config.load_config(path, environ={})
    clock = Clock()
    start = clock.utc_now()
    window = FlashWindow(start, start + timedelta(days=30))
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    sample = prepare(cfg, window, clock.utc_now)
    frames = [("P04", {"决定": "复用", "理由": "已查明", "成果号": "R1"})]
    for batch in sample.batches:
        scenes = [
            piece(sample.reader.package.read(sample.grant.catalog, w).quote, n)
            for n, w in enumerate(batch.slices, 1)
        ]
        frames.append(("L01", dict(场景=scenes, 待辨=[])))
    seen = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            msg = json.loads(raw)
            key, value = frames.pop(0)
            assert msg["locator"]["card"] == key
            body = json.loads(msg["body"])
            assert body["model"] == "deepseek-flash"
            assert body["thinking"]["type"] == ("disabled" if key in {"L01", "P04"} else "enabled")
            # Only L02.merge sees the catalog label, per G03.
            message = body["messages"][-1]["content"]
            merge = key == "L02" and msg["locator"]["mode"] == "merge"
            assert ("水门" in message) == ("C01-G16" in message) == merge
            if merge:
                assert "【来源标签】" in message and '"书名":"水门"' in message
            seen.append(key)
            clock.seconds += 10
            return (
                json.dumps(
                    dict(
                        id=f"synthetic-{len(seen)}",
                        model="deepseek-flash",
                        usage=dict(
                            METER,
                            completion_tokens_details={
                                "reasoning_tokens": 0 if key in {"L01", "P04"} else 2
                            },
                        ),
                        choices=[
                            dict(message=dict(content=json.dumps(value)), finish_reason="stop")
                        ],
                    )
                ).encode(),
            )

    with catalog_database(cfg) as db:
        meter = Accounting(Ledger(db, rt), (tariff(),))

        def invoke(**kwargs):
            return run(cfg, window, meter, replay=Tape(), **kwargs)

        yield invoke, cfg, sample, seen, frames


def test_case_G16_local_probe_annotation_and_idempotent_reopen(bench):
    invoke, cfg, sample, seen, frames = bench
    assert not invoke()["calls"] and not seen
    assert not (cfg.book_dir(sample.book) / "book.sqlite3").exists()
    report = invoke(send=True)
    assert report["chapters"] == 6 and not report["gaps"] and not frames
    assert seen == ["P04"] + ["L01"] * len(sample.batches)
    with book_database(cfg, sample.book) as db:
        assert (
            db.read(lambda c: c.execute("SELECT count(*) FROM profile_capabilities").fetchone()[0])
            == 1
        )
    assert invoke(send=True)["chapters"] == 6 and not frames
    assert len(invoke()["calls"]) == len(seen)
    assert not invoke(seam=True)["calls"]


def test_case_G16_probe_rejection_never_approves_annotation(bench):
    invoke, cfg, sample, seen, frames = bench
    frames[0][1]["成果号"] = "R2"
    with pytest.raises(PermissionError):
        invoke(send=True)
    with pytest.raises(PermissionError):
        invoke(send=True)
    assert seen == ["P04"]
    with book_database(cfg, sample.book) as db:
        assert not db.read(lambda c: c.execute("SELECT * FROM profile_capabilities").fetchone())


def test_case_G16_never_mix_transports_or_ignore_withdrawal(bench):
    invoke, _, sample, seen, _ = bench
    with pytest.raises(PermissionError):
        invoke(send=True, permit=object())
    sample.reader.authority.revoke(sample.grant)
    with pytest.raises(RightsError, match="permission_inactive"):
        invoke(send=True)
    assert not seen


def test_case_G16_secondary_roles_use_independent_requests_and_keep_unresolved(bench):
    invoke, _, sample, seen, frames = bench
    invoke(send=True)
    # A missing evidence finding must not be promoted to a verified scene or process.
    frames.append(("W01", {"条目": [{"范围": "件1", "决定": "可发送"}]}))
    initial = {"观察": [], "缺段": []}
    decision = dict(
        候选号=1, 结论="依据不足", 身份="非身份", 依据=[], 牵连项=[], 修订=[], 仍缺="无证据"
    )
    for _ in range(len(sample.prepared.edition.catalog.lines) - 1):
        frames.extend([("L03", initial), ("L03", decision)])
    report = invoke(send=True, through="L03")
    assert report["pending"] == 7 and not report["approved"] and not frames
    assert seen.count("W01") == 1 and seen.count("L03") == 14 and "P07" not in seen
    frames.extend(
        [
            ("P07", dict(章号=1, 行动="沈禾亲手将原账册交给许川。")),
            (
                "L02",
                dict(
                    问题="本段有哪些影响理解的日常往来？",
                    状态="开放",
                    成员=[],
                    联系=[],
                    获知=[],
                    披露=[],
                    缺口=["未定位"],
                    待补段=[],
                    未决=[],
                ),
            ),
        ]
    )
    report = invoke(send=True, through="L02")
    assert report["pending_paths"] and not report["paths"] and not frames
    assert seen[-2:] == ["P07", "L02"] and seen.count("W01") == 1


def test_case_G16_preflight_stops_before_probe(bench, monkeypatch):
    from novel.gateway.dispatch import DispatchError, Gateway

    invoke, _, _, seen, _ = bench
    base = Gateway.prepare

    def checked(gateway, job):
        if job.schema.key.card == "L01":
            assert job.external and job.purpose == "summary"
            raise DispatchError("external_retention")
        return base(gateway, job)

    monkeypatch.setattr(Gateway, "prepare", checked)
    with pytest.raises(DispatchError, match="external_retention"):
        invoke(send=True)
    assert not seen and not invoke()["calls"]


def test_case_G16_expansion_requires_own_mode_proof(bench):
    from novel.gateway.profiles.registry import ProfileError

    invoke, _, _, seen, frames = bench
    frames.insert(1, ("W01", {"条目": [{"范围": "件1", "决定": "可发送"}]}))
    frames.append(("L03", {"观察": [], "缺段": [4]}))
    with pytest.raises(ProfileError, match="probe_required"):
        invoke(send=True, through="L03")
    assert seen[-1] == "L03" and "B03" not in seen
