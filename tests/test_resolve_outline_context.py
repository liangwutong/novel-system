"""D03. A short commission is readable in full without borrowing evidence or attachments."""

import json

import pytest

from novel.book import resolve
from novel.bootstrap.database import book_database, catalog_database
from novel.gateway.dispatch import Gateway
from novel.prompts.compile import CompileError
from novel.prompts.routes import FLASH
from ops import story_serial
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import THIRD, entry, meter
from tests.test_commission_resolve import group, person, proposal
from tests.test_extract_outline_context import account
from tests.test_gateway_approval import ALLOW
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline
LINES = [
    "故事从林舟入堡的那天写起。",
    "林舟点燃烽火。",
    "林舟将求援信系在箭上。",
    "林舟射出羽箭。",
    "林舟跑下城墙。",
    "林舟闩上北门。",
    "林舟与伤员合力推动绞盘。",
    "林舟听见救兵的号角。",
    "林舟挥旗回应。",
    "林舟认出兄长的坐骑。",
    "林舟吩咐众人放下吊桥。",
    "那匹马背上其实空无一人。",
]


def extraction(first, last):
    items, cover = [], []
    for n in range(first, last + 1):
        owned = 1 < n < len(LINES)
        if owned:
            item = entry(len(items) + 1, n, LINES[n - 1], "未来硬要求", LINES[n - 1][2:-1])
            item["原称与内容"]["原称"] = "林舟"
            items.append(item)
        cover.append(dict(段号=n, 条目序号=[len(items)] if owned else []))
    return dict(条目=items, 段落覆盖=cover, 待回查=[])


@pytest.mark.parametrize("limited", [False, True])
def test_case_D03_outline_context_and_frozen_scope(commission, tmp_path, monkeypatch, limited):
    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_text("\n".join(LINES))
    book = submit()["book_id"]
    queue, messages = [], []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            body = json.loads(envelope["body"])
            if envelope["context"]["purpose"] == "probe" and envelope["locator"]["card"] == "W01":
                response = {"条目": [ALLOW]}
            elif envelope["context"]["purpose"] == "probe":
                response = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                card, expected, response = queue.pop(0)
                assert envelope["locator"]["card"] == card and expected == fingerprint
                if card == "I02":
                    messages.append(body["messages"][1]["content"])
            frame = event(
                FLASH, encode(response).decode(), "stop", stream=False, usage=meter(350, 80)
            )
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    with catalog_database(cfg) as cat:
        billing = account(cat, rt)

        def run(stage, send=False):
            return story_serial.run(
                cfg, billing, book_id=book, replay=Tape(), through=stage, send=send
            )

        assert run("I01")["stage"] == "D02_pending"
        with book_database(cfg, book) as db:
            batches = db.read(
                lambda c: c.execute(
                    "SELECT first_no,last_no,packet,manifest FROM extract_batches ORDER BY batch"
                ).fetchall()
            )
            for first, last, packet, manifest in batches:
                assert json.loads(manifest)["reading"] == "outline"
                queue.append(("I01", packet, extraction(first, last)))
        assert run("I01", True)["stage"] == "D02" and not queue

        # Simulate a deployment where even a single group plus the full outline cannot fit.
        original = Gateway.prepare

        def reduced(self, job):
            if job.schema.key.card == "I02" and any("主大纲原序" in b.text for b in job.blocks):
                raise CompileError("split_required")
            return original(self, job)

        with monkeypatch.context() as m:
            if limited:
                m.setattr(Gateway, "prepare", reduced)
            parts = run("I02")["remaining"]
        assert len(parts) == (4 if limited else 2)
        with book_database(cfg, book) as db:
            for part in parts:
                rows = db.read(
                    lambda c, part=part: c.execute(
                        """SELECT x.candidate,b.packet,t.revision FROM resolve_candidates x
                    JOIN resolve_batches b USING(book_id,part) JOIN tasks t USING(book_id,task_id)
                    WHERE b.book_id=? AND b.part=? ORDER BY x.candidate""",
                        (book, part),
                    ).fetchall()
                )
                assert len(rows) <= (3 if limited else 5)
                assert rows[0]["revision"] == (6 if limited else 7)
                names = [(person(n, "林舟"), n + 1, LINES[n]) for n, _, _ in rows]
                queue.append(("I02", rows[0]["packet"], proposal(group(names))))
        assert run("I02", True)["stage"] == "D03"
        assert run("I02", True)["stage"] == "D03" and not queue
    assert len(messages) == len(parts)
    assert all(THIRD not in msg for msg in messages)
    if limited:
        assert LINES[-1] not in messages[0]
    else:
        for msg in messages:
            assert "主大纲原序" in msg
            offsets = [msg.rindex(line) for line in LINES]
            assert offsets == sorted(offsets)
    with book_database(cfg, book) as db:
        data = db.read(lambda c: resolve.results(c, book))
    assert set(data.candidates) == set(range(1, 11))
    # A valid sentence from another part of the same commission is still not this claim's proof.
    wrong = proposal(group([(person(1, "林舟"), len(LINES), LINES[-1])]))
    assert resolve.verify(resolve.Proposal.model_validate(wrong), {1: data.candidates[1]}) is None
