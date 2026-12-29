"""N03. A review request on a published episode is a V03 referral, never a new lock."""

import pytest

from novel.commit.publish import Publisher
from novel.core.rights import Receiver
from novel.memory.replay import frames
from novel.workflow import graph
from tests.test_commission_verify import transport
from tests.test_preflight_grouped import approved as approved
from tests.test_preflight_grouped import base as base
from tests.test_preflight_grouped import closing as closing
from tests.test_preflight_grouped import comparison_for as comparison_for
from tests.test_preflight_grouped import end as end
from tests.test_preflight_grouped import fixture as fixture
from tests.test_preflight_grouped import grouped_gate as grouped_gate
from tests.test_preflight_grouped import grouped_passed as grouped_passed
from tests.test_preflight_grouped import library as library
from tests.test_preflight_grouped import opened as opened
from tests.test_preflight_grouped import ready as ready
from tests.test_preflight_grouped import released as released
from tests.test_preflight_grouped import source as source
from tests.test_preflight_grouped import two as two
from tests.test_scene_evidence import FIRST
from tests.test_semantic_evidence import HEAR

pytestmark = pytest.mark.offline


def test_case_N03_locked_finding_queues_one_v03_and_never_rewrites(grouped_gate, approved):
    from novel.verify import semantic as s

    gate = grouped_gate
    snap = Publisher(gate).submit(gate.prepare("见证签收").request).actual
    read, store = gate.db.read, gate.store
    receiver = Receiver("V06", "deepseek", "cn", 0, False, False)
    boundary = (1, 1, len(FIRST.splitlines()[0]))

    def worker(gateway=None):
        case = read(lambda c: s.prepare(c, store, snap, HEAR, cutoff=boundary))
        assert not case.writer and not case.branch and not case.reserve
        return s.Investigation(gateway or gate.release.gateway, store, receiver, case)

    def counts(c):
        return (
            c.execute("SELECT count(*) FROM tasks").fetchone()[0],
            c.execute("SELECT count(*) FROM task_calls").fetchone()[0],
        )

    (original,) = read(lambda c: frames(c, store, snap))
    assert not read(lambda c: s.pending(c, store, snap))
    check = worker()
    assert check.schedule() == "V06"
    job = check.job()
    assert job.request.expected == snap and not job.request.branch
    packet = check.gateway.prepare(job)
    assert HEAR.question in packet.compiled.user and "今夜" not in packet.compiled.user
    assert not read(lambda c: s.pending(c, store, snap))
    before = "沈禾把原账册递给许川"
    after = "许川当场接过原账册"
    reply = dict(
        问题=HEAR.question,
        所查范围=["M1"],
        前引=[dict(材料编号="M1", 段号=1, 引句=before)],
        后引=[dict(材料编号="M1", 段号=1, 引句=after)],
        可证结论="沈禾目睹许川当面接收原账册。",
        仍未定=[],
        建议="补记",
        适用的人="沈禾",
        时点=1,
        层次="本人亲见",
    )
    replay, client = transport(approved[1], job.step, packet.frozen, reply)
    selected = worker(client).execute()
    replay.finish()
    assert check.schedule() == "V03"
    finding = check.result()
    assert selected == finding and finding.key == check.case.key
    assert finding.task == job.request.task_id and finding.destination == "V03"
    assert finding.answer.model_dump() == reply
    assert finding.quotes == tuple(original.version.locate(1, t).unique() for t in (before, after))
    issued = read(counts)
    resumed = worker()
    assert resumed.schedule() == "V03" and resumed.execute() == resumed.result() == finding
    assert read(lambda c: s.pending(c, store, snap)) == (finding,)
    assert read(counts) == issued
    assert read(lambda c: graph.head(c, gate.book)) == snap
    assert read(lambda c: frames(c, store, snap)) == (original,)
