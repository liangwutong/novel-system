"""J07. Compare only the approved branch's actually received text, before selection."""

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import MaterialError, Request
from novel.gateway.dispatch import DispatchError
from novel.library.review.rights import withdraw
from novel.planning.comparison import Comparison
from novel.planning.trial import Trials
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing import receive
from tests import test_gateway_approval as w
from tests import test_trials as pair
from tests.flash import WRITER
from tests.test_candidate_overlap import CHANGED, OUTSIDE
from tests.test_candidate_overlap import library as library
from tests.test_draft import tape as stream
from tests.test_plan_comparison import OLD
from tests.test_review_flow import WHO
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]
PLAIN = "沈禾查清1号船。\n他拢着袖子目送渡船。"
DOUBT = "沈禾准备查清1号船。\n他拢着袖子目送渡船。"


@pytest.fixture
def written(released, opened):
    from novel.writing.trials.screen import Screen

    flow, sim, data = pair.opening(opened)
    raw, other = pair.variants(data)
    sim.expect("P07", "trial", raw)
    sim.expect("P02", "pair", pair.reply(data, other))
    outcome = Trials(flow).review()
    permit, sibling = outcome.branches
    task = 800
    p, gw = flow.plan, flow.plan.gateway
    snap = flow.snap

    def enroll(c):
        graph.add(
            c,
            flow.b,
            "planning",
            tuple(
                graph.Task(task + i, k, snap.snapshot_id, "试写", accept, chapter=1)
                for i, (k, accept) in enumerate(
                    (("check", "W01"), ("trial", "W04"), ("check", "V02"))
                )
            ),
        )

    flow.db.write(enroll)

    def request(n):
        return Request(flow.b, "planning", n, f"试写{n}", snap, {}, branch=permit.branch)

    def block(slot, value, n, scope="visible"):
        return Block(slot, value, w.RecordRef(flow.b, "核准材料", n, 1), scope)

    def emit(text):
        scene = receive.Scene(
            1, 1, 1, 6, 150, "沈禾持有原账册。", outcome.stop, "查清1号船", "应答自定", trial=True
        )
        draft = receive.prepare(
            gw,
            request(task + 1),
            scene,
            blocks=(
                block("叙述", "沈禾所见。", 1),
                block("现场", "沈禾在渡口。", 2),
                block("接缝", scene.start, 3),
            ),
            receiver=WRITER,
            reviewer=w.REVIEWER,
            viewpoint="沈禾",
            cutoff=0,
            moment=1,
        )
        sim.expect("W01", "main", dict(条目=[w.ALLOW]))
        review = gw.approval.prepare(
            gw,
            request(task),
            (draft.job,),
            limits=block("限制", "不提前离岸。", 4),
            basis=block("私有依据", "仅沈禾在场。", 5, "private"),
        )
        review.submit(gw, p._claim(task))
        replay = stream((None, (None, flow.s, None, None)), gw.prepare(draft.job), text)
        writer = replay_gateway(sim.cfg, flow.s, gw.authority, approval=gw.approval, replay=replay)
        chosen = draft.submit(writer, p._claim(task + 1))
        replay.finish()
        assert draft.read_trial(gw, chosen) == text
        return permit, outcome.stop, draft, text

    def restart(comparison=None):
        return Screen(gw, p.store, WHO, comparison or p.comparison, claim=p._claim)

    sim.calls.clear()
    return flow, sim, emit, restart, sibling, task + 2


def test_case_J07_only_own_committed_text_and_current_source(written):
    flow, sim, emit, restart, other, _ = written
    args = emit(PLAIN)
    report = restart().run(*args)
    assert report.status == "clear" and len(report.digest) == 64
    assert flow.db.read(report.fence)
    assert [entry[0] for entry in sim.calls] == [("W01", "main")]
    with pytest.raises(MaterialError):
        restart().run(other, *args[1:])
    with pytest.raises(MaterialError):
        restart().run(*args[:-1], PLAIN + "他随后上船了。")
    stamp = flow.plan.comparison.sources[0].ref.stamp
    withdraw(flow.db, flow.b, stamp)
    assert not flow.db.read(report.fence)
    assert flow.db.read(lambda c: graph.head(c, flow.b)) == flow.snap


def test_case_J07_c08_missing_adjudication_cannot_be_passed_by_v02(written):
    _, sim, emit, restart, _, task = written
    args = emit(OLD + "。" + PLAIN)
    report = restart().run(*args, task=task)
    assert report.status == "pending"
    assert not any(key[0] == "V02" for key, _, _ in sim.calls)


@pytest.mark.parametrize("fault", ["none", "foreign", "omitted"])
def test_case_J07_disputed_result_requires_exact_covered_evidence(written, fault):
    _, sim, emit, restart, _, task = written
    args = emit(DOUBT)
    assert restart().run(*args).status == "review"

    def issue(n, quote):
        return dict(
            项号=n,
            范围=[1, 2],
            原句=[dict(材料别号="本稿", 段号=2 if n == 1 else 1, 引句=quote)],
            依据=[dict(类型="依据", 编号=n)],
            理由="核对试稿原段",
            待查处=[],
            失效前提=[],
            判定="通过",
            阅读疑点="无",
        )

    missing = issue(2, "准备查清1号船" if fault != "foreign" else "另一支已验完")
    missing.pop("阅读疑点")
    missing.update(
        判定="返修正文", 已查范围=[1, 2], 欠缺条件="只有准备", 最小范围=[1], 通过条件="实际完成查验"
    )
    rows = [issue(1, "目送渡船"), missing]
    sim.expect(
        "V02",
        "trial",
        dict(覆盖=[1, 2], 逐项裁定=rows if fault != "omitted" else rows[:1], 重大首次披露=False),
        "准备查清1号船",
        "目送渡船",
    )
    if fault != "none":
        with pytest.raises(DispatchError, match="schema_error"):
            restart().run(*args, task=task)
        return
    report = restart().run(*args, task=task)
    assert report.status == "reject"
    assert restart().run(*args, task=task).digest == report.digest
    assert not sim.queue and sum(key[0] == "V02" for key, _, _ in sim.calls) == 1


@pytest.fixture
def approved(opened):
    # E04's joint reading fixture uses the same book service and authorized replay profile.
    return opened[1]


def test_case_J07_joint_reading_rejects_a_copy_once_even_if_the_ending_matches(written, library):
    flow, tape, emit, restart, _, task = written
    args = emit(OUTSIDE[0] + "。" + PLAIN)
    port = Comparison(
        flow.plan.store, library.checks, (library.source,), background=library.background
    )
    library.verdict = "局部重写"
    report = restart(port).run(*args, task=task)
    assert report.status == "reject" and report.reason == "substantial_overlap"
    assert restart(port).run(*args).digest == report.digest
    assert len(library.replay.calls) == 1 and not any(key[0] == "V02" for key, _, _ in tape.calls)
    withdraw(flow.db, flow.b, library.grant.fingerprint)
    assert not flow.db.read(report.fence)


def test_case_J07_only_the_requested_two_sides_are_supplemented_once(written, library):
    flow, _, emit, restart, _, _ = written
    args = emit("\n".join((OUTSIDE[0], CHANGED[1], PLAIN)))
    port = Comparison(
        flow.plan.store, library.checks, (library.source,), background=library.background
    )
    library.verdict = "补证"
    report = restart(port).run(*args)
    assert report.status == "clear" and flow.db.read(report.fence)
    prompt = library.replay.calls[-1][1]
    assert CHANGED[1] in prompt and OUTSIDE[1] in prompt and OUTSIDE[2] not in prompt
    assert restart(port).run(*args).digest == report.digest
    assert len(library.replay.calls) == 2
    withdraw(flow.db, flow.b, library.grant.fingerprint)
    assert not flow.db.read(report.fence)
    assert restart(port).run(*args).status == "pending"
    assert len(library.replay.calls) == 2


def test_case_J07_untracked_reading_is_not_an_authorized_trial(written):
    flow, _, emit, restart, _, _ = written
    args = emit(PLAIN)
    report = restart().run(*args)
    assert flow.db.read(report.fence)

    def untrack(c):
        c.execute(
            """UPDATE writing_candidates SET origins=json_set(origins,'$.reading',?)
                     WHERE book_id=? AND task_id=?""",
            ("d" * 64, flow.b, args[2].job.request.task_id),
        )
        return report.fence(c)

    assert not flow.db.write(untrack)
