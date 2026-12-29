"""Real D12 root, registered P07 trial packet and offline T09 responses."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef, Request
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.workflow import graph
from tests import test_planning_chapter as chapter
from tests.test_commission_verify import transport
from tests.test_expand import same
from tests.test_expand import sample as sample
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_chapter import prepared as prepared
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


def registered(prepared):
    from novel.planning import expand as x

    api, case, gw, *_ = prepared
    svc = case[1]
    b = svc.book
    data = chapter.proposal(prepared)
    chapter.send(prepared, "P07", data)
    current = chapter.send(prepared, "P02", chapter.report(data)).adopt().actual
    done = svc.db.read(lambda c: api.results(c, current))
    parent = done.task
    svc.claim(parent, "trial", LogicalKey(f"{b}.task", "planning", "root", "P08", "main", parent))

    def enroll(c):
        run = graph.current(c, b, parent)["run_id"]
        task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        graph.add(
            c,
            b,
            run,
            (
                graph.Task(
                    task,
                    "plan",
                    current.snapshot_id,
                    "试写展开",
                    "P07.trial",
                    parent=parent,
                    chapter=1,
                ),
            ),
        )
        return Request(b, run, task, "trial_one", current, {}, parent=parent)

    req = svc.db.write(enroll)
    start = (("M1", "沈禾持有原账册。"),)
    common = x.Common(
        req,
        1,
        1,
        ("甲", "乙"),
        start,
        "目送渡船",
        "实体1",
        start,
        ("实体1", "实体2"),
        (),
        base=done.proposal,
    )
    slots = load_registry().rounds[RoundKey("P07")].required
    materials = (
        "第一章",
        start[0][1],
        "沈禾持有原账册。",
        "交账前须走到渡口。",
        "尚无",
        "沈禾为实体1",
        "第一章",
        "不可改硬结果",
        "下一章交账",
    )
    blocks = tuple(
        Block(k, v, RecordRef(b, "章计划", 1, done.version), scope="private")
        for k, v in zip(slots, materials, strict=True)
    )
    return x, gw, common, blocks


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.parametrize("answer", ["pair", "blocked", "bad", "new"])
def test_case_J05_replay_accepts_only_a_whole_pair_or_grounded_block(prepared, answer, sample):
    x, gw, c, blocks = registered(prepared)
    if answer == "new":
        _, synthetic, trial = sample
        c = replace(synthetic, request=c.request)
        blocks = tuple(
            replace(block, text="两人在渡口。") if block.slot in {"起点", "委托"} else block
            for block in blocks
        )

    def agent(gateway, scope=c):
        return x.TrialRun(gateway, scope, chapter.ROLES["P07"], blocks)

    job = agent(gw).job()
    key = RoundKey("P07", "trial", 2)
    assert (
        job.schema.key == key
        and load_registry().rounds[key].kind == "reserved"
        and load_registry(key).rounds[key].kind == "work"
    )
    packet = gw.prepare(job)
    assert (
        "同位替换" in packet.compiled.system + packet.compiled.user
        and "来源映射" in packet.compiled.user
    )
    raw = dict(基案指纹=c.base_digest, 共同停点=c.stop, 两案可变处=[same("乙"), same("甲")])
    if answer == "new":
        raw = trial
    elif answer == "blocked":
        raw = dict(试写受阻=True, 依据=[dict(材料别号="M1", 段号=1, 引句="沈禾持有原账册。")])
    elif answer == "bad":
        raw["两案可变处"][1]["分支标记"] = "乙"
    case = prepared[1]
    replay, client = transport(case, 1, packet.frozen, raw)
    db = case[1].db
    if answer == "bad":
        with pytest.raises(DispatchError):
            agent(client).execute()
        assert not db.read(lambda conn: conn.execute("SELECT 1 FROM trial_expansions").fetchone())
    else:
        out = agent(client).execute()
        assert out == x.expand(c, raw)
        assert agent(gw).execute() == out
        assert db.read(lambda conn: x.results(conn, c.request.expected, c.request.task_id)) == out
        with pytest.raises(ValueError):
            agent(gw, replace(c, stop="另一个停点")).execute()
    assert db.read(lambda conn: graph.head(conn, c.request.book_id)) == c.request.expected
    replay.finish()
