"""N01. The closing reader sees the same signed scene boundaries as V02."""

import json
from dataclasses import replace

import pytest

from novel.planning import ending
from novel.verify import overlap, review
from novel.verify.ending import materials
from tests import test_review_flow as flow
from tests import test_terminal_flow as terminal
from tests.test_coverage_review import merged
from tests.test_scene_chain import one, run
from tests.test_scene_chain import two as two
from tests.test_terminal_flow import base as base
from tests.test_terminal_flow import closing as closing
from tests.test_terminal_flow import comparison_for as comparison_for
from tests.test_terminal_flow import end as end
from tests.test_terminal_flow import fixture as fixture
from tests.test_terminal_flow import library as library
from tests.test_terminal_flow import opened as opened
from tests.test_terminal_flow import ready as ready
from tests.test_terminal_flow import released as released
from tests.test_terminal_flow import source as source
from tests.test_terminal_protocol import _assess, answer

pytestmark = pytest.mark.offline


@pytest.fixture
def approved(two):
    return two


@pytest.fixture
def grouped_passed(approved, library):
    _, case, s, _ = approved
    options = dict(moments=(1, 2))
    one(approved, 1, **options)
    one(approved, 2, **options)
    agg = merged(run(approved, **options))
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    audit = flow.audit(approved).result()
    assert audit.passed and audit.aggregate == agg
    probe = terminal.compare.run(overlap, approved, library, effective=review.assessed)
    report = probe.run()
    assert report.passed
    checks = audit, probe, report, terminal.named(case, s, agg.candidate.version.text.sha256)
    worker = terminal.worker(approved, checks)
    assert worker.schedule() == "F04"
    job = worker.job()
    frozen = worker.gateway.prepare(job).frozen
    reply = answer(worker.packet())
    replay, gw = flow.pickup.transport(case, job.step, frozen, reply)
    result = terminal.worker(approved, checks, gw).execute()
    replay.finish()
    assert result.passed
    return checks


def test_case_N01_terminal_group_clock_and_handoff_are_not_interchangeable(
    approved, grouped_passed
):
    worker = terminal.worker(approved, grouped_passed)
    packet = worker.packet()
    assert packet.viewpoint == "分场" and packet.moment == 2
    scenes = json.loads(packet.blocks[0].text)["分场"]
    assert [(g["视角"], g["时点"], g["起段"], g["止段"]) for g in scenes] == [
        ("全知", 1, 1, 3),
        ("沈禾", 2, 4, 4),
    ]
    assert [b.moment for b in packet.blocks if b.scope == "draft"] == [1, 1, 1, 2]
    assert packet.balances == {3: 0} and packet.credits[0].events[-1] == packet.changes[1]
    focused = materials.focused(packet, [4])
    assert [b.moment for b in focused.blocks if b.slot == "兑现证据" and b.scope == "draft"] == [
        1,
        2,
    ]
    assert worker.result().candidate == packet.aggregate.candidate
    req = packet.requirements[3]

    # The prescribed day must match the receipt, not another scene or the packet's ceiling.
    def prescribed(day):
        return replace(
            packet,
            requirements={3: replace(req, record=replace(req.record, day=day, story=f"第{day}日"))},
        )

    assert _assess(prescribed(1), answer(packet)) == "passed"
    with pytest.raises(ValueError, match="wrong_terminal_time"):
        _assess(prescribed(2), answer(packet))
    _, (_, svc, store, _), s, plan = approved
    assert svc.db.read(lambda c: ending.active(c, s, plan.permit))
    doc = packet.aggregate.candidate
    altered = replace(doc, manifest=dict(doc.manifest, calls=doc.manifest["calls"][::-1]))
    with pytest.raises(ValueError):
        svc.db.read(
            lambda c: materials.prepare(
                c, store, s, plan, None, replace(packet.aggregate, candidate=altered)
            )
        )
