"""Explicitly invoked child only. Terminate without teardown of any worker, file or connection."""

import json
import os

import pytest

from novel.commit.publish import Publisher, evidence
from novel.core.runtime import Phase
from novel.prompts.routes import flash_replay

pytestmark = pytest.mark.offline
pytest_plugins = ("tests.test_publish",)


@pytest.fixture(autouse=True)
def parent_replay():
    # The subprocess does not inherit the archived Flash context of test_replay_crash.
    with flash_replay():
        yield


def test_interrupt(tmp_path, terminal_case, approved, monkeypatch):
    gate, request = terminal_case
    cfg, _, _, clock = approved[1]
    assert cfg.gateway.replay and not cfg.gateway.outbound
    calls = gate.db.read(lambda c: c.execute("SELECT count(*) FROM task_calls").fetchone()[0])
    (tmp_path.parent / "origin.json").write_text(
        json.dumps([tmp_path.name, gate.book, clock.seconds, calls])
    )
    point = os.environ["E10_INTERRUPT"]
    write = evidence.write

    def during(c, *args):
        assert (
            c.in_transaction
            and c.execute("SELECT 1 FROM source_paragraphs WHERE domain='final'").fetchone()
        )
        if point == "text":
            os._exit(81)
        # SQLite traces the statement before execution. The first span follows the event rows.
        if point == "events":
            c.set_trace_callback(trace)
        return write(c, *args)

    def trace(sql):
        if sql.lstrip().startswith("INSERT INTO chapter_event_spans"):
            os._exit(82)

    def committed(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            os._exit(83)

    if point == "commit":
        clock.pause = committed
    else:
        monkeypatch.setattr(evidence, "write", during)
    Publisher(gate).submit(request)
    raise AssertionError("missed lock checkpoint")
