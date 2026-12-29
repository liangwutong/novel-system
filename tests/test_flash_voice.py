"""R03 mode proof, independent W01, trial-only dispatch and receipt reuse."""

import json
from contextlib import nullcontext

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Scope
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from ops.flash_voice import NAMES, book_name, exercise, rejected_draft
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "case,stop",
    [
        ("opening", ""),
        ("opening_flow_flex", ""),
        ("argument_high_flow_flex", ""),
        ("harbor_dates", ""),
        ("harbor_short", ""),
        ("harbor_regular", ""),
        ("harbor_detailed", ""),
        ("road_30w", ""),
        ("road_150w", ""),
        ("road_300w", ""),
        ("road_30w_focus", ""),
        ("road_150w_focus", ""),
        ("road_300w_focus", ""),
        ("receipt_30w", ""),
        ("receipt_150w", ""),
        ("receipt_300w", ""),
        ("receipt_30w_choice", ""),
        ("receipt_150w_choice", ""),
        ("receipt_300w_choice", ""),
        ("receipt_30w_cause", ""),
        ("receipt_150w_cause", ""),
        ("receipt_300w_cause", ""),
        ("receipt_30w_turn", ""),
        ("receipt_150w_turn", ""),
        ("receipt_300w_turn", ""),
        ("argument_high", ""),
        ("contest", ""),
        ("argument", ""),
        ("daily", ""),
        ("convergence", ""),
        ("opening_flow", ""),
        ("argument_flow", ""),
        ("argument_high_flow", ""),
        ("contest_flow", ""),
        ("contest_flow", "contest_repair"),
        ("daily_flow", ""),
        ("convergence_flow", ""),
        ("road_300w_focus", "probe_mismatch"),
        ("opening", "no_cap"),
        ("opening", "no_receipt"),
        ("opening", "journal_1"),
        ("opening", "journal_2"),
        ("opening", "journal_3"),
        ("opening", "journal_4"),
        ("opening", "journal_missing"),
        ("opening", "journal_settled"),
        ("opening", "wrong_scope"),
        ("opening", "extra_field"),
        ("opening", "rewrite"),
        ("opening", "short_complete"),
        ("opening", "long_complete"),
        ("opening", "prose_label"),
        ("opening", "prose_empty"),
        ("opening", "prose_object"),
    ],
)
def test_case_R03_voice_isolated_gate_and_reopen(tmp_path, case, stop, monkeypatch):
    from novel.gateway import budget
    from novel.gateway.dispatch import DispatchError, journal
    from novel.gateway.profiles.registry import Registry
    from novel.storage.commit import Committer

    sample, high = NAMES[case]
    f = tmp_path / "replay.toml"
    f.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["writer","review","probe"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(f, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    seen = []
    text = "雨" * sample.scene.minimum
    if stop == "short_complete":
        text = text[:-1] + "，。"
    if stop == "long_complete":
        text = "雨" * (sample.scene.maximum + 1)
    if stop in ("short_complete", "long_complete"):
        stop = ""
    if stop == "prose_label":
        text = "正文：\\n" + text
    if stop in ("prose_empty", "contest_repair"):
        text = "。……！"
    if stop == "prose_object":
        text = json.dumps({"稿": text}, ensure_ascii=False)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            job = json.loads(raw)
            body = json.loads(job["body"])
            seen.append(body)
            i = len(seen)
            answer = ("春雨。" if stop == "probe_mismatch" else "春雨") if i == 2 else text
            assert 1 <= i <= 4 and verified
            assert body["thinking"]["type"] == ("enabled" if high or i % 2 else "disabled")
            if i % 2:
                assert '"范围":"件1"' in body["messages"][0]["content"]
            if i == 4:
                assert sample.place in body["messages"][1]["content"]
                if sample.previous:
                    assert "行号索引" in seen[2]["messages"][1]["content"]
                    assert "行号索引" not in json.dumps(body, ensure_ascii=False)
                assert all(
                    m["content"] in seen[2]["messages"][1]["content"] for m in body["messages"]
                )
            payload = dict(id=f"probe{i}", model="deepseek-flash", usage=METER)
            if i % 2:
                item = {"范围": "件1", "决定": "可发送"}
                if i == 1 and stop == "first_schema":
                    item["范围"] = "件2"
                if i == 3:
                    if stop == "wrong_scope":
                        item["范围"] = "件2"
                    if stop == "extra_field":
                        item["附加字段"] = "不会保留"
                    if stop == "rewrite":
                        item = dict(
                            范围="件1",
                            决定="需补证",
                            原句=[],
                            依据=[dict(材料别号="限制", 段号=1, 引句="独立自拟试稿")],
                            最小处置="补限制",
                            复查条件="复查来源",
                        )
                decision = json.dumps({"条目": [item]})
                payload.update(
                    choices=[
                        dict(message=dict(role="assistant", content=decision), finish_reason="stop")
                    ]
                )
                return (json.dumps(payload).encode(),)
            payload.update(
                choices=[dict(index=0, delta=dict(content=answer), finish_reason="stop")]
            )
            return (b"data: " + json.dumps(payload).encode() + b"\n\n", b"data: [DONE]\n\n")

    def connect(p, svc, auth, reg, approval, writer):
        return replay_gateway(
            cfg,
            svc,
            auth,
            replay=Tape(),
            registry=reg,
            approval=approval,
            writer_gateway=writer,
            accounting=meter,
        ), "b" * 64

    metered = stop.startswith("journal_") or stop == "contest_repair"
    with (
        Database(tmp_path / "book.sqlite3", subject=cfg.subject, book_id=book_name(case)) as db,
        (
            Database(tmp_path / "catalog.db", subject=cfg.subject) if metered else nullcontext()
        ) as catalog,
    ):
        meter = None
        if metered:
            caps = budget.Limits(10, 500000, 10, 500000)
            meter = budget.Accounting(
                budget.Ledger(catalog, rt), (budget.flash_policy(caps, caps),)
            )

        svc = LeaseService(db, rt)
        assert exercise(case, svc, connect, send=False) is None
        assert not seen
        with pytest.raises(PermissionError, match="no_rejected_draft"):
            rejected_draft(svc)
        from ops.flash_voice import rejected_probe

        with pytest.raises(PermissionError, match="no_rejected_probe"):
            rejected_probe(svc)
        if stop == "contest_repair":
            from ops.flash_voice import run

            with pytest.raises(PermissionError, match="contest_scope"):
                run([case, "opening_flow"], True, resample=[case], repair_contest=True)
            with pytest.raises(PermissionError, match="contest_scope"):
                run([case], True, repair_contest=True)
            with pytest.raises(DispatchError, match="schema_error"):
                exercise(case, svc, connect, send=True)
            assert len(seen) == 4
            original = svc.latest(4)
            seen.clear()
            stop = "first_schema"
            with Database(
                tmp_path / "supplement.sqlite3",
                subject=cfg.subject,
                book_id=book_name(case, resample=True),
            ) as second:
                supplemental = LeaseService(second, rt)

                def recover(*, send=True, source=svc):
                    return exercise(
                        case, supplemental, connect, send=send, resample=True, repair_source=source
                    )

                with pytest.raises(PermissionError, match="contest_probe"):
                    recover()
                with pytest.raises(DispatchError, match="schema_error"):
                    recover(source=None)
                assert len(seen) == 1 and not supplemental.latest(2)
                blocked = supplemental.latest(1)
                seen.clear()
                stop = ""
                text = "雨" * sample.scene.minimum
                with pytest.raises(PermissionError, match="contest_source"):
                    recover(source=supplemental)
                assert recover(send=False) is None and not seen
                result = recover()
                assert result and result.text == text and len(seen) == 4
                assert result == recover(send=False) == recover() and len(seen) == 4
                assert svc.latest(4) == original and supplemental.latest(1) == blocked
                assert journal.load(second, blocked).result.reply is None
                assert all(supplemental.latest(i).state == "complete" for i in [5, 2, 3, 4])
                assert (
                    catalog.read(
                        lambda c: c.execute(
                            "SELECT count(*) FROM model_attempts WHERE state='settled'"
                        ).fetchone()[0]
                    )
                    == 9
                )
                catalog.write(
                    lambda c: (
                        c.execute(
                            "UPDATE model_attempts SET charged=NULL,state='unknown' WHERE call_id=?",
                            (blocked.input_sha256,),
                        ).rowcount
                    )
                )
                with pytest.raises(PermissionError, match="unreconciled"):
                    recover()
                assert len(seen) == 4
            return
        if stop == "probe_mismatch":
            with pytest.raises(DispatchError) as caught:
                exercise(case, svc, connect, send=True)
            assert caught.value.diagnostic == "semantic_rejection" and len(seen) == 2
            assert [p for p, _ in rejected_probe(svc)] == [
                svc.latest(k).input_sha256 for k in (1, 2)
            ]
            assert not svc.latest(3) and not svc.latest(4)
            with pytest.raises(PermissionError, match="trial_unaccepted"):
                exercise(case, svc, connect, send=True)
            assert len(seen) == 2
            seen.clear()
            stop = ""
            with Database(
                tmp_path / "second.sqlite3",
                subject=cfg.subject,
                book_id=book_name(case, resample=True),
            ) as new:
                other = LeaseService(new, rt)
                result = exercise(case, other, connect, send=True, resample=True)
                assert result.text == text and len(seen) == 4
                assert (
                    result == exercise(case, other, connect, send=True, resample=True)
                    and len(seen) == 4
                )
                with pytest.raises(PermissionError, match="no_rejected_probe"):
                    rejected_probe(other)
            return
        if stop.startswith("prose_"):
            with pytest.raises(DispatchError) as caught:
                exercise(case, svc, connect, send=True)
            row = journal.load(db, svc.latest(4))
            assert caught.value.diagnostic == stop and row.status == "schema_error"
            assert not row.result.reply and len(seen) == 4
            packet, usage = rejected_draft(svc)
            assert packet == svc.latest(4).input_sha256 and usage == row.result.usage
            assert book_name(case, resample=True) != book_name(case)
            assert not db.read(lambda c: c.execute("SELECT 1 FROM writing_candidates").fetchone())
            with pytest.raises(PermissionError, match="trial_unaccepted"):
                exercise(case, svc, connect, send=True)
            assert len(seen) == 4
            return
        if stop in ("wrong_scope", "extra_field", "rewrite"):
            with pytest.raises(DispatchError) as caught:
                exercise(case, svc, connect, send=True)
            row = journal.load(db, svc.latest(3))
            if stop == "rewrite":
                assert caught.value.args == ("missing_approval",) and row.status == "accepted"
            else:
                assert caught.value.args == ("schema_error",)
                assert caught.value.diagnostic == (
                    "review_scope" if stop == "wrong_scope" else stop
                )
                assert row.status == "schema_error" and not row.result.reply
            assert len(seen) == 3 and not svc.latest(4)
            return
        if metered:
            target = int(stop[-1]) if stop[-1].isdigit() else 4
            owner, attr = {
                "journal_missing": (journal, "store"),
                "journal_settled": (svc, "receive"),
            }.get(stop, (meter.ledger, "settle"))
            original = getattr(owner, attr)

            def crash(*args, **kwargs):
                if len(seen) == target:
                    raise RuntimeError("lost_after_response")
                return original(*args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(owner, attr, crash)
                with pytest.raises(RuntimeError, match="lost_after_response"):
                    exercise(case, svc, connect, send=True)
            call = svc.latest(target)
            assert call.state == "unknown" and len(seen) == target
            clock.seconds += 91
            if stop == "journal_missing":
                assert journal.load(db, call) is None
                with pytest.raises(PermissionError, match="trial_pending"):
                    exercise(case, svc, connect, send=True)
                assert len(seen) == target and svc.latest(target) == call
                assert meter.ledger.balance(svc.book).held > 0
                return
            assert journal.load(db, call).status == "accepted"
            balance = meter.ledger.balance(svc.book)
            if stop == "journal_settled":
                assert balance.held == 0 and balance.settled == 4 * 31280
                assert exercise(case, svc, connect, send=False) is None
            else:
                assert balance.held > 0
                with pytest.raises(PermissionError, match="unreconciled"):
                    exercise(case, svc, connect, send=False)
            assert meter.ledger.balance(svc.book) == balance
            assert len(seen) == target and svc.latest(target) == call
        elif stop:
            apply = Committer.apply

            def interrupt(self, op, request, **kwargs):
                if op == "dispatch" and request.task_id == 4:
                    raise RuntimeError("stopped")
                return apply(self, op, request, **kwargs)

            def no_cap(*args):
                raise RuntimeError("stopped")

            with monkeypatch.context() as patch:
                if stop == "no_cap":
                    patch.setattr(Registry, "issue", no_cap)
                else:
                    patch.setattr(Committer, "apply", interrupt)
                with pytest.raises(RuntimeError, match="stopped"):
                    exercise(case, svc, connect, send=True)
            clock.seconds += 91
        first = exercise(case, svc, connect, send=True)
        assert first.text == text
        with pytest.raises(PermissionError, match="no_rejected_draft"):
            rejected_draft(svc)
        assert (
            first
            == exercise(case, svc, connect, send=False)
            == exercise(case, svc, connect, send=True)
        )
        assert len(seen) == 4
        if meter:
            assert (
                svc.latest(target).call_id == call.call_id
                and svc.latest(target).state == "complete"
            )
            assert meter.ledger.balance(svc.book).held == 0
            rows = catalog.read(
                lambda c: c.execute("SELECT state,charged FROM model_attempts").fetchall()
            )
            assert [tuple(r) for r in rows] == [("settled", 31280)] * 4
        assert db.read(lambda c: c.execute("SELECT count(*) FROM send_reviews").fetchone()[0]) == 1
        assert (
            db.read(lambda c: c.execute("SELECT mode FROM writing_candidates").fetchone()[0])
            == "trial"
        )


def test_case_R03_same_opening_only_changes_work_scale():
    from ops.flash_voice import run
    from ops.voice_samples import SCALES

    samples = [s for s, _ in SCALES]
    assert len({s.scene for s in samples}) == 1
    assert len({s.blocks("书")[1:] for s in samples}) == 1
    assert len({s.narration for s in samples}) == 3
    for s, expected in zip(samples, ("300000字", "1500000字", "3000000字"), strict=True):
        assert expected in s.narration
        assert "撕" not in s.basis and "1000至1000" not in s.basis
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["road_30w", "opening"], False)


def test_case_R03_opening_focus_only_changes_visible_narration():
    from dataclasses import replace

    from ops.flash_voice import run
    from ops.voice_samples import FOCUSED, SCALES

    for (a, high), (b, other), hint in zip(SCALES, FOCUSED, ("独有的生活",) * 3, strict=True):
        assert high == other and b.narration.startswith(a.narration)
        assert hint in b.narration and "谁还没得手" in b.narration
        assert replace(b, key=a.key, voice=a.voice) == a
        assert "撕" not in b.basis and book_name(a.key) != book_name(b.key)
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["road_30w", "road_300w_focus"], False)


def test_case_R03_same_turning_point_without_an_answer_key():
    from ops.flash_voice import run
    from ops.voice_samples import RECEIPTS

    samples = [s for s, _ in RECEIPTS]
    assert len({s.scene for s in samples}) == len({s.blocks("书")[1:] for s in samples}) == 1
    assert len({s.narration for s in samples}) == 3
    assert all(
        s.previous
        and "真回执" in s.scene.required
        and "得知缘由" in s.scene.stop
        and "老主顾" not in s.basis
        for s in samples
    )
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["receipt_30w", "road_150w_focus"], False)


def test_case_R03_inherited_seam_and_costly_choice():
    from dataclasses import replace

    from novel.planning.scale import CONTINUATION
    from ops.voice_samples import CHOICES, RECEIPTS

    for (s, mode), (t, high) in zip(RECEIPTS, CHOICES, strict=True):
        assert s.previous and s.previous == t.previous and mode == high
        assert replace(t, key=s.key, voice=s.voice) == s
        assert t.narration == s.narration + CONTINUATION and "接缝已写过" in t.narration
        assert "更容易的办法" in t.narration and book_name(s.key) != book_name(t.key)


def test_case_R03_precondition_not_dialogue_or_outcome():
    from dataclasses import replace

    from ops.flash_voice import run
    from ops.voice_samples import CAUSES, CHOICES

    for (a, mode), (b, other) in zip(CHOICES, CAUSES, strict=True):
        assert mode == other and replace(b, key=a.key, place=a.place) == a
        assert b.place.startswith(a.place) and "驮队" in b.place
        assert b.scene.stop == a.scene.stop and "老主顾" not in b.basis
        assert b.previous == a.previous and b.narration == a.narration
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["receipt_300w_choice", "receipt_300w_cause"], False)


def test_case_R03_turn_variants_preserve_seam_and_all_story_facts():
    from dataclasses import replace

    from ops.flash_voice import run
    from ops.voice_samples import CAUSES, TURNS

    for (old, mode), (new, other) in zip(CAUSES, TURNS, strict=True):
        assert mode == other and replace(new, key=old.key, voice=old.voice) == old
        assert new.narration.startswith(old.narration)
        extra = new.narration[len(old.narration) :]
        assert "当场" in extra and "回执" not in extra and "石梁" not in extra
        assert "老主顾" not in new.basis
        assert book_name(old.key) != book_name(new.key)
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run(["receipt_300w_cause", "receipt_300w_turn"], False)


def test_case_R03_same_opening_different_information_only():
    from dataclasses import replace

    from ops.reading_cases import TAPE
    from ops.voice_samples import HARBOR

    assert len(HARBOR) == 3
    base = HARBOR[0][0]
    for (sample, high), level in zip(HARBOR, ("short", "regular", "detailed"), strict=True):
        assert not high and sample.place == TAPE.text(level)
        assert replace(sample, key=base.key, place=base.place) == base
        assert "外部书名" not in sample.basis and "外部人物" not in sample.basis
    assert TAPE.text("detailed").startswith(TAPE.text() + "\n")
    assert TAPE.text().startswith(TAPE.text("short") + "\n")
    assert "拍摄记录" not in TAPE.text() and "重播组" not in TAPE.text("short")


def test_case_R03_clarifying_the_disputed_fact_keeps_the_same_writing_assignment():
    from dataclasses import replace

    original, mode = NAMES["harbor_regular"]
    clarified, other = NAMES["harbor_dates"]
    assert mode == other and replace(clarified, key=original.key, place=original.place) == original
    assert clarified.place != original.place
    assert (
        clarified.place.partition("是谁填的字幕")[0]
        == original.place.partition("她拿不准错在哪儿")[0]
    )
    assert clarified.place.split("播出组急着")[-1] == original.place.split("播出组急着")[-1]


@pytest.mark.parametrize(
    "name", ["harbor_short", "harbor_regular", "harbor_detailed", "harbor_dates"]
)
def test_case_R03_prior_commission_is_read_only(name):
    from ops.flash_voice import run

    with pytest.raises(PermissionError, match="archived_trial"):
        run([name], True)


def test_case_R03_current_set_reuses_only_matching_contest():
    from ops.flash_voice import CURRENT, SEQUENCE

    assert CURRENT.keys() & SEQUENCE.keys() == {"contest_flow"}
    assert list(CURRENT.values()) == list(SEQUENCE.values())
    for key in set(CURRENT) - {"contest_flow"}:
        assert book_name(key) != book_name(key.removesuffix("_flex"))


@pytest.mark.parametrize("case", ["argument", "convergence"])
def test_case_R03_seam_changes_only_narration_and_keeps_prior_receipts(case):
    from dataclasses import replace

    from ops.flash_voice import CURRENT, run

    prior = case + "_flow_flex"
    trial = case + "_seam_flex"
    before, initial = CURRENT[prior]
    after, mode = NAMES[trial]
    assert mode is initial is False
    assert replace(after, key=before.key, voice=before.voice) == before
    old = {b.slot: b.text for b in before.blocks("comparison")}
    new = {b.slot: b.text for b in after.blocks("comparison")}
    assert old.keys() == new.keys()
    assert [k for k in old if old[k] != new[k]] == ["叙述"]
    assert old["接缝"] == before.previous.splitlines()[-1]
    assert new["叙述"] in after.basis and book_name(trial) != book_name(prior)
    with pytest.raises(PermissionError, match="mixed_trial_versions"):
        run([prior, trial], False)
