"""P07.compare and A01 share a problem but never share generated text."""

import json
from dataclasses import replace
from threading import Barrier

import pytest

from novel.core.rights import Receiver
from novel.planning import chapter
from tests import test_planning_chapter as p
from tests import test_planning_volume as v
from tests.integration.learning.replay import Script
from tests.test_commission_verify import transport
from tests.test_planning_chapter import comparison_for as comparison_for
from tests.test_planning_chapter import fixture as fixture
from tests.test_planning_chapter import opened as opened
from tests.test_planning_chapter import ready as ready
from tests.test_planning_chapter import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]
ROLES = p.ROLES | {"A01": Receiver("A01", "deepseek", "cn", 0, False, False)}


class Parallel(Script):
    barrier = None
    delay = False

    def gateway(self):
        client = super().gateway()
        inspect = client.prepare

        def capture(job):
            packet = inspect(job)
            self.registered[packet.frozen.fingerprint] = packet.frozen
            return packet

        client.prepare = capture
        return client

    def __call__(self, raw, *, fingerprint, verified):
        packet = self.registered[fingerprint]
        assert packet.data == raw and verified
        data = json.loads(raw)
        key = data["locator"]["card"]
        msg = json.loads(data["body"])["messages"][-1]["content"]
        assert key not in [c[0] for c in self.calls]
        self.calls.append((key, msg))
        if self.barrier:
            self.barrier.wait(timeout=10)
        if self.delay and key == "A01":
            self.runtime.clock.seconds += 601
        replay, _ = transport((self.cfg, self.service, None, None), key, packet, self.answers[key])
        response = replay(raw, fingerprint=fingerprint, verified=True)
        replay.finish()
        return response


def build(opened, *, kind="关系"):
    from novel.planning.proposals.run import Boundary, Fork

    _, (_, case, _, _), port, _ = opened
    data = v.draft(opened, 3, prep=True)
    data["近期行动"][0]["有序行动"][0]["可改范围"]["类别"] = kind
    v.send(opened, "P03", data)
    v.send(opened, "P02", v.review(data)).adopt()
    cfg, svc, store, _ = case
    script = Parallel(cfg, svc)
    one = p.proposal((data,))
    one.update(
        可选行动=[],
        当章作用="私有初拟，沿河核账",
        比较项=dict(
            场序=1, 行动序列=[dict(来源="必要结果及依据", 序号=1)], 后续影响=[], 不确定事项=[]
        ),
    )
    script.answers = {"P07": one, "A01": dict(决定="按原意写")}
    plan = chapter.ChapterPlan(script.gateway(), store, ROLES, comparison=port)
    limits = Boundary(("实体1",), ("目送渡船", "数完最后一船"))
    return Fork(plan, limits), script


def alternate(script):
    a = script.answers["P07"]["必要结果及依据"][0]
    return dict(
        决定="另提一案",
        比较项=dict(
            视角="实体1",
            停点="数完最后一船",
            行动序列=[
                dict(
                    行动="用缆绳上的结数船，逐一问艄公",
                    执行者=a["执行者"],
                    对象=a["对象"],
                    成立条件=[],
                    直接结果=a["预期结果"],
                    本书依据=["A1", "M1"],
                )
            ],
            后续影响=[dict(行动序号=1, 影响="艄公可能听出弦外之音", 条件=[], 依据=["M1"])],
            不确定事项=[],
        ),
    )


def test_case_H07_pair_is_parallel_private_and_replayable(opened):
    from novel.planning.proposals.run import Fork

    fork, script = build(opened)
    script.barrier = Barrier(2)
    script.answers["A01"] = alternate(script)
    assert fork.schedule() == fork.schedule() == ("P07", "A01")
    with pytest.raises(ValueError, match="proposal_pending"):
        fork.plan.schedule()
    result = fork.run()
    msgs = dict(script.calls)
    assert result.status == "compare" and result.original.停点 != result.alternative.停点
    assert "船主等着结账" in msgs["P07"] and "船主等着结账" not in msgs["A01"]
    assert "私有初拟" not in msgs["A01"] and "船行复航" not in msgs["A01"]
    assert all("查清1号船" in m and "沈禾持有原账册" in m for m in msgs.values())
    assert len(script.calls) == 2 and fork.run() == result
    with pytest.raises(ValueError, match="changed_common"):
        Fork(fork.plan, replace(fork.boundary, stops=("目送渡船",))).run()
    with pytest.raises(ValueError, match="comparison_pending"):
        fork.release()
    assert len(script.calls) == 2


@pytest.mark.parametrize("late", [True, False])
def test_case_H07_decline_and_timeout_only_review_original(opened, late):
    fork, script = build(opened)
    assert fork.schedule() == ("P07", "A01")
    fork.execute("P07")
    script.delay = late
    if late:
        script.answers["A01"] = alternate(script)
    fork.execute("A01")
    result = fork.run()
    assert result.status == "review" and result.alternative is None
    if late:
        row = fork.plan.db.read(
            lambda c: c.execute(
                """SELECT status,content,json_extract(metadata,'$.usage.prompt_tokens') FROM dispatch_replies WHERE json_extract(metadata,'$.key.card')='A01'"""
            ).fetchone()
        )
        assert tuple(row) == ("expired", None, 66)
    assert fork.release() == fork.release()
    assert fork.plan.status() == "review"
    script.answers["P02"] = p.report(script.answers["P07"])
    (n,) = fork.plan.schedule()
    fork.plan.execute(n)
    assert "比较项" not in fork.plan.candidate().proposal.model_dump()
    assert fork.plan.adopt().successors
    assert [k for k, _ in script.calls] == ["P07", "A01", "P02"]


def test_case_H07_no_choice_does_not_spawn_jobs(opened):
    fork, script = build(opened, kind="普通")
    assert not fork.schedule() and not script.calls
    assert fork.plan.schedule() == (1,)
    assert fork.plan.job(1).schema.key.mode == "main"
    assert not fork.schedule()


def test_case_H07_accepted_before_deadline_recovers_without_second_request(opened):
    from novel.core.runtime import Phase

    fork, script = build(opened)
    script.answers["A01"] = alternate(script)
    fork.schedule()
    fork.execute("P07")
    clock = script.runtime.clock

    def halt(event):
        if event.phase == Phase.AFTER_RECEIVE:
            raise InterruptedError("after accept")

    clock.pause = halt
    with pytest.raises(InterruptedError, match="after accept"):
        fork.execute("A01")
    clock.pause = lambda _: None
    clock.seconds += 601
    assert fork.run().status == "compare"
    assert [k for k, _ in script.calls] == ["P07", "A01"]


def test_case_H07_expiry_before_work_does_not_start_another_provider(opened):
    fork, script = build(opened)
    fork.schedule()
    script.runtime.clock.seconds += 601
    assert fork.run().status == "review"
    assert [k for k, _ in script.calls] == ["P07"]


def test_case_H07_group_repeated_proof_excludes_unrelated_private_facts(opened):
    from novel.planning.proposals.material import share

    fork, script = build(opened)
    data = fork.plan._inputs()
    old = data.archive.records[data.records["M1"]]
    private = replace(old, id=900, subject=901, target=902)
    archive = replace(data.archive, records=data.archive.records | {900: private})
    copy = replace(
        data,
        archive=archive,
        records=data.records | {"M21": old.id, "M20": 900},
        valid_facts=data.valid_facts | {900},
        aliases=data.aliases | {"M21": data.aliases["M1"]},
    )
    common = share(fork.plan, copy, copy.upstream["A1"], fork.boundary)
    assert "M20" not in common.aliases and "M21" in common.aliases
    for card in ("A01", "P07"):
        blocks = list(common.material(copy, card))
        emitted = [i for i, b in enumerate(blocks) if b.source == data.aliases["M1"]]
        assert len(emitted) == 1
        assert {"M1", "M21"} <= set(json.loads(blocks[emitted[0] - 1].text)["别号"])
    assert not script.calls
