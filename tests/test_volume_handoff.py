"""K01. The same locked volume is readable as a single scope and as joined batches."""

from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from tests.test_candidate_extract import statement
from tests.test_commission_verify import transport
from tests.test_transfer import action
from tests.test_volume_boundary import approved as approved
from tests.test_volume_boundary import assigned as assigned
from tests.test_volume_boundary import base as base
from tests.test_volume_boundary import comparison_for as comparison_for
from tests.test_volume_boundary import first_lock as first_lock
from tests.test_volume_boundary import fixture as fixture
from tests.test_volume_boundary import library as library
from tests.test_volume_boundary import opened as opened
from tests.test_volume_boundary import ordinary_first as ordinary_first
from tests.test_volume_boundary import planned as planned
from tests.test_volume_boundary import ready as ready
from tests.test_volume_boundary import released as released
from tests.test_volume_boundary import source as source
from tests.test_volume_boundary import story

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]
WHO = Receiver("F02", "deepseek", "cn", 0, False, False)
PROMISE = "沈禾对着原账册查清2号船，答应许川核完第四艘船就在末页画圈。"
CIRCLE = "沈禾从原账册末行查清4号船，依约在末页画了个圈。"


@pytest.fixture
def closed(opened, first_lock, library, monkeypatch, request):
    from tests import test_review_protocol

    default = test_review_protocol.comparison

    def confirm(packet):
        answer = default(packet)
        if getattr(request, "param", None) == "debut" and packet.aggregate.candidate.chapter == 3:
            # The witness reply supplies its own explicit result pointer.
            return answer
        for issue, row in zip(packet.issues, answer["逐项裁定"], strict=True):
            if issue.target == "行动1结果1":
                row["依据"].append(dict(类型="变化", 编号=1))
        return answer

    monkeypatch.setattr(test_review_protocol, "comparison", confirm)

    run, script = story(opened, first_lock, library)
    promised = dict(
        statement(line=PROMISE),
        后态="答应画圈",
        感知者=[],
        附项=dict(性质="承诺", 条件="核完第四艘船", 期限="当场", 进展="应允"),
    )
    done = action(CIRCLE, "沈禾", "原账册", "画圈", "已画圈", "完成画圈")
    for i, (key, text, required) in enumerate(script.queue):
        if key[0] != "W04":
            continue
        if getattr(request, "param", None) == "debut" and "查清3号船" in text:
            # A writer-only witness in volume one. Neither the mandate nor the
            # volume summary supplies an identity or a knowledge grant.
            seen = "杜棠看见了那枚红戳"
            line = f"沈禾循着原账册末行查清3号船，{seen}，末班船刚离岸。"
            script.queue[i] = key, line, required
            check, reply, _ = script.queue[i + 1]
            change = reply["变化"][0]
            change["引句"] = statement(line=line)["引句"]
            change["感知者"].append(dict(原称="杜棠", 所见所闻=seen))
            script.queue[i + 1] = check, reply, (line,)
            script.queue[i + 2] = script.queue[i + 2][0], "witness", (line,)
            continue
        new = promised if "查清2号船" in text else done if "查清4号船" in text else None
        if new:
            line = new["引句"][0]["引句"]
            script.queue[i] = (key, line, required)
            check, reply, _ = script.queue[i + 1]
            reply["变化"][0]["引句"] = new["引句"]
            reply["变化"].append(new)
            script.queue[i + 1] = check, reply, (line,)
    state = run.run(boundary=True)
    assert not script.queue and state.stage == "F02"
    return run, opened[1][1], state


def worker(closed, *, client=None, limit=None, **options):
    from novel.planning.handoff import Handoff

    run, _, state = closed
    return Handoff(client or run.gateway, run.store, WHO, state.snapshot, limit=limit, **options)


def reply(unit):
    first = unit.frames[0].chapter
    end = unit.frames[-1].chapter
    action_rows = [e for e in unit.events if e.row.item.种类 == "行动"]

    def cite(e):
        q = e.row.source
        return dict(章号=e.chapter, 段号=q.spans[0].paragraph, 事件号=e.event, 原句=q.quote)

    promised = [
        x for x in unit.events if x.row.item.种类 == "约定" and x.row.source.quote == PROMISE
    ]
    circles = [
        x for x in action_rows if x.row.item.附项.动作 == "画圈" and x.row.source.quote == CIRCLE
    ]
    return dict(
        覆盖卷章与版本=dict(
            卷号=1,
            记忆修订=unit.revision,
            章序=[
                dict(章号=f.chapter, 定稿号=f.version.text.source.revision, 收据=f.receipt)
                for f in unit.frames
            ],
        ),
        目标对照=[dict(目标号=1, 判断="尚未写明", 依据=[])],
        末场承接=dict(章号=end, 段号=1, 原句=unit.tail.quote),
        人物选择及后果=[
            dict(判断=f"已查清{first}至{end}号船", 依据=[cite(e) for e in action_rows])
        ],
        关系与物件=[],
        人物各自所知=[],
        读者已知=[],
        未完行动与期限=[],
        长线=[],
        四类交接=dict(
            用户待兑现项=[3],
            人物承诺=[dict(承诺=cite(p), 履行=[cite(x) for x in circles]) for p in promised],
            可暂搁支线=[],
            规划私有设想=[],
        ),
        先核条件=[],
        待核实=[],
    )


def send(closed, svc, step, answer):
    from novel.planning.handoff import protocol

    if step:
        protocol.validate(svc.unit(step), protocol.Answer.model_validate(answer))
    job = svc.job(step)
    packet = svc.gateway.prepare(job)
    replay, client = transport(closed[1], job.step, packet.frozen, answer)
    result = worker(closed, client=client).execute(step)
    replay.finish()
    return result


def test_case_K01_single_complete_edition_then_reopen(closed):
    from novel.planning.handoff import protocol

    run, _, state = closed
    svc = worker(closed)
    assert svc.schedule() == (1,)
    job = svc.job(1)
    assert job.schema.key.mode == "main" and job.external is None and not job.tools
    with pytest.raises(DispatchError):
        svc.gateway.prepare(replace(job, purpose="review"))
    with pytest.raises(DispatchError):
        svc.gateway.prepare(replace(job, tools=("查本书",)))
    unit = svc.unit(1)
    sample = reply(unit)
    for field in (
        "missing",
        "duplicate",
        "wrong_version",
        "wrong_tail",
        "wrong_requirement",
        "invented",
        "wrong_person",
        "promise_only",
        "assume_goal",
    ):
        bad = deepcopy(sample)
        rows = bad["覆盖卷章与版本"]["章序"]
        if field == "missing":
            rows.pop()
        elif field == "duplicate":
            rows[1] = rows[0]
        elif field == "wrong_version":
            rows[-1]["定稿号"] += 1
        elif field == "wrong_tail":
            bad["末场承接"]["原句"] = PROMISE
        elif field == "wrong_requirement":
            bad["四类交接"]["用户待兑现项"] = []
        elif field == "invented":
            bad["人物选择及后果"][0]["依据"][0]["原句"] = "沈禾已经交账。"
        elif field == "wrong_person":
            bad["人物各自所知"] = [dict(人物=999, 途径="亲历", **bad["人物选择及后果"][0])]
        elif field == "assume_goal":
            bad["目标对照"][0]["判断"] = "已达成"
        else:
            promise = bad["四类交接"]["人物承诺"][0]
            promise["履行"] = [promise["承诺"]]
        with pytest.raises(ValueError):
            protocol.validate(unit, protocol.Answer.model_validate(bad))
    send(closed, svc, 1, sample)
    final = svc.result()
    assert final.ready and not final.referrals and final.answer.四类交接.用户待兑现项 == [3]
    assert final.answer.四类交接.人物承诺[0].履行[0].原句 == CIRCLE
    receipt = svc.adopt()
    assert worker(closed).adopt() == receipt and receipt.actual == state.snapshot
    assert run.replay.resume().stage == "P03" and (run.replay.resume().task,) == receipt.successors
    assert (
        run.service.db.read(
            lambda c: graph.current(c, run.service.book, receipt.successors[0])["chapter"]
        )
        == 5
    )


def test_case_K01_returned_lookup_stays_pending_on_reopen(closed):
    from ops.story_chapter import _read

    run, _, state = closed
    svc = worker(closed, limit=2, look=("沈禾", "沈禾何时承诺画圈？"))
    for n in svc.schedule():
        send(closed, svc, n, reply(svc.unit(n)))
    assert svc.schedule() == (0,)
    case = svc.unit(0)
    send(
        closed,
        svc,
        0,
        dict(
            决定="退回",
            受影响的事=case.question,
            依据=[dict(材料编号="M1", 段号=1, 引句=case.initial[0].quote)],
        ),
    )
    assert worker(closed).result().决定 == "退回"
    with pytest.raises(ValueError, match="unresolved_handoff"):
        svc.adopt()
    _, info = run.service.db.read(lambda c: _read(c, run.store, state.snapshot))
    assert info["next_role"] == "F02" and info["blocked"] == "unresolved_handoff"
    assert run.replay.resume().stage == "F02"


def test_case_K01_group_gap_resume_join_and_recheck(closed):
    run, _, state = closed
    svc = worker(closed, limit=2, look=("沈禾", "沈禾何时承诺画圈？"))
    assert svc.schedule() == (1, 2)
    assert svc.job(1).schema.key.mode == "batch"
    send(closed, svc, 2, reply(svc.unit(2)))
    with pytest.raises(ValueError):
        svc.adopt()
    svc = worker(closed)
    assert svc.schedule() == (1,)
    send(closed, svc, 1, reply(svc.unit(1)))
    assert svc.schedule() == (0,)
    read = svc.job(0)
    assert read.schema.key.mode == "F02" and read.tools == ("查本书",)
    with pytest.raises(DispatchError):
        svc.gateway.prepare(replace(read, tools=("扩读原作",)))
    extra = send(
        closed,
        svc,
        0,
        dict(
            决定="查本书",
            对象="沈禾",
            具体问题="沈禾何时承诺画圈？",
            用途="核对承诺两端",
            已有线索="",
        ),
    )
    assert PROMISE in [q.quote for q in extra]
    assert svc.schedule() == (3,)
    job = svc.job(3)
    assert job.schema.key.mode == "merge"
    msg = svc.gateway.prepare(job).compiled.user
    assert PROMISE in msg and CIRCLE in msg
    send(closed, svc, 3, reply(svc.unit(3)))
    result = svc.result()
    assert result.ready and result.answer.末场承接.原句.endswith(CIRCLE)
    assert result.answer.四类交接.人物承诺[0].履行[0].原句 == CIRCLE
    db = run.service.db
    db.write(
        lambda c: (
            c.execute("DELETE FROM handoff_turns WHERE step=1 AND root=?", (state.task,)).rowcount
        )
    )
    with pytest.raises(ValueError):
        svc.adopt()
    assert run.replay.resume().stage == "F02"


def test_case_K01_revision_rereads_only_affected_group_and_join(closed):
    from novel.memory.correction import Correction, prepare
    from novel.workflow.continue_book import advance
    from tests.test_correction_flow import answer

    run, source, state = closed
    svc = worker(closed, limit=2)
    assert svc.schedule() == (1, 2)
    first = reply(svc.unit(1))
    promise = first["四类交接"]["人物承诺"][0]["承诺"]
    first["待核实"] = [dict(疑点="沈禾已经画圈还是答应画圈？", 原因="误认", 依据=promise)]
    send(closed, svc, 1, first)
    send(closed, svc, 2, reply(svc.unit(2)))
    assert not svc.schedule() and not svc.result().ready
    with pytest.raises(ValueError):
        svc.adopt()
    (doubt,) = svc.result().referrals
    case = run.service.db.read(lambda c: prepare(c, run.store, state.snapshot, doubt))
    q = dict(材料别号="M1", 段号=1, 引句=PROMISE)
    fixed = dict(
        statement(line=PROMISE),
        引句=[q],
        感知者=[],
        后态="仅应允画圈",
        附项=dict(性质="承诺", 条件="核完第四艘船", 期限="当场", 进展="等核完再画"),
    )
    update = answer()
    update.update(
        旧判断="已答应画圈",
        当时依据=[q],
        新依据=[q],
        解释="当时尚未兑现",
        结论=dict(
            判定="需要更正",
            替代解释="条件尚未成就",
            适用时段="第2章",
            可见者=[],
            修订=dict(操作="重提", 变化=fixed, 发生日=0, 处置=dict(类型="更正")),
        ),
    )
    who = replace(WHO, role="V03")
    op = Correction(run.gateway, run.store, who, case)
    assert op.schedule() == "V03"
    packet = run.gateway.prepare(op.job()).frozen
    tape, client = transport(source, op.job().step, packet, update)
    edit = Correction(client, run.store, who, case).execute()
    tape.finish()
    assert edit.actual.memory == state.snapshot.memory + 1
    with pytest.raises(ValueError):
        svc.adopt()
    assert advance(run.gateway, run.store, state.receipt.receipt_id, boundary=True).successors
    later = run, source, run.replay.resume()
    revised = worker(later, limit=2)
    assert revised.schedule() == (1,)
    send(later, revised, 1, reply(revised.unit(1)))
    assert revised.schedule() == (3,)
    send(later, revised, 3, reply(revised.unit(3)))
    assert revised.adopt().actual == edit.actual
