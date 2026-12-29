"""E12. A single volume carries its earlier evidence and actual counts to the reader."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest

from novel.bootstrap import config, intake
from novel.commit.publish import Publisher
from novel.core.length import count
from novel.delivery.check.protocol import Report, assess
from tests import test_delivery_flow as flow
from tests.test_export import files, publisher
from tests.test_terminal_prefix import approved as approved
from tests.test_terminal_prefix import assigned as assigned
from tests.test_terminal_prefix import base as base
from tests.test_terminal_prefix import comparison_for as comparison_for
from tests.test_terminal_prefix import ending_gate as ending_gate
from tests.test_terminal_prefix import ending_plan as ending_plan
from tests.test_terminal_prefix import fixture as fixture
from tests.test_terminal_prefix import last_root as last_root
from tests.test_terminal_prefix import library as library
from tests.test_terminal_prefix import opened as opened
from tests.test_terminal_prefix import planned as planned
from tests.test_terminal_prefix import ready as ready
from tests.test_terminal_prefix import released as released
from tests.test_terminal_prefix import source as source

pytestmark = pytest.mark.offline


def test_case_E12_two_chapter_early_fulfilment_survives_freeze(request, monkeypatch):
    load = config.load_config
    monkeypatch.setattr(config, "load_config", lambda *a, **kw: load(*a, **kw, target_chars=100000))
    gate = request.getfixturevalue("ending_gate")
    assignment = request.getfixturevalue("ending_plan")
    cfg = assignment[1][0]
    locked = gate, Publisher(gate).submit(gate.prepare("锁终章").request)
    doc = flow.inspect(*locked)
    first, second = doc.pages[1, 1], doc.pages[2, 1]
    assert "许川收到原账册" in first and "查清2号船" in second
    (req,) = doc.requirements
    assert not doc.missing and req.number == 3 and req.start == req.stop == 1
    assert {n for n, *_ in req.evidence} == {1}
    manifest = json.loads(doc.manifest)
    words = [count(first), count(second)]
    assert manifest["words"] == manifest["volumes"][0]["words"] == sum(words)
    assert [ch["words"] for ch in manifest["chapters"]] == words
    assert [ch["title"] for ch in manifest["chapters"]] == ["第1章", "第2章"]
    value = flow.answer(doc)
    value["复核范围"] = [1, 2]
    value["逐项"][0].update(
        核对范围=[1, 2],
        核验号=[f.receipt for f in doc.frames],
        章段和引句=[dict(章号=1, 位置="正文", 段号=1, 引句=first)],
    )
    assert assess(doc, Report(**value)) == "satisfied"
    for changes in (
        dict(核对范围=[1]),
        dict(核验号=[doc.frames[-1].receipt]),
        dict(章段和引句=[dict(章号=2, 位置="正文", 段号=1, 引句=second)]),
    ):
        bad = deepcopy(value)
        bad["逐项"][0].update(changes)
        with pytest.raises(ValueError):
            assess(doc, Report(**bad))
    run = flow.checker(locked)
    assert run.schedule() == "F05"
    job = run.job()
    packet = run.gateway.prepare(job)
    wire = packet.compiled.user
    assert all(x in wire for x in (first, second, "第1卷", "第1章", "第2章", *req.quotes))
    tape, client = flow.pickup.transport(assignment[1], job.step, packet.frozen, value)
    assert flow.checker(locked, client).execute() == "satisfied"
    tape.finish()
    frozen = run.freeze()
    assert flow.checker(locked).freeze() == frozen and frozen.candidate.digest == doc.digest
    edition = publisher(locked).publish()
    assert publisher(locked).publish() == edition
    payload = files(edition.directory)
    assert payload["正文.txt"] == f"第1卷\n\n第1章\n\n{first}\n\n第2章\n\n{second}\n".encode()
    assert payload["目录.txt"] == "第1卷\n  第1章\n  第2章\n".encode()
    public = json.loads(payload["版本清单.json"])
    assert public["version"] == doc.digest and [r["sha256"] for r in public["chapters"]] == [
        sha256(text.encode()).hexdigest() for text in (first, second)
    ]
    assert intake.collect(cfg, gate.book)["receipt_id"] == edition.receipt
    assert all(x in wire for x in ("中篇", "100000", "字数只供估计", f'"正文实数":{sum(words)}'))
