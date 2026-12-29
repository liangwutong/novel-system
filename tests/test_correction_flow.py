"""N07. A selected V03 has one receipt. Historical prose, old facts and parties stay replayable."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.core.rights import Receiver
from novel.memory import continuity
from novel.memory.replay import frames
from novel.memory.replay.projection import project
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

pytestmark = pytest.mark.offline
LINE = FIRST.splitlines()[0]


@pytest.fixture
def locked(grouped_gate):
    gate = grouped_gate
    return gate, Publisher(gate).submit(gate.prepare("锁定旧稿").request).actual


def answer(kind="证据不足"):
    first = dict(材料别号="M1", 段号=1, 引句=LINE)
    row = dict(
        旧判断="沈禾同人",
        当时依据=[first],
        新依据=[],
        已查范围=["M1"],
        解释="还需核对同名者。",
        受影响项=[],
        结论=dict(判定=kind),
    )
    if kind == "证据不足":
        row["结论"]["待查范围"] = ["去向"]
    if kind == "拆分":
        row.update(
            已查范围=["M1", "M2"],
            新依据=[first, dict(材料别号="M2", 段号=2, 引句=FIRST.splitlines()[1])],
            结论=dict(
                判定="需要更正",
                替代解释="这一次提及不能等同于后文的沈禾",
                适用时段="第1日",
                可见者=[],
                修订=dict(操作="拆分", 原称="沈禾"),
            ),
        )
    return row


def reviewer(gate, case, gateway=None):
    from novel.memory.correction import Correction

    return Correction(
        gateway or gate.release.gateway,
        gate.store,
        Receiver("V03", "deepseek", "cn", 0, False, False),
        case,
    )


def send(approved, gate, case, reply):
    worker = reviewer(gate, case)
    assert worker.schedule() == worker.schedule() == "V03"
    job = worker.job()
    packet = worker.gateway.prepare(job)
    assert case.doubt.question in packet.compiled.user
    replay, client = transport(approved[1], job.step, packet.frozen, reply)
    result = reviewer(gate, case, client).execute()
    replay.finish()
    return result


def test_case_N07_selected_split_replays_old_and_current_without_editing_chapter(locked, approved):
    from novel.memory.correction import Doubt, prepare

    gate, s = locked
    read = gate.db.read

    def view(snapshot):
        return read(lambda c: continuity.read(c, gate.store, snapshot))

    old = view(s)
    event = old.projection.events[0]
    doubt = Doubt("误认", "递账册的沈禾和后文同名者是同一人吗？", (event.event,), ((1, 1, 2),))
    case = read(lambda c: prepare(c, gate.store, s, doubt))
    assert any(p.entity and p.name == "沈禾" for p in event.parties)
    result = send(approved, gate, case, answer("拆分"))
    assert result.effect.kind == "拆分"
    after = read(lambda c: graph.head(c, gate.book))
    assert (
        replace(after, snapshot_id=s.snapshot_id, memory=s.memory) == s
        and after.memory == s.memory + 1
    )
    now = view(after)
    replayed = view(s)
    assert replayed.projection.events == old.projection.events
    assert replayed.projection.observations == old.projection.observations
    assert replayed.projection.view.periods == old.projection.view.periods
    assert replayed.duties == old.duties and replayed.tail == old.tail
    assert now.frames == old.frames
    assert not any(p.entity and p.name == "沈禾" for p in now.projection.events[0].parties)
    assert reviewer(gate, case).execute() == result
    assert read(lambda c: c.execute("SELECT count(*) FROM memory_reviews").fetchone()[0]) == 1
    with pytest.raises(ValueError):
        read(lambda c: prepare(c, gate.store, s, doubt))
    with pytest.raises(ValueError):
        read(lambda c: prepare(c, gate.store, after, replace(doubt, ranges=((1, 9, 9),))))
    with pytest.raises(ValueError):
        read(lambda c: prepare(c, gate.store, after, replace(doubt, events=(999999,))))


def test_case_N07_no_evidence_no_revision_or_automatic_resend(locked, approved):
    from novel.memory.correction import Doubt, prepare

    gate, s = locked
    read = gate.db.read
    pages = read(lambda c: frames(c, gate.store, s))
    event = read(lambda c: project(c, s, pages)).events[0]
    d = Doubt("误认", "沈禾当时认得来人吗？", (event.event,), ((1, 1, 1),))
    case = read(lambda c: prepare(c, gate.store, s, d))
    with pytest.raises(ValueError):
        reviewer(gate, replace(case, quotes=())).schedule()
    out = send(approved, gate, case, answer())
    assert out.effect.kind == "证据不足" and out.actual == s
    assert reviewer(gate, case).execute() == out
    assert read(lambda c: graph.head(c, gate.book)) == s
    with pytest.raises(ValueError):
        read(lambda c: prepare(c, gate.store, s, replace(d, source="不存在的委派")))


def test_case_N07_v06_referral_has_exactly_one_original_and_decision(locked, approved):
    from novel.memory.correction import prepare, referrals
    from novel.verify import semantic
    from tests.test_semantic_evidence import HEAR

    gate, s = locked
    db = gate.db
    claim = db.read(lambda c: semantic.prepare(c, gate.store, s, HEAR, cutoff=(1, 1, len(LINE))))
    reader = Receiver("V06", "deepseek", "cn", 0, False, False)

    def worker(gw):
        return semantic.Investigation(gw, gate.store, reader, claim)

    run = worker(gate.release.gateway)
    assert run.schedule() == "V06"
    job = run.job()
    answer06 = dict(
        问题=HEAR.question,
        所查范围=["M1"],
        前引=[dict(材料编号="M1", 段号=1, 引句="沈禾把原账册递给许川")],
        后引=[dict(材料编号="M1", 段号=1, 引句="许川当场接过原账册")],
        可证结论="沈禾目睹许川当面接收原账册。",
        仍未定=[],
        建议="沿用",
        适用的人="沈禾",
        时点=1,
        层次="本人亲见",
    )
    replay, gw = transport(approved[1], job.step, run.gateway.prepare(job).frozen, answer06)
    worker(gw).execute()
    replay.finish()

    def pending(c):
        return referrals(c, gate.store, s)

    (d,) = db.read(pending)
    assert d.question == HEAR.question and d.source == claim.key and d.events == (HEAR.index,)
    case = db.read(lambda c: prepare(c, gate.store, s, d))
    assert case.quotes[0].quote == LINE
    with pytest.raises(ValueError):
        db.read(lambda c: prepare(c, gate.store, s, replace(d, question="另有其人吗？")))
    response = answer("原判断有据")
    response.update(旧判断="沈禾目睹接收。", 解释="交接原句有据。")
    selected = send(approved, gate, case, response)
    assert not db.read(pending)
    assert selected.actual == s and selected == reviewer(gate, case).execute()
