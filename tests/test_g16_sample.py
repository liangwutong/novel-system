"""G16 readiness only. No model, billing account or business materials."""

from copy import deepcopy
from datetime import timedelta

import pytest

from novel.bootstrap import config
from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import Action, RightsError, Selection, Use
from novel.core.runtime import Scope
from novel.gateway.budget import FlashWindow
from novel.gateway.dispatch.authority import Authority
from novel.workflow.lease import LeaseService
from tests.test_lease import Clock
from tests.test_library_scenes import Answers, piece

pytestmark = pytest.mark.offline


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    base = tmp_path / "base.toml"
    base.write_text('[endpoints]\ndeepseek="https://api.deepseek.com"\n')
    path = tmp_path / "config.toml"
    path.write_text('space="replay"\nbudget_fen=100\npurposes=["summary"]')
    cfg = config.load_config(path, base=base, environ={})
    clock = Clock()
    start = clock.utc_now()
    return cfg, FlashWindow(start, start + timedelta(days=30)), clock


@pytest.mark.parametrize("seam", [False, True])
@pytest.mark.parametrize("gap", [False, True])
def test_case_G16_replay_covers_both_volumes_without_prelabels(context, seam, gap):
    from ops.g16_sample import prepare

    cfg, window, clock = context
    sample = prepare(cfg, window, clock.utc_now, seam=seam)
    assert sample.book.startswith("annotation_") and sample.reader.project == sample.book
    catalog = sample.prepared.edition.catalog
    assert [line.volume for line in catalog.lines] == [1] * 4 + [2] * 4
    assert all(batch.readable == batch.responsibility for batch in sample.batches) == seam
    tape = Answers()
    tape.runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    for batch in sample.batches:
        scenes = [
            piece(sample.reader.package.read(sample.grant.catalog, part).quote, n)
            for n, part in enumerate(batch.slices, 1)
        ]
        tape.frames.append(dict(场景=scenes, 待辨=[]))

    if gap:
        # Reproduce the two distinct failures with synthetic responses only.
        index = 0 if seam else 1
        bad = deepcopy(tape.frames[index])
        if seam:
            bad["场景"][0]["规则"] = [
                dict(段号=1, 原句=bad["场景"][0]["首"]["原句"][:4], 扩引="无关文字")
            ]
        else:
            bad["场景"][0]["首"]["原句"] = tape.frames[0]["场景"][-1]["尾"]["原句"][-8:]
        tape.frames.insert(index, bad)

    def run():
        with book_database(cfg, sample.book) as db:
            service = LeaseService(db, tape.runtime)
            gw = replay_gateway(
                cfg,
                service,
                Authority(lambda *_: sample.grant.evidence, sample.reader),
                replay=tape,
            )
            return sample.scenes(gw).run()

    if gap:
        first = run()
        assert [(g.batch, g.reason) for g in first.gaps] == [(index + 1, "missing_quote")]
        assert not first.groups and not first.chapters
    report = run()
    count = len(sample.batches) + int(gap)
    assert not report.gaps and len(tape.calls) == count
    assert run() == report and not tape.frames and len(tape.calls) == count
    if gap:
        original, retry = [
            p["body"]["messages"][-1]["content"] for p in tape.calls[index : index + 2]
        ]
        assert "扩引" in retry and "复读只给责任原文" in retry
        if not seam:
            assert "展示第2段填临时号1" in original and "展示第1段填临时号1" in retry
            assert "原作1 第2段至第4段" in original and "原作1 第3段至第3段" in retry
        else:
            assert "原作1 第1段至第1段" in original
    assert all("水门" not in p["body"]["messages"][-1]["content"] for p in tape.calls)


def test_case_G16_same_edition_two_workbooks_and_limited_receivers(context):
    from ops.g16_sample import RECEIVERS, prepare

    cfg, window, clock = context
    a = prepare(cfg, window, clock.utc_now)
    b = prepare(cfg, window, clock.utc_now, seam=True)
    assert a.book != b.book and a.prepared.version == b.prepared.version
    assert len(a.batches) == 6 < len(b.batches)
    assert a.grant.fingerprint != b.grant.fingerprint
    assert a.prepared.edition.catalog.text.sha256 == (
        "871c9d24598c1d3ca9a4aea4c8092107fe688f38479abd03021f95d3c06c041d"
    )
    selections = (Selection(a.grant, a.prepared.sections[0]),)
    for role in ("L01", "L02", "L03"):
        use = Use(cfg.subject, a.book, "summary", Action.ANNOTATE, RECEIVERS[role])
        assert a.reader.prepare(use, selections).citations
        with pytest.raises(RightsError):
            b.reader.prepare(use, selections)
    with pytest.raises(RightsError):
        a.reader.prepare(Use(cfg.subject, a.book, "summary", Action.SEARCH), selections)
    with pytest.raises(RightsError):
        prepare(cfg, window, lambda: window.end)
    a.reader.authority.revoke(a.grant)
    with pytest.raises(RightsError):
        prepare(cfg, window, clock.utc_now)


def test_case_G16_uncapped_retention_requires_exact_sample_and_actions(context):
    from dataclasses import replace

    from novel.core.rights.policy import authorize
    from ops.g16_sample import RECEIVERS, prepare

    cfg, window, clock = context
    a = prepare(cfg, window, clock.utc_now)
    grant = a.grant
    receiver = RECEIVERS["L01"]
    assert receiver.cache and receiver.logs and receiver.retention_seconds is None
    use = Use(cfg.subject, a.book, "summary", Action.ANNOTATE, receiver)
    bounds = a.prepared.sections[0]
    authorize(grant, use, bounds, clock.utc_now())
    for change in (dict(evidence="1" * 64), dict(catalog="a" * 64), dict(revision=2)):
        with pytest.raises(RightsError, match="external_retention"):
            authorize(replace(grant, **change), use, bounds, clock.utc_now())
    for action in (Action.RETAIN, Action.SEND, Action.ANNOTATE):
        rules = tuple(r for r in grant.rules if not (r.action is action and r.receiver == receiver))
        with pytest.raises(RightsError, match="not_permitted"):
            authorize(replace(grant, rules=rules), use, bounds, clock.utc_now())
    with pytest.raises(RightsError, match="not_current"):
        authorize(grant, use, bounds, window.end)
    with pytest.raises(RightsError, match="external_retention"):
        replace(receiver, logs=False)


def test_case_G16_prior_workbooks_no_longer_admit_sends(context):
    from dataclasses import replace

    from novel.core.rights.policy import authorize
    from novel.gateway.profiles.story import _book
    from novel.prompts import RoundKey
    from ops.g16_sample import RECEIVERS, prepare

    cfg, window, clock = context
    for seam, label in ((False, "main"), (True, "seam")):
        old = f"annotation_g16_{label}_v2"
        sample = prepare(cfg, window, clock.utc_now, seam=seam)
        assert sample.book == old + "_r2"
        assert not cfg.book_dir(old).exists()
        assert _book(RoundKey("P04"), sample.book)
        for denied in (old, sample.book + "_extra"):
            assert not _book(RoundKey("P04"), denied)
            grant = replace(sample.grant, name=denied, project=denied)
            use = Use(cfg.subject, denied, "summary", Action.ANNOTATE, RECEIVERS["L01"])
            with pytest.raises(RightsError, match="external_retention"):
                authorize(grant, use, sample.prepared.sections[0], clock.utc_now())
