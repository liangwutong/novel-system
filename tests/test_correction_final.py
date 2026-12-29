"""N07. A corrected memory needs a fresh F05, while the signed text stays identical."""

import json

import pytest

from novel.core.rights import Receiver
from novel.delivery.check import FinalCheck, manifest
from novel.delivery.check.originality import _windows
from novel.delivery.export import Export
from novel.memory.correction import Doubt, prepare
from novel.memory.replay import Replay, frames
from novel.memory.replay.projection import project
from tests.test_commission_verify import transport
from tests.test_correction_flow import LINE, answer, send
from tests.test_correction_flow import approved as approved
from tests.test_correction_flow import base as base
from tests.test_correction_flow import closing as closing
from tests.test_correction_flow import comparison_for as comparison_for
from tests.test_correction_flow import end as end
from tests.test_correction_flow import fixture as fixture
from tests.test_correction_flow import grouped_gate as grouped_gate
from tests.test_correction_flow import grouped_passed as grouped_passed
from tests.test_correction_flow import library as library
from tests.test_correction_flow import locked as locked
from tests.test_correction_flow import opened as opened
from tests.test_correction_flow import ready as ready
from tests.test_correction_flow import released as released
from tests.test_correction_flow import source as source
from tests.test_correction_flow import two as two
from tests.test_delivery_check import answer as final_answer

pytestmark = pytest.mark.offline


def test_case_N07_recheck_after_correction_keeps_lock_and_restarts_export(locked, approved):
    gate, original = locked
    read = gate.db.read
    replay = Replay(gate.service, gate.store)

    def inspect(s):
        return read(lambda c: manifest.read(c, gate.store, s))

    def check(s, gw=None):
        return FinalCheck(
            gw or gate.release.gateway,
            Receiver("F05", "deepseek", "cn", 0, False, False),
            gate.comparison,
            s,
        )

    def review(s):
        worker = check(s)
        assert worker.schedule() == "F05"
        job = worker.job()
        packet = worker.gateway.prepare(job)
        value = final_answer(inspect(s))
        for finding in value["逐项"]:
            finding["章段和引句"][0]["引句"] = LINE
        tape, gateway = transport(approved[1], job.step, packet.frozen, value)
        assert check(s, gateway).execute() == "satisfied"
        tape.finish()

    first = inspect(original)
    review(original)
    e = read(lambda c: project(c, original, first.frames)).events[0]
    doubt = Doubt("误认", "递账册的沈禾和后文同名者是同一人吗？", (e.event,), ((1, 1, 2),))
    case = read(lambda c: prepare(c, gate.store, original, doubt))
    after = send(approved, gate, case, answer("拆分")).actual
    out = Export(gate.service, gate.store)
    with pytest.raises(ValueError):
        check(original).freeze()
    with pytest.raises(ValueError, match="not_frozen"):
        out.publish()
    second = inspect(after)
    assert first.digest != second.digest and first.pages == second.pages
    assert read(lambda c: frames(c, gate.store, after)) == first.frames
    assert second.frames == first.frames
    assert second.root != first.root and replay.resume().task == second.root
    # Detached occurrences keep their source but have no shared actor in the comparison.
    before, now = (next(_windows(doc, gate.comparison)).steps for doc in (first, second))
    assert before[0].actor == before[1].actor and now[0].actor != now[1].actor
    assert [x.evidence for x in now] == [x.evidence for x in before]
    review(after)
    edition = check(after).freeze()
    assert edition.candidate.digest == second.digest
    assert check(after).freeze() == edition
    point = replay.resume()
    assert point.stage == "export" and (point.task,) == edition.receipt.successors
    result = out.publish()
    assert out.publish() == result
    assert json.loads((result.directory / "版本清单.json").read_bytes())["version"] == second.digest
    assert LINE in (result.directory / "正文.txt").read_text()
    with pytest.raises(ValueError, match="stale_correction"):
        read(lambda c: prepare(c, gate.store, after, doubt))
