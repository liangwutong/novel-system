"""R03. Compile only the synthetic inputs, then bind a private, reversible reading order."""

import json

import pytest

from novel.core.material import Request, Versions
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.prompts.routes import flash
from tests.flash import WRITER

pytestmark = pytest.mark.offline


def test_case_R03_isolated_trial_messages_have_the_frozen_excerpt():
    from ops.voice_samples import RUNS, SAMPLES

    expected = {"opening", "argument", "daily", "contest", "convergence"}
    assert {s.key for s in SAMPLES} == expected
    assert {s.key for s, enabled in RUNS if not enabled} == expected
    snap = Versions("自拟", "s", 1, 0, 0, 0, 1, 0, 0)
    same_cut = []
    for n, (sample, enabled) in enumerate(RUNS, 1):
        req = Request("自拟", "语感", n, f"req{n}", snap, {}, branch=f"稿{n}")
        key = sample.scene.key
        assert key == RoundKey("W04", "trial")
        blocks = sample.job_blocks(req)
        assert blocks[1:] == sample.blocks(req.book_id)
        assert blocks[0].text == sample.scene.instruction(sample.viewpoint)
        packet = compile_prompt(
            req,
            key,
            blocks,
            receiver=WRITER,
            purpose="writer",
            moment=0,
            cutoff=0,
            route=flash(key, thinking=enabled),
        )
        assert packet.usage.fits and packet.reading is None and not packet.tools
        assert packet.manifest[-1].slot == "接缝"
        assert all(
            b.scope == "visible" and b.source.book_id == req.book_id for b in packet.manifest
        )
        assert sample.question not in packet.user
        sent = packet.system + packet.user
        assert not any(
            token in sent
            for token in (
                "voice-reading",
                "source-a.example",
                "source-b.example",
                "《对照作品甲》",
                "《对照作品乙》",
                "《对照作品丙》",
            )
        )
        if sample.key == "opening":
            assert not sample.previous
        else:
            assert (
                "\n".join(b.text for b in packet.manifest if b.slot in ("本书原段", "接缝"))
                == sample.previous
            )
        if sample.key == "argument":
            same_cut.append((enabled, packet.system, packet.user, packet.request_fingerprint))
    a, b = same_cut
    assert (a[0], b[0]) == (False, True) and a[1:3] == b[1:3] and a[3] != b[3]


def test_case_R03_private_key_restores_the_same_blind_read_without_mixing_drafts():
    from ops.voice_samples import RUNS, readers

    records = [
        (s.key, t, f"private-{n}", f"稿内记号{n}。" + "待" * s.scene.minimum)
        for n, (s, t) in enumerate(RUNS, 1)
    ]
    text, form, private = readers(records)
    assert len(private) == len(records) and len({v["receipt"] for v in private.values()}) == len(
        records
    )
    assert all(label in text and label in form for label in private)
    for sample, _ in RUNS:
        assert sample.question not in text and sample.question in form
        if sample.previous:
            assert sample.previous in text
    for key, _, receipt, content in records:
        assert text.count(content) == 1 and content not in form
        assert key not in text + form and receipt not in text + form
    assert "voice-reading.md" in form and "voice-reading.md" not in text
    assert "各稿的具体句段" in form and "与参照不同但更有效" in form
    assert "共同" in form and "反例" in form and "阅读人" in form
    assert readers(records[::-1], mapping=json.loads(json.dumps(private))) == (text, form, private)
    k, t, r, body = records[0]
    for bad in (
        records[1:],
        records + [records[0]],
        [(k, t, records[1][2], body), *records[1:]],
        [(k, t, r, "拒答"), *records[1:]],
    ):
        with pytest.raises(ValueError):
            readers(bad)
    with pytest.raises(ValueError):
        readers([(k, t, r, "异" + body), *records[1:]], mapping=private)


def test_case_R03_same_public_material_reordered_before_the_stop():
    from ops.flash_voice import BASELINE, SEQUENCE, book_name, run
    from ops.voice_samples import RUNS, SEQUENCES

    assert len(SEQUENCE) == len(BASELINE)
    for (old, t), (new, enabled) in zip(RUNS, SEQUENCES, strict=True):
        assert old.scene == new.scene and enabled == t
        assert old.previous == new.previous and old.rule == new.rule and old.place == new.place
        rule = next(b.text for b in new.blocks("题") if b.slot == "规则")
        assert rule.index(new.scene.required) < rule.index(new.scene.stop)
        assert new.question not in rule
    assert SEQUENCES[1][0].blocks("题") == SEQUENCES[-1][0].blocks("题")
    assert {book_name(name) for name in BASELINE}.isdisjoint({book_name(name) for name in SEQUENCE})
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["opening", "contest_flow"], False)
