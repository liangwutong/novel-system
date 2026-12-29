"""D14. Commission to provisional chapter, using the actual stream/decision paths."""

import json

import pytest

from novel.core.material import Domain
from novel.core.runtime import Phase
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from novel.writing import receive
from tests.test_commission_extract import meter
from tests.test_commission_verify import transport
from tests.test_gateway_approval import digest, encode
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_release import PASS, TASK, prepare, send
from tests.test_release import assigned as assigned
from tests.test_release_projection import released as released
from tests.test_titles import source as source
from tests.transport import Replay

pytestmark = pytest.mark.offline
PROSE = "“查本书？”沈禾把账册紧了紧。\r\n\r\n等船靠岸，他准备把原账册交给许川。"
START = "沈禾按住了原账册。\n"
END = "许川伸手来接，他却迟迟没有松手。"


def start(assigned, replay=None):
    from novel.writing.draft import DraftRun

    return DraftRun(prepare(assigned, replay))


@pytest.fixture
def approved(assigned):
    send(assigned, "P08", TASK)
    send(assigned, "W01", PASS)
    return assigned


def tape(assigned, packet, text, finish="stop"):
    _, svc, _, _ = assigned[1]
    f = packet.frozen
    raw = json.loads(f.data)
    body = json.loads(raw["body"])
    assert body["stream"] and not body.get("tools") and not body.get("response_format")
    assert len(body["messages"]) == 2
    assert packet.compiled.template.parts == ("B02", "W04")
    assert "船主等着结账" not in packet.compiled.user
    model = body["model"]
    assert model == "deepseek-flash" and body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body
    frames = []
    for i, part in enumerate((text[:5], text[5:])):
        delta = dict(content=part, reasoning_content=None)
        frame = dict(
            id="river",
            model=model,
            choices=[dict(index=0, delta=delta, finish_reason=finish if i else None)],
        )
        if i and finish:
            frame["usage"] = meter(102, 68)
        frames.append("data: " + encode(frame).decode() + "\n\n")
    if finish:
        frames.append("data: [DONE]\n\n")
    event = dict(
        name="直写",
        request=raw,
        sha256=f.fingerprint,
        frames=frames,
        after=[],
        bindings={},
        output_marks=[],
        fault=None,
        evidence=False,
    )
    deps = dict(
        rules="D14",
        models=model,
        materials=digest(encode(raw["context"]["materials"])),
        protocol="W04-text",
        prompts=raw["context"]["template"],
    )
    data = encode(
        dict(
            schema=1,
            case="D14",
            reviewed=True,
            dependencies=deps,
            initial="start",
            assertions=["raw_stream", "one_candidate"],
            events=[event],
        )
    )
    return Replay(svc.runtime, data, digest(data), dependencies=deps)


def write(assigned, text, finish="stop"):
    worker = start(assigned)
    assert worker.status() == "W04"
    packet = worker.release.writing.prepare(worker.job())
    replay = tape(assigned, packet, text, finish)
    result = start(assigned, replay).execute()
    replay.finish()
    return result


def review(assigned, answer=PASS):
    worker = start(assigned)
    assert worker.status() == "W01"
    job = worker.job()
    assert job.schema.key.card == "W01" and len(job.review_items) == 1
    frozen = worker.release.gateway.prepare(job).frozen
    replay, _ = transport(assigned[1], job.step, frozen, answer)
    start(assigned, replay).execute()
    replay.finish()
    return job


def test_case_D14_intention_is_only_one_pending_chapter(approved):
    _, (_, svc, store, _), s, p = approved
    worker = start(approved)
    assert worker.job().schema.key.card == "W04" and not worker.job().tools
    write(approved, PROSE)
    assert start(approved).status() == "ready"
    c = start(approved).result()
    assert (
        c.text == PROSE
        and c.chars == receive.count(PROSE)
        and c.branch == p.branch
        and c.parent == p.task
    )
    assert (
        c.version.text.source.domain is Domain.CANDIDATE
        and c.version.text.source.branch == p.branch
    )
    assert len(c.version.paragraphs) == 3
    assert start(approved).execute() == c
    assert svc.db.read(lambda db: graph.head(db, svc.book)) == s
    assert not svc.db.read(lambda db: db.execute("SELECT 1 FROM chapters").fetchone())
    for task, key in [(c.extract_task, "V01"), (c.comparison_task, "C08")]:
        row = svc.db.read(lambda db, t=task: graph.current(db, svc.book, t))
        assert row["acceptance"] == key and row["state"] == "ready"
    call = svc.latest(c.writer)
    from novel.gateway.dispatch import journal

    saved = journal.load(svc.db, call)
    assert (
        call.attempt == 1
        and saved.result.usage.total_tokens == 170
        and saved.result.reply.content == PROSE
    )
    assert not svc.db.read(
        lambda db: db.execute("SELECT 1 FROM tasks WHERE acceptance='W03'").fetchone()
    )


@pytest.mark.parametrize(
    ("text", "finish", "kept"),
    [
        (START + "他想了", "length", START),
        ("沈禾还未说完", "length", ""),
        ("版本一：来了。\n版本二：走了。", "stop", ""),
        ("", "stop", ""),
        (START + "他说", None, ""),
    ],
    ids=["length", "uncertain", "mixed", "empty", "disconnected"],
)
def test_case_D14_reapprove_fragment_or_whole_new_scene(approved, text, finish, kept):
    first = prepare(approved).draft()
    write(approved, text, finish)
    worker = start(approved)
    with pytest.raises(ValueError):
        worker.result()
    assert worker.status() == "W01"
    job = review(approved)
    target, packet = job.review_items[0]
    assert job.blocks[-1].reason == first.fingerprint
    assert target.schema.key.mode == ("continue" if kept else "main")
    assert target.request.payload["draft"]["maximum"] == first.scene.maximum
    # U03 quotes use paragraph-internal coordinates. The separator belongs to
    # the retained body, not the last cited paragraph.
    tail = packet.compiled.manifest[-1]
    assert tail.text == ("沈禾按住了原账册。" if kept else first.scene.start)
    if kept:
        assert tail.source.quote == tail.text and tail.source.source.domain is Domain.CANDIDATE
        assert tail.source.source.branch == first.job.request.branch
    assert "他想了" not in packet.compiled.user and "版本二" not in packet.compiled.user
    write(approved, END)
    chosen = start(approved).result()
    assert chosen.revision == first.scene.revision + 1 and chosen.text == kept + END
    assert chosen.writer != first.job.request.task_id
    assert start(approved).execute() == chosen
    assert (
        worker.release.db.read(
            lambda c: c.execute("SELECT count(*) FROM writing_candidates").fetchone()[0]
        )
        == 1
    )


def test_case_D14_second_bad_response_stops_only_that_scene(approved):
    write(approved, "", "stop")
    review(approved)
    write(approved, "版本一：起。\n版本二：坐。")
    assert start(approved).status() == "paused"
    with pytest.raises(ValueError):
        start(approved).execute()
    assert not approved[1][1].db.read(
        lambda c: c.execute("SELECT 1 FROM candidate_handoffs").fetchone()
    )


def test_case_D14_restart_after_response_before_adoption(approved):
    _, (_, svc, _, clock), _, p = approved

    def stop(e):
        if e.phase == Phase.AFTER_RECEIVE:
            raise RuntimeError("crash")

    clock.pause = stop
    with pytest.raises(RuntimeError, match="crash"):
        write(approved, PROSE)
    clock.pause = lambda *_: None
    clock.seconds += 91
    # No matching W04 replay is available after restart.
    result = start(approved).execute()
    assert result.text == PROSE
    assert svc.latest(result.writer).attempt == 1


def test_case_D14_revoke_while_writing_does_not_publish(approved):
    from novel.planning import ending

    _, (_, svc, _, clock), s, p = approved

    def cancel(e):
        if e.phase == Phase.AFTER_SEND:
            svc.db.write(lambda c: ending.revoke(c, s, p.permit))

    clock.pause = cancel
    with pytest.raises((DispatchError, ValueError)):
        write(approved, PROSE)
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM writing_candidates").fetchone())
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM candidate_handoffs").fetchone())


@pytest.mark.parametrize(
    ("phase", "expected"), [(Phase.AFTER_SEND, "reconcile"), (Phase.AFTER_COMMIT, "handoff")]
)
def test_case_D14_lost_transport_ack_or_committed_full_response(approved, phase, expected):
    _, (_, svc, _, clock), _, _ = approved
    writer = prepare(approved).draft().job.request.task_id

    def stop(event):
        if event.phase == phase:
            raise RuntimeError("lost_ack")

    clock.pause = stop
    with pytest.raises(RuntimeError, match="lost_ack"):
        write(approved, PROSE)
    clock.pause = lambda *_: None
    clock.seconds += 91
    recovered = start(approved)
    assert recovered.status() == expected
    if expected == "reconcile":
        with pytest.raises(ValueError):
            recovered.execute()
        assert svc.latest(writer).state == "unknown"
        assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM draft_retries").fetchone())
    else:
        assert recovered.execute().text == PROSE
    assert svc.latest(writer).attempt == 1
