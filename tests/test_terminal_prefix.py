"""K06. A locked result is not another change in the current terminal draft."""

from copy import deepcopy

import pytest

from novel.core.runtime import Phase
from novel.memory import transfer
from tests import test_last_volume as last
from tests import test_terminal_flow as flow
from tests import test_terminal_protocol as sample
from tests import test_transfer as data
from tests.test_closing_evidence import close
from tests.test_last_volume import approved as approved
from tests.test_last_volume import assigned as assigned
from tests.test_last_volume import base as base
from tests.test_last_volume import comparison_for as comparison_for
from tests.test_last_volume import fixture as fixture
from tests.test_last_volume import last_root as last_root
from tests.test_last_volume import library as library
from tests.test_last_volume import opened as opened
from tests.test_last_volume import planned as planned
from tests.test_last_volume import ready as ready
from tests.test_last_volume import released as released
from tests.test_last_volume import source as source

pytestmark = pytest.mark.offline


def test_case_K06_completed_delivery_stays_in_its_own_chapter(tmp_path):
    from novel.verify.ending.materials import Prior

    packet = sample._packet(tmp_path)
    page = data.page(tmp_path, transfer, [data.item(sample.DONE)], branch=None)
    row = page.changes[0]
    req = packet.requirements[3]
    req.keys = ("前章要求3结果1",)
    req.prior = Prior(1, "17", ("已锁1",), (row,), (1,), packet.basis.aliases)
    packet.origins["已锁1"] = row.source
    packet.permit.chapter = packet.aggregate.candidate.chapter = 2
    packet.permit.requirements = ()
    packet.changes = {}
    packet.credits = ()
    packet.obligations = {}
    raw = sample.answer(packet)
    finding = raw["逐项"][0]
    finding["支撑章段与引句"] = [dict(章号=1, 材料别号="已锁1", 段号=1, 引句=sample.DONE)]
    finding["谁做了什么"][0].update(变化序号=[], 证句号=[1])
    assert sample._assess(packet, raw) == "passed"
    for field, edit in (
        ("支撑章段与引句", dict(章号=2)),
        ("支撑章段与引句", dict(材料别号="本稿")),
        ("支撑章段与引句", dict(引句="接过原账册")),
        ("谁做了什么", dict(变化序号=[1])),
        ("谁做了什么", dict(时点="第二日")),
        ("谁做了什么", dict(执行者=["船夫"])),
        ("谁做了什么", dict(成立方式="他人代办")),
    ):
        bad = deepcopy(raw)
        bad["逐项"][0][field][0].update(edit)
        with pytest.raises(ValueError):
            sample._assess(packet, bad)
    revision = deepcopy(raw)
    revision.update(决定="定点修订", 处置="补交账", 通过条件="见到账册", 最小范围=[1])
    revision["逐项"][0]["仍缺哪一步"] = "第一章未交"
    with pytest.raises(ValueError):
        sample._assess(packet, revision)


def test_case_K06_two_objects_need_their_own_receipts(tmp_path):
    packet = sample._packet(tmp_path)
    a, r = packet.requirements.pop(3).actions[0]
    packet.permit.requirements = ()
    packet.own = {"行动1结果1": (a, r.model_copy(update={"对象": [*r.对象, "另物"]}))}
    packet.obligations = {}
    packet.credits = ()
    packet.balances = {}
    for after in ("准备", "已接收"):
        line = (
            "许川说准备接过沈禾的账册副本。"
            if after == "准备"
            else "许川又从沈禾手里接过了账册副本。"
        )
        event = (
            data.item(line, name="账册副本")
            if after == "已接收"
            else dict(data.pickup.statement(line=line), 对象="账册副本")
        )
        page = data.page(tmp_path, transfer, [data.item(sample.DONE), event], branch=after)
        doc = packet.aggregate.candidate
        doc.version, doc.text = page.version, sample.DONE + "\n" + line
        packet.coverage[2] = page.changes[1].source.spans[0]
        packet.sources["本稿"][2] = line
        packet.changes = dict(enumerate(page.changes, 1))
        raw = sample.answer(packet)
        acts = raw["自拟结果"][0]["谁做了什么"]
        acts[0].update(变化序号=[1], 证句号=[1])
        acts[1].update(变化序号=[2], 证句号=[2])
        if after == "准备":
            with pytest.raises(ValueError):
                sample._assess(packet, raw)
            continue
        assert sample._assess(packet, raw) == "passed"
        acts[1].update(变化序号=[1], 证句号=[1])
        with pytest.raises(ValueError):
            sample._assess(packet, raw)


def test_case_K06_handoff_seam_keeps_the_receipt_separate_from_the_observation(last_root):
    from dataclasses import replace

    from novel.memory import continuity
    from novel.planning.chapter.continuation import read

    _, (_, service, store, _), _, snapshot, position = last_root
    chain = service.db.read(lambda c: continuity.read(c, store, snapshot))
    receipt, action = chain.projection.events

    def cue(*events):
        projection = replace(chain.projection, events=list(events))
        return service.db.read(
            lambda c: read(
                c,
                store,
                snapshot,
                position.start_receipt,
                chain=replace(chain, projection=projection),
            )
        )

    seen = cue(receipt, action)
    assert seen.direct and seen.pin.quote == "许川收到原账册"
    assert seen.event_id == receipt.event and not seen.proved and not seen.users

    def wrong(event, role):
        return replace(
            event,
            parties=tuple(replace(p, entity=999) if p.role == role else p for p in event.parties),
        )

    for events in (
        (receipt,),
        (receipt, wrong(action, "主体")),
        (receipt, wrong(action, "感知者")),
        (receipt, wrong(action, "对象")),
        (wrong(receipt, "接收方"), action),
        (receipt, action, replace(action, event=999)),
        (receipt, action, replace(receipt, event=999)),
    ):
        hidden = cue(*events)
        assert not hidden.direct and hidden.event_id is None and not hidden.proved


def _interrupt(clock, operation, phase, invoke):
    def halt(event):
        if event.key.operation == operation and event.phase is phase:
            raise RuntimeError("interrupted_write")

    previous, clock.pause = clock.pause, halt
    try:
        with pytest.raises(RuntimeError, match="interrupted_write"):
            invoke()
    finally:
        clock.pause = previous


@pytest.fixture
def ending_plan(last_root, opened, request):
    from novel.planning import chapter
    from novel.writing.release import Release
    from tests import test_release as public
    from tests.integration.learning.replay import Script

    close(last_root)
    _, case, _, s, pos = last_root
    cfg, service, store, _ = case
    script = Script(cfg, service)
    gw = script.gateway()
    worker = chapter.ChapterPlan(gw, store, last.planning.ROLES, comparison=opened[2])
    inputs = worker._inputs()
    assert inputs.start == (("Z1", "许川收到原账册"),)
    data = last.planning.proposal((last.vol.draft(opened, 2, prep=True),))
    data.update(
        起点原句=[dict(材料号="Z1", 原句=inputs.start[0][1])],
        当章作用="写出交账后码头复航的结果。",
        必要结果及依据=[dict(pos.actions[0].model_dump(), 依据=["A1", "M1"])],
    )
    data["场次与候选材料编号"][0]["候选材料号"].append("Z1")
    reply = last.planning.report(data)
    reply["处理范围"]["适用范围"] = "第2章"
    script.expect("P07", "main", data, "Z1")
    script.expect("P02", "chapter", reply, "Z1")
    for _ in range(2):
        (step,) = worker.schedule()
        worker.execute(step)
    if getattr(request, "param", False):
        clock = case[3]
        _interrupt(clock, "adopt_chapter", Phase.BEFORE_COMMIT, worker.adopt)
        assert not service.db.read(lambda c: c.execute("SELECT 1 FROM terminal_permits").fetchone())
        clock.seconds += 91
        _interrupt(clock, "adopt_chapter", Phase.AFTER_COMMIT, worker.adopt)
        worker = chapter.ChapterPlan(gw, store, last.planning.ROLES, comparison=opened[2])
    snap = worker.adopt().actual
    p = service.db.read(lambda c: chapter.results(c, snap))
    assert (
        p.permit
        and p.start_receipt == pos.start_receipt
        and snap.last_chapter == s.last_chapter == 1
    )
    run = Release(gw, store, public.ROLES, snap)
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="接在许川收到原账册之后，让沈禾在渡口查验原账册，查清2号船，写到目送渡船。"
        ),
        "许川收到原账册",
    )
    script.expect("W01", "main", public.PASS)
    run.execute()
    run.execute()
    assert not script.queue
    return Release, case, snap, p


def _ordinary(assignment, library):
    from novel.verify import overlap, review

    _, case, s, _ = assignment
    line = "许川翻开原账册，沈禾循着他指的泊位查清2号船，渡船上的灯一盏盏亮起来。"
    event = data.action(line, "沈禾", "原账册", "查验", "核实到港", "查清2号船")
    draft = flow.flow.setup_review(assignment, line, [event]).candidate
    for step, read in enumerate((flow.flow.samples.reading, flow.flow.samples.comparison), 1):
        current = flow.flow.audit(assignment)
        assert current.schedule() == (step,)
        content = read(current.packet(step))
        job = current.job(step)
        replay, gw = flow.flow.pickup.transport(
            case, step, current.gateway.prepare(job).frozen, content
        )
        flow.flow.audit(assignment, gw).execute(step)
        replay.finish()
    verified = flow.flow.audit(assignment).result()
    assert verified.passed
    check = flow.compare.run(overlap, assignment, library, effective=review.assessed)
    title = flow.named(case, s, draft.version.text.sha256)
    return verified, check, check.run(), title


@pytest.fixture
def ending_gate(ending_plan, library):
    from tests.test_preflight import gate

    checks = _ordinary(ending_plan, library)
    run = flow.worker(ending_plan, checks)
    assert run.schedule() == "F04"
    packet = run.packet()
    prior = packet.requirements[3].prior
    assert prior.receipt == ending_plan[3].start_receipt
    assert prior.chapter == 1 and packet.permit.chapter == 2
    assert packet.permit.requirements == () and tuple(packet.own) == ("行动1结果1",)
    raw = sample.answer(packet)
    old = raw["逐项"][0]
    quote = packet.origins[prior.labels[0]]
    old["支撑章段与引句"] = [dict(章号=1, 材料别号=prior.labels[0], 段号=1, 引句=quote.quote)]
    old["谁做了什么"][0].update(动作="收到", 变化序号=[])
    new = raw["自拟结果"][0]
    new["谁做了什么"][0].update(动作="查清")
    new.update(产生什么后果="查清2号船，渡船恢复通行。")
    assert sample._assess(packet, raw) == "passed"
    job = run.job()
    frozen = run.gateway.prepare(job)
    assert quote.quote in frozen.compiled.user and checks[2].candidate.text in frozen.compiled.user
    replay, client = flow.flow.pickup.transport(ending_plan[1], job.step, frozen.frozen, raw)
    verdict = flow.worker(ending_plan, checks, client).execute()
    replay.finish()
    assert verdict.passed and run.result() == verdict
    return gate(ending_plan, checks)


@pytest.mark.parametrize("ending_plan", [True], indirect=True)
def test_case_K06_prefix_to_atomic_close(ending_plan, ending_gate):
    from novel.commit.publish import Publisher
    from novel.core.material import MaterialError
    from novel.planning import ending
    from novel.workflow import graph

    gate = ending_gate
    req = gate.prepare("锁终章").request
    assert req.payload["proof"]["actual"] == ((1, 1),)
    late = gate.prepare("迟到申请").request
    clock = ending_plan[1][3]

    def inspect(c):
        return (
            [r[0] for r in c.execute("SELECT state FROM terminal_permits")],
            c.execute("SELECT count(*) FROM chapter_locks WHERE permit IS NOT NULL").fetchone()[0],
            c.execute("SELECT count(*) FROM tasks WHERE acceptance='F05'").fetchone()[0],
        )

    assert gate.db.read(inspect) == (["active"], 0, 0)
    _interrupt(clock, "lock", Phase.BEFORE_COMMIT, lambda: Publisher(gate).submit(req))
    assert gate.db.read(inspect) == (["active"], 0, 0)
    clock.seconds += 91
    _interrupt(clock, "lock", Phase.AFTER_COMMIT, lambda: Publisher(gate).submit(req))
    assert gate.db.read(inspect) == (["consumed"], 1, 1)
    runner = Publisher(gate)
    lock = runner.submit(req)
    with pytest.raises(MaterialError, match="inactive_permit"):
        gate.db.read(lambda c: ending.active(c, gate.snapshot, req.payload["terminal"]["permit"]))
    with pytest.raises(MaterialError, match="stale_comparison"):
        runner.submit(late)
    assert gate.db.read(inspect) == (["consumed"], 1, 1)
    assert lock.actual.last_chapter == 2 and runner.submit(req) == lock
    assert len(lock.successors) == 1
    nxt = gate.db.read(lambda c: graph.current(c, gate.snapshot.book_id, lock.successors[0]))
    assert nxt["acceptance"] == "F05"
