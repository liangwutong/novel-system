"""E05. Replay actual W04 messages and approve a separate, tightly scoped V04 stream."""

import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from novel.core.material import RecordRef, Request
from novel.gateway.budget import Wait
from novel.gateway.dispatch import DispatchError
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.workflow import graph
from tests import test_draft as first
from tests.test_commission_verify import transport
from tests.test_draft import approved as approved
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source
from tests.test_gateway_approval import digest, encode
from tests.test_release import PASS, prepare
from tests.transport import Replay

pytestmark = pytest.mark.offline


def tape(assigned, packet, text, finish="stop"):
    frozen = packet.frozen
    raw = json.loads(frozen.data)
    body = json.loads(raw["body"])
    assert packet.compiled.template.parts == ("B02", "V04")
    assert body["stream"] and not body.get("tools") and not body.get("response_format")
    assert len(body["messages"]) == 2
    frame = dict(
        id="revise",
        model=body["model"],
        choices=[dict(index=0, delta=dict(content=text), finish_reason=finish)],
        usage=dict(prompt_tokens=120, completion_tokens=55),
    )
    frames = ["data: " + encode(frame).decode() + "\n\n"]
    if finish:
        frames.append("data: [DONE]\n\n")
    event = dict(
        name="返修",
        request=raw,
        sha256=frozen.fingerprint,
        frames=frames,
        after=[],
        bindings={},
        output_marks=[],
        fault=None,
        evidence=False,
    )
    deps = dict(
        rules="E05",
        models=body["model"],
        materials=digest(encode(raw["context"]["materials"])),
        protocol="V04-text",
        prompts=raw["context"]["template"],
    )
    data = encode(
        dict(
            schema=1,
            case="E05",
            reviewed=True,
            dependencies=deps,
            initial="draft",
            assertions=["bounded_replacement"],
            events=[event],
        )
    )
    return Replay(assigned[1][1].runtime, data, digest(data), dependencies=deps)


def test_case_E05_original_and_continuation_reconstruct_only_physical_disclosures(approved):
    from novel.verify.revise import writer

    first.write(approved, first.START + "他想了", "length")
    first.review(approved)
    c = first.write(approved, first.END)
    run = prepare(approved)
    plan, view, row, _ = run.db.read(lambda db: run.restore(db, c.parent))
    original = run._draft(plan, view, row)
    history = writer.history(run, original, c)
    assert [b.reason for b in history] == [x["packet"] for x in c.manifest["calls"]]
    assert all(b.scope == "private" and b.slot == "既发材料" for b in history)
    assert "沈禾按住了原账册。" in history[1].text and "他想了" not in history[1].text
    late = replace(
        c, manifest=dict(c.manifest, calls=c.manifest["calls"] + [dict(task=555, mode="main")])
    )
    assert writer.history(run, original, late) == history
    calls = list(c.manifest["calls"])
    calls[0] = dict(calls[0], call_id=calls[1]["call_id"])
    with pytest.raises(ValueError, match="changed_writer_call"):
        writer.history(run, original, replace(c, manifest=dict(c.manifest, calls=calls)))
    run.gateway.approval.revoke(history[-1].reason)
    with pytest.raises((ValueError, DispatchError)):
        writer.history(run, original, c)


def test_case_E05_precompile_then_review_and_deliver_replacement_only(approved):
    from novel.verify.revise import writer

    c = first.write(approved, first.PROSE)
    run = prepare(approved)
    plan, view, row, _ = run.db.read(lambda db: run.restore(db, c.parent))
    original = run._draft(plan, view, row)
    history = writer.history(run, original, c)
    assert len(history) == 1 and original.fingerprint == history[0].reason
    _, case, s, _ = approved
    b = run.book
    task = run.db.read(lambda db: db.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0])
    revision = c.revision + 1
    req = Request(b, "planning", task + 1, "修此段", s, dict(patch="a" * 64), branch=plan.branch)
    ref = RecordRef(b, "修订单", req.task_id, revision)
    before = c.version.excerpt(1, 0, 1, c.version.paragraphs[0].end)
    end = c.version.paragraphs[-1]
    target = c.version.excerpt(3, 0, 3, end.end - end.start)
    blocks = (
        Block("视角", view.viewpoint, ref),
        Block("修改范围", "仅交第三段的替换文字，不含两侧接缝。", ref),
        Block("问题", "收件动作尚未完成。", ref),
        Block("通过条件", "许川接到原账册。", ref),
        Block("接缝", before.quote, before, scope="draft"),
        Block("待换原文或原意", target.quote, target, scope="draft"),
        Block("接缝", "章末，无右接缝。", ref),
    )

    def ready(materials):
        return writer.prepare(run, req, original, revision=revision, blocks=materials)

    with pytest.raises(ValueError):
        ready((replace(blocks[0], scope="private"), *blocks[1:]))
    draft = ready(blocks)
    packet = run.writing.prepare(draft.job)
    assert packet.compiled.manifest == blocks
    assert view.basis not in packet.compiled.user and view.limits not in packet.compiled.user
    assert (
        draft.job.schema.key == RoundKey("V04")
        and draft.job.request.payload["draft"]["revision"] == revision
    )
    assert draft.job.request.payload["source"] == req.fingerprint
    run.db.write(
        lambda db: graph.add(
            db,
            b,
            "planning",
            (
                graph.Task(task, "check", s.snapshot_id, "核返修", "W01", chapter=1),
                graph.Task(
                    task + 1, "write", s.snapshot_id, "返修", "V04", chapter=1, revision=revision
                ),
            ),
            (graph.Edge(task + 1, task),),
        )
    )
    assert ready(blocks).fingerprint == draft.fingerprint
    approval = Request(
        b, "planning", task, "审返修", s, dict(packet=draft.fingerprint), branch=plan.branch
    )
    with pytest.raises(DispatchError, match="missing_approval"):
        run.gateway.approval.require(draft.job, packet)
    with pytest.raises(DispatchError, match="history_changed"):
        writer.review(run, approval, draft, limits=view.limits, basis=view.basis, history=())
    review = writer.review(
        run, approval, draft, limits=view.limits, basis=view.basis, history=history
    )
    assert review.job.blocks[-1] == history[0] and review.job.blocks[5].text == view.basis
    replay, _ = transport(case, 1, run.gateway.prepare(review.job).frozen, PASS)
    check = prepare(approved, replay)
    review.run(check.gateway, check._claim)
    replay.finish()
    with pytest.raises(DispatchError, match="missing_approval"):
        changed = ready((blocks[0], blocks[1], replace(blocks[2], text="改写全章。"), *blocks[3:]))
        run.gateway.approval.require(changed.job, run.writing.prepare(changed.job))
    replay = tape(approved, packet, "许川从沈禾手中接了原账册。")
    active = prepare(approved, replay)
    with (
        patch.object(active.writing, "dispatch", side_effect=Wait("backoff", 3)),
        pytest.raises(Wait),
    ):
        writer.submit(active, draft, active._claim)
    assert active.db.read(lambda db: graph.current(db, b, task + 1)["state"]) == "waiting"
    assert active.service.latest(task + 1) is None
    case[3].seconds += 4
    result = writer.submit(active, draft, active._claim)
    replay.finish()
    assert result.fingerprint == draft.fingerprint
    assert result.receipt.outputs == (RecordRef(b, "待核稿", task + 1, revision),)
    assert active.db.read(lambda db: graph.head(db, b)) == s
    assert first.start(approved).result().text == first.PROSE
