"""R03 local-only trial readback and immutable anonymous copies."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap import config as paths
from novel.gateway.dispatch import DispatchError
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.writing import receive
from ops.voice_samples import RUNS
from tests import test_gateway_approval as t
from tests.flash import WRITER
from tests.integration.learning.replay import config, script
from tests.test_continue_runner import Stream

pytestmark = pytest.mark.offline


@pytest.fixture
def trial(tmp_path, monkeypatch):
    from ops.voice_archive import collect

    monkeypatch.setattr(paths, "_project_root", tmp_path.resolve)
    cfg = config(tmp_path)
    sample, mode = RUNS[0]
    with Database(tmp_path / "trial.db", subject=cfg.subject, book_id="甲") as db:
        svc = script(db, cfg).service

        def start(c, current):
            graph.create(c, "甲", "离线", "s1")
            graph.add(
                c,
                "甲",
                "离线",
                (
                    graph.Task(1, "check", "s1", "审阅", "W01"),
                    graph.Task(2, "trial", "s1", "试稿", "W04", chapter=sample.scene.chapter),
                ),
            )
            return Change(t.CURRENT, (t.LIMITS.source,), successors=(1, 2))

        Committer(db, svc.runtime).accept(
            replace(t.request(1), expected=t.ORIGIN), reserved_book="甲", write=start
        )
        replay = Stream(cfg, svc)
        gw = replay.gateway()
        body = "范小满在桥头回身。\n" + "稿" * sample.scene.minimum
        replay.expect("W01", "main", {"条目": [t.ALLOW]})
        replay.expect("W04", "trial", body, sample.place)
        draft = receive.prepare(
            gw,
            replace(t.request(2), branch="试写甲"),
            sample.scene,
            blocks=sample.blocks("甲"),
            receiver=WRITER,
            reviewer=t.REVIEWER,
            viewpoint=sample.viewpoint,
            cutoff=0,
            moment=0,
        )
        review = gw.approval.prepare(
            gw,
            t.request(1),
            (draft.job,),
            limits=replace(t.LIMITS, text=sample.limits),
            basis=replace(t.BASIS, text=sample.basis),
        )
        review.submit(gw, t.claim(gw, 1))
        delivered = draft.submit(gw, t.claim(gw, 2))
        args = gw, draft, delivered, sample, mode, t.request(1).request_id
        item = collect(*args)
        assert item.text == body and item.receipt == delivered.receipt.receipt_id
        assert item.model == "deepseek-flash" and item.usage.prompt_tokens == 102
        yield cfg, args, item
        assert not replay.queue and len(replay.calls) == 2


def test_case_R03_trial_reads_only_original_approved_packet(trial):
    from ops.voice_archive import collect

    _, args, item = trial
    gw, draft, delivered, sample, thinking, review_request = args
    for other in (
        (sample, True, review_request),
        (RUNS[2][0], thinking, review_request),
        (sample, thinking, "错审件"),
    ):
        with pytest.raises(DispatchError):
            collect(gw, draft, delivered, *other)
    gw.approval.revoke(item.packet)
    with pytest.raises(DispatchError, match="missing_approval"):
        collect(*args)


def test_case_R03_anonymous_package_reopens_without_overwrite(trial):
    from ops.voice_archive import publish

    cfg, _, entry = trial
    # Distinct trial databases may each start with the same numeric receipt.
    entries = []
    for i, (sample, enabled) in enumerate(RUNS):
        text = f"第{i}份独立原稿。" + "稿" * sample.scene.minimum
        entries.append(
            replace(
                entry,
                book=f"题{i}",
                key=sample.key,
                thinking=enabled,
                text=text,
                text_sha256=sha256(text.encode()).hexdigest(),
                packet=sha256(str(i).encode()).hexdigest(),
            )
        )
    dest = publish(cfg, "题0", entries)
    assert dest.is_relative_to(cfg.book_dir("题0"))
    assert {p.name for p in dest.iterdir()} == {"读本.txt", "记录模板.md"}
    secret = dest.parent / "映射.json"
    assert all(p.stat().st_mode & 0o777 == 0o400 for p in (secret, *dest.iterdir()))
    assert len(json.loads(secret.read_bytes())["order"]) == len(RUNS)
    original = secret.read_bytes()
    assert dest == publish(cfg, "题0", entries[::-1]) and secret.read_bytes() == original
    with pytest.raises(ValueError):
        publish(cfg, "题0", [replace(entries[0], text=entries[0].text + "改"), *entries[1:]])
    victim = dest / "读本.txt"
    victim.chmod(0o600)
    with pytest.raises(ValueError):
        publish(cfg, "题0", entries)
    victim.chmod(0o400)
    target = dest.parent / "其他"
    victim.rename(target)
    victim.symlink_to(target)
    with pytest.raises(ValueError):
        publish(cfg, "题0", entries)
    assert victim.is_symlink() and secret.read_bytes() == original


def test_case_R03_individual_reading_does_not_publish_a_group_or_mutate_text(trial):
    from ops.voice_archive import single

    cfg, _, item = trial
    output = single(cfg, item)
    assert output.read_bytes() == item.text.encode()
    assert output.stat().st_mode & 0o777 == 0o400
    assert not (output.parent / "映射.json").exists()
    assert single(cfg, item) == output
    with pytest.raises(ValueError, match="changed_voice_trial"):
        single(cfg, replace(item, text="改稿"))
    assert output.read_bytes() == item.text.encode()
