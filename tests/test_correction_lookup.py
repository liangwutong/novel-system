"""N07. One B03 decision between an inconclusive V03 and a new, better evidenced V03."""

from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.memory.replay import frames
from novel.memory.replay.projection import project
from novel.prompts import RoundKey
from tests.test_commission_verify import transport
from tests.test_correction_flow import answer, reviewer, send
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

pytestmark = pytest.mark.offline
READER = Receiver("V03", "deepseek", "cn", 0, False, False)
SCOPE = ((1, 2, 3),)


@pytest.fixture
def question(locked):
    from novel.memory.correction import Doubt, lookup, prepare

    gate, snapshot = locked

    def load(c):
        event = project(c, snapshot, frames(c, gate.store, snapshot)).events[0]
        doubt = Doubt("误认", "沈禾当时认得来人吗？", (event.event,), ((1, 1, 1),))
        return prepare(c, gate.store, snapshot, doubt)

    return lookup, gate, gate.db.read(load)


def test_case_N07_lookup_sends_only_the_previous_evidence_and_cannot_repeat(question, approved):
    lookup, gate, case = question
    gateway = gate.release.gateway
    params = gate.store, READER, case, SCOPE

    def count():
        return gate.db.read(lambda c: c.execute("SELECT count(*) FROM task_calls").fetchone()[0])

    before = count()
    with pytest.raises(ValueError):
        lookup.expand(gateway, *params)
    assert before == count()
    original = send(approved, gate, case, answer())
    assert not lookup.expand(gateway, gate.store, READER, case, ())
    with pytest.raises(ValueError):
        lookup.job(gateway, gate.store, READER, case, ((1, 2, 999),))
    job = lookup.job(gateway, *params)
    assert job.schema.key == RoundKey("B03", "V03") and set(job.tools) == {"回读原段", "查本书"}
    packet = gateway.prepare(job)
    assert "当场接过" in packet.compiled.user and "去向" in packet.compiled.user
    assert "今夜不走" not in packet.compiled.user and "离开了渡口" not in packet.compiled.user
    assert lookup.job(gateway, *params).request == job.request
    with pytest.raises(ValueError):
        lookup.job(gateway, gate.store, READER, case, ((1, 2, 2),))
    request = dict(决定="查本书", 对象="沈禾", 具体问题="去向", 用途="回查同名", 已有线索="M1")
    replay, client = transport(approved[1], job.step, packet.frozen, request)
    larger = lookup.expand(client, *params)
    replay.finish()
    assert larger.quotes[:1] == case.quotes and len(larger.quotes) == 2
    assert "离开了渡口" in larger.quotes[-1].quote
    assert larger.key != case.key and reviewer(gate, case).execute() == original
    attempts = count()
    assert lookup.expand(gateway, *params) == larger and not lookup.job(gateway, *params)
    assert count() == attempts
    followup = answer()
    followup["已查范围"] = ["M1", "M2"]
    assert send(approved, gate, larger, followup).effect.kind == "证据不足"
    assert lookup.expand(gateway, gate.store, READER, larger, ((1, 3, 3),)) is None
    assert reviewer(gate, case).execute() == original


def test_case_N07_lookup_refusal_and_foreign_bases_do_not_expand(question, approved):
    lookup, gate, case = question
    gateway = gate.release.gateway
    args = gate.store, READER, case, SCOPE
    original = send(approved, gate, case, answer())
    with pytest.raises(ValueError):
        lookup.job(gateway, gate.store, READER, replace(case, quotes=()), SCOPE)
    with pytest.raises(ValueError):
        lookup.job(gateway, gate.store, READER, case, ((0, 1, 1),))
    job = lookup.job(gateway, *args)
    packet = gateway.prepare(job)
    request = dict(
        决定="退回", 受影响的事="身份", 依据=[dict(材料编号="M1", 段号=1, 引句="沈禾把原账册")]
    )
    replay, client = transport(approved[1], job.step, packet.frozen, request)
    assert lookup.expand(client, *args) is None
    replay.finish()
    assert lookup.expand(gateway, *args) is None and not lookup.job(gateway, *args)
    assert reviewer(gate, case).execute() == original
