"""T02 / T10. Count only final net removals, even after approval refits."""

import json
from dataclasses import asdict, replace

import pytest

from novel.core.material import RecordRef
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.learning.compose import compile_material
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget
from novel.storage.commit import Change
from tests.test_active_examples import registered, review
from tests.test_active_limits import REQUEST, build
from tests.test_active_limits import roles as roles
from tests.test_dispatch_journal import OK, save
from tests.test_lease import KEY, begin
from tests.test_lease import book as book

pytestmark = pytest.mark.offline


def test_case_T02_active_counts_are_outside_identity(roles):
    role = roles[RoundKey("W04")]
    base = build(role)
    old = Block("本书原段", "回想。" * 60000, RecordRef(REQUEST.book_id, "旧段", 12, 1), trim="old")
    hidden = replace(old, text="不要送出", moment=12)
    synopsis = replace(old, text="往事", trim="summary")
    trimmed = build(role, old, hidden, synopsis, old)
    assert trimmed == base and trimmed.fingerprint == base.fingerprint
    fit = trimmed.fit
    assert fit.filtered_or_duplicate == 2 and fit.seam_overlap == 0
    assert fit.removed_summary == fit.removed_old == 1
    assert fit.blocks_before == fit.blocks_after + 2
    assert fit.input_before > trimmed.usage.window
    assert all(type(v) is int for v in asdict(fit).values())


def test_case_T02_active_external_refit_restores_summary(tmp_path, monkeypatch):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, create, _, sent):
        job, ext = create(RoundKey("W04"))
        short = Block(
            "本书原段", "往事", RecordRef(job.request.book_id, "前情", 93, 1), trim="summary"
        )
        job = replace(job, blocks=(*job.blocks, short))
        plain = compile_material(job, replace(ext, question=None))
        usage = plain.usage
        tight = Budget(effective_limit=usage.input_tokens + usage.output + 3000)
        large = replace(ext, question="当事人如何作答？" * 200)
        bound = story.bind(replace(job, external=large, budget=tight))
        assert not bound.external.question
        packet = story.gateway.prepare(bound)
        fit = packet.compiled.fit
        assert fit.external_before == fit.external_after == 1
        assert fit.removed_summary == 0 and fit.removed_question == 1
        assert short in packet.compiled.manifest and not sent


@pytest.mark.parametrize("keep", [True, False])
def test_case_T10_active_context_follows_actual_wire_through_review(tmp_path, monkeypatch, keep):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, create, _, sent):
        gw = story.gateway
        base, ext = create(RoundKey("W04"))
        plain = gw.prepare(story.bind(base))
        if not keep:
            usage = plain.compiled.usage
            base = replace(
                base, budget=Budget(effective_limit=usage.input_tokens + usage.output + 3000)
            )
        story.probe("W01", send=True)
        story.probe("W04", send=True)
        job = story.bind(replace(base, external=ext))
        packet = gw.prepare(job)
        if not keep:
            assert job.external is None and packet.frozen == plain.frozen

        def claim(n):
            req = job.request
            key = LogicalKey(f"{req.book_id}.task", req.run_id, "root", "turn", "main", n)
            return gw.service.claim(n, "执行", key)

        approved = review(story, job)
        approved.submit(gw, claim(18))
        gw.dispatch(
            job,
            claim(19),
            expected=packet.frozen.fingerprint,
            check=lambda text: text == "春雨",
            write=lambda c, h, value, ref: Change(h, (RecordRef(h.book_id, "候选", 19, 1),)),
        )
        call = gw.service.latest(19)
        saved = journal.load(gw.service.db, call)
        data = saved.context
        assert journal.load(gw.service.db, gw.service.latest(18)).context["purpose"] == "review"
        assert data["purpose"] == "writer" and data["reasoning"] == packet.wire.route.reasoning
        assert data["stream"] and not data["reconstructed"]
        assert data["wire_bytes"] == len(sent[-1]["body"].encode()) == len(packet.wire.body)
        assert data["input_bound"] == packet.wire.input_bound
        assert data["estimated_input"] == packet.compiled.usage.input_tokens
        assert data["window"] == packet.compiled.usage.window
        assert (
            data["margin"] + data["remaining"] + data["output_limit"] + data["estimated_input"]
            == data["window"]
        )
        assert data["external_use"] == ("example" if keep else None)
        assert data["fit"]["external_before"] == 1 and data["fit"]["external_after"] == int(keep)
        assert data["fit"]["removed_example"] == data["fit"]["removed_question"] == int(not keep)
        encoded = json.dumps(data, ensure_ascii=False)
        assert all(
            word not in encoded
            for word in (
                "灯亮",
                "春雨",
                "本书材料",
                ext.question,
                call.call_id,
                job.request.book_id,
            )
        )
        assert journal.load(gw.service.db, call).context == data


def test_case_T05_active_old_journal_load_does_not_backfill(book):
    _, svc = book
    call = begin(svc, svc.claim(1, "甲", KEY))
    ref = save(journal, svc.db, call)
    saved = journal.load(svc.db, call)
    assert saved.context is None and saved.result == OK
    assert ref == saved.result_ref == save(journal, svc.db, call)
