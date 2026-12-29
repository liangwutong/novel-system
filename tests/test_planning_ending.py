"""D11. A terminal chapter needs two independently selected plans at the same head."""

from dataclasses import astuple, replace

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from tests import test_planning_volume as volume
from tests.test_commission_verify import transport
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline
ROLES = {"F03": Receiver("F03", "deepseek", "cn", 0, False, False), "P02": volume.ROLES["P02"]}
DUTIES = ("交账｜许川收到原账册",)


@pytest.fixture
def end(opened):
    from novel.planning import ending

    v, (_, case, gateway, _), _, _ = opened

    from novel.planning import book

    total = case[1].db.read(lambda c: book.results(c, opened[3]).layout.ends[-1])
    data = volume.draft(opened, min(3, total))
    volume.send(opened, "P03", data)
    head = volume.send(opened, "P02", volume.review(data)).adopt().actual
    p = case[1].db.read(lambda c: v.next_chapter(c, head, 1))
    return ending, case, gateway, head, p


def propose(decision="准备终章"):
    return dict(
        决定=decision,
        必要结果=[
            dict(
                要求号=3,
                原句=volume.parent.QUOTE,
                行动="交账",
                结果项=1,
                最早章=1,
                最晚章=1,
                已有位置="无",
                已有原句="无",
            )
        ],
        依据="原件仍由沈禾拿着",
        终章责任=list(DUTIES),
        必要前提=[
            dict(行动="交账", 前置行动="无", 依据记录=1, 原句="沈禾持有原账册。", 能同章=False)
        ],
        可留白处=["船行明年的去向"],
    )


def review():
    data = volume.parent.review()
    data["处理范围"]["适用范围"] = "收束"
    return data


def send(end, data):
    m, case, gw, _, p = end

    def worker(client):
        return m.Closing(client, case[2], ROLES)

    run = worker(gw)
    (n,) = run.schedule()
    assert run.schedule() == (n,)
    job = run.job(n)
    assert job.schema.key.card == ("F03" if n == 1 else "P02")
    assert not job.tools and not job.external
    replay, client = transport(case, n, gw.prepare(job).frozen, data)
    agent = worker(client)
    ref = agent.execute(n)
    assert agent.execute(n) == ref
    replay.finish()
    return agent


def certificate(end):
    m, _, _, s, p = end
    return replace(s, snapshot_id="chapter3", plan=s.plan + 1), m.Chapter(
        "a" * 64, "b" * 64, "c" * 64, (3,), DUTIES, p.length
    )


def test_case_D11_request_without_either_approval_does_not_issue(end):
    m, (_, svc, _, _), _, s, p = end
    after, chosen = certificate(end)
    for before in (True, False):
        if not before:
            assert send(end, propose()).status() == "review"
        with pytest.raises(ValueError):
            svc.db.write(lambda c: m.issue(c, s, after, p, 3, lambda *_: chosen))
    assert send(end, review()).status() == "P07"
    with pytest.raises(ValueError):
        svc.db.write(lambda c: m.issue(c, s, after, p, 3, lambda *_: None))
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM terminal_permits").fetchone()[0]) == 0
    )


def test_case_D11_permit_idempotent_bound_and_revocable(end):
    m, (_, svc, _, _), _, s, p = end
    send(end, propose())
    agent = send(end, review())
    assert not agent.schedule()
    check = svc.db.read(lambda c: m.approval(c, s, p))
    assert check.requirements == (3,) and check.duties == DUTIES and check.chapter == 1
    after, chosen = certificate(end)

    def adopt(c):
        def issue(now=s, proposed=after, target=chosen):
            return m.issue(c, now, proposed, p, 3, lambda *_: target)

        for wrong in (replace(chosen, requirements=()), replace(chosen, duties=())):
            with pytest.raises(ValueError):
                issue(target=wrong)
        permit = issue()
        assert issue() == permit
        with pytest.raises(ValueError):
            issue(target=replace(chosen, digest="f" * 64))
        with pytest.raises(ValueError):
            issue(now=replace(s, commission=s.commission + 1))
        with pytest.raises(ValueError):
            issue(proposed=replace(after, memory=s.memory + 1))
        assert c.execute("SELECT count(*) FROM terminal_permits").fetchone()[0] == 1
        c.execute("INSERT INTO book_snapshots VALUES(?,?,?,?,?,?,?,?,?)", astuple(after))
        c.execute(
            "UPDATE book_head SET snapshot_id=? WHERE book_id=?", (after.snapshot_id, s.book_id)
        )
        return permit

    permit = svc.db.write(adopt)
    assert svc.db.read(lambda c: m.active(c, after, permit.digest)) == permit
    for change in (dict(commission=2), dict(snapshot_id="old"), dict(plan=99)):
        with pytest.raises(ValueError):
            svc.db.read(
                lambda c, change=change: m.active(c, replace(after, **change), permit.digest)
            )
    svc.db.write(lambda c: m.revoke(c, after, permit.digest))
    with pytest.raises(ValueError):
        svc.db.read(lambda c: m.active(c, after, permit.digest))


@pytest.mark.parametrize(
    "fault", ["缺要求", "只靠预言", "漏责任", "缺前提", "自己先于自己", "谎报超期"]
)
def test_case_D11_no_invented_evidence_or_skipped_steps(end, fault):
    data = propose()
    if fault == "缺要求":
        data["必要结果"] = []
    if fault == "只靠预言":
        data["必要结果"][0].update(已有位置="卷末预期", 已有原句="许川收到原账册")
    if fault == "漏责任":
        data["终章责任"] = []
    if fault == "缺前提":
        data["必要前提"][0].update(原句="沈禾已将账册交出。")
    if fault == "自己先于自己":
        data["必要前提"][0].update(依据记录=0, 原句="无", 前置行动="交账", 能同章=True)
    if fault == "谎报超期":
        data.update(决定="硬期限已无法兑现", 违约原话=volume.parent.QUOTE, 锁定章位=1)
    with pytest.raises(DispatchError):
        send(end, data)


def test_case_D11_missing_material_stops_dispatch(end):
    agent = send(end, dict(决定="缺材料", 未知项=["原账册持有人"], 待核范围=[1]))
    assert agent.status() == "read" and not agent.schedule()


@pytest.mark.parametrize("opened", ["three"], indirect=True)
@pytest.mark.parametrize("decision", ["继续普通章", "进入收束", "准备终章"])
def test_case_D11_closing_does_not_shorten_a_fixed_book(end, decision):
    m, (_, svc, _, _), _, s, p = end
    data = propose(decision)
    if decision == "准备终章":
        with pytest.raises(DispatchError):
            send(end, data)
        return
    send(end, data)
    assert send(end, review()).status() == "P07"
    assert svc.db.read(lambda c: m.approval(c, s, p)).decision == decision
    after, chosen = certificate(end)
    with pytest.raises(ValueError):
        svc.db.write(lambda c: m.issue(c, s, after, p, 3, lambda *_: chosen))


@pytest.mark.parametrize("case", ["同章", "须隔章", "未列明"])
def test_case_D11_same_chapter_requires_an_explicit_ordered_precursor(opened, case):
    from novel.planning import ending

    v, (_, source, gw, _), _, _ = opened
    data = volume.draft(opened)
    first = volume.parent.step("开柜", deadline="第1章", result=("取回",))
    first["依据"] = ["记录1"]
    seq = data["近期行动"][0]["有序行动"]
    seq[0]["前提"] = [[dict(引用="结果:开柜:1", 条件="无")]]
    report = volume.review(data)
    report["核对项"][1]["编号"] = 2
    report["核对项"].append(
        dict(report["核对项"][1], 编号=1, 原句=first["行动"]["描述"], 计划落点="开柜")
    )
    seq.insert(0, first)
    volume.send(opened, "P03", data)
    s = volume.send(opened, "P02", report).adopt().actual
    p = source[1].db.read(lambda c: v.next_chapter(c, s, 1))
    end = ending, source, gw, s, p
    answer = propose()
    answer["终章责任"].insert(0, "开柜｜取回已有凭据")
    if case != "未列明":
        answer["必要前提"].append(
            dict(行动="交账", 前置行动="开柜", 依据记录=0, 原句="无", 能同章=case == "同章")
        )
    if case == "同章":
        assert send(end, answer).status() == "review"
    else:
        with pytest.raises(DispatchError):
            send(end, answer)
