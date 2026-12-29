"""J02. Actual J01/T11 approved packets and a strictly local J03 transaction consumer."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError
from novel.gateway.schema import Repair, Reply, ReplyError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph
from tests import test_commission_verify as replaying
from tests import test_release as delivery
from tests.test_gateway_approval import claim
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_questions import stage as stage
from tests.test_release import assigned as assigned
from tests.test_release_projection import released as released
from tests.test_titles import source as source

pytestmark = pytest.mark.offline


def transport(assigned, step, packet, value, *, fenced=False):
    encode = replaying.encode

    def content(obj):
        if obj is value and fenced:
            return b"```json\n" + encode(value) + b"\n```"
        return encode(obj)

    with patch.object(replaying, "encode", content):
        replay, _ = replaying.transport(assigned[1], step, packet.frozen, value)
    return replay, delivery.prepare(assigned, replay).gateway


@pytest.fixture
def opened_decision(stage, assigned):
    from novel.writing import decision

    q, run, job, lease, data = stage
    style, *others = data.signals
    change = replace(
        style, new_setting=True, access=replace(style.access, actions=("请求范例", "提请规划"))
    )
    batch = q.freeze(run.gateway, job, lease, replace(data, signals=(change, *others)))
    review = batch.prepare(run.gateway, job)
    answer = dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    replay, gw = transport(assigned, 1, run.gateway.prepare(review.job), answer)
    review.submit(gw, lease)
    replay.finish()
    return decision.Decision(run.gateway, batch), batch, job


def recall(item):
    return dict(
        决定="补查前情", 目标问题号=item.alias, 对象=item.subject, 旧事=item.focus, 用途=item.effect
    )


def citation(material, text):
    return dict(材料别号=material, 段号=1, 引句=text)


def decode(d, value, *, fenced=False):
    text = canonical(value)
    if fenced:
        text = "```json\n" + text + "\n```"
    return d.packet.decode(d.job, Reply(text, "stop"), d.check)


def handlers(decision, seen):
    def save(c, current, choice, ref):
        seen.append(choice)
        return Change(current, (RecordRef(current.book_id, "选择样本", choice.request.task_id, 1),))

    return {name: save for name in decision.ACTIONS}


def test_case_J02_only_second_exact_binding_reaches_consumer(opened_decision, assigned):
    from novel.writing import decision

    d, batch, _ = opened_decision
    x, y = batch.items[1:3]
    assert x.subject == y.subject and x.focus != y.focus
    replay, gw = transport(assigned, 1, d.packet, recall(y))
    seen = []
    routes = handlers(decision, seen)
    lease = claim(gw, d.job.request.task_id)
    with pytest.raises(ValueError, match="missing_consumer"):
        decision.Decision(gw, batch).submit(lease, {"补查前情": routes["补查前情"]})
    decision.Decision(gw, batch).submit(lease, routes)
    replay.finish()
    (choice,) = seen
    assert choice.item == y and choice.question_id == y.question_id
    assert choice.destination == "W02" and choice.packet == choice.original == batch.packet
    assert choice.value.model_dump() == recall(y)
    assert (
        gw.service.db.read(lambda c: graph.current(c, gw.service.book, choice.writer)["state"])
        == "blocked"
    )


def test_case_J02_invalid_selection_never_qualifies_for_repair(opened_decision):
    d, batch, _ = opened_decision
    boundary, first, second, style = batch.items
    valid = recall(second)
    invalid = [
        {k: v for k, v in valid.items() if k != "目标问题号"},
        dict(valid, 目标问题号="本次任务"),
        dict(valid, 目标问题号=first.alias),
        dict(valid, 目标问题号=boundary.alias),
        dict(valid, 目标问题号=style.alias),
        dict(valid, 目标问题号=second.alias + " "),
        dict(valid, 目标问题号="上一批-2"),
        dict(valid, 对象="许川"),
        dict(valid, 旧事=first.focus),
        dict(valid, 用途="改写后文"),
        dict(valid, 目标问题号=[second.alias]),
        dict(valid, 用途=" "),
        dict(valid, 决定=["可以执笔"]),
        dict(决定="可以执笔", 目标问题号=second.alias),
        dict(决定="可以执笔", 对象=None),
        dict(
            决定="提请规划", 目标问题号=style.alias, 设定=style.focus, 影响=style.effect, 能否绕开=1
        ),
        dict(决定="退回任务", 目标问题号="本次任务", 退回原因="缺证", 依据=[]),
        dict(
            决定="退回任务",
            目标问题号="本次任务",
            退回原因="缺证",
            依据=[citation("原句1", boundary.focus)],
        ),
        dict(
            决定="退回任务",
            目标问题号=boundary.alias,
            退回原因="缺证",
            依据=[citation("原句1", "凭空出现")],
        ),
    ]
    # The scene stop is quoted twice. An anchor alone does not determine the cited occurrence.
    invalid.append(
        dict(
            决定="退回任务",
            目标问题号=boundary.alias,
            退回原因="接缝",
            依据=[citation("原句1", boundary.focus)],
        )
    )
    for obj in invalid:
        for fenced in (True, False):
            with pytest.raises(ReplyError):
                decode(d, obj, fenced=fenced)
    assert isinstance(decode(d, valid, fenced=True), Repair)


def test_case_J02_exclusive_routes_and_return_evidence(opened_decision):
    d, batch, _ = opened_decision
    boundary, _, _, style = batch.items
    for obj, route, target in (
        (dict(决定="可以执笔"), "W04", None),
        (
            dict(
                决定="退回任务",
                目标问题号="本次任务",
                退回原因="缺少交接要求",
                依据=[citation("公开任务1", "亲手将原账册交给许川")],
            ),
            "P07",
            None,
        ),
        (
            dict(
                决定="退回任务",
                目标问题号=boundary.alias,
                退回原因="停点疑义",
                依据=[citation("原句1", "写到目送渡船为止")],
            ),
            "P07",
            boundary.question_id,
        ),
        (
            dict(
                决定="请求范例",
                目标问题号=style.alias,
                原打算=style.effect,
                可变处=style.focus,
                阅读问题=style.question,
            ),
            "L04",
            style.question_id,
        ),
        (
            dict(
                决定="提请规划",
                目标问题号=style.alias,
                设定=style.focus,
                影响=style.effect,
                能否绕开=False,
            ),
            "P07",
            style.question_id,
        ),
    ):
        accepted = decode(d, obj)
        assert d.resolve(accepted.value) == (
            route,
            next((i for i in batch.items if i.question_id == target), None),
        )


def test_case_J02_stale_map_and_cross_branch_are_never_sent(opened_decision):
    from novel.writing import decision

    d, batch, _ = opened_decision
    req = d.job.request
    with pytest.raises(ValueError, match="changed_decision"):
        decision.Decision(
            d.gateway, replace(batch, decision=replace(d.job, request=replace(req, branch="另案")))
        )
    d.gateway.service.db.write(lambda c: c.execute("UPDATE question_batches SET active=0").rowcount)
    seen = []
    with pytest.raises(ValueError, match="stale_mapping"):
        d.submit(claim(d.gateway, req.task_id), handlers(decision, seen))
    assert not seen and d.gateway.service.latest(req.task_id) is None


def test_case_J02_dispatch_rejects_borrowed_target_without_side_effects(opened_decision, assigned):
    from novel.writing import decision

    d, batch, _ = opened_decision
    wrong = recall(batch.items[1])
    wrong["目标问题号"] = batch.items[2].alias
    replay, gw = transport(assigned, 1, d.packet, wrong, fenced=True)
    seen = []
    task = d.job.request.task_id
    with pytest.raises(DispatchError, match="schema_error"):
        decision.Decision(gw, batch).submit(claim(gw, task), handlers(decision, seen))
    replay.finish()
    assert not seen
    assert (
        gw.service.db.read(lambda c: graph.current(c, gw.service.book, task)["reason"])
        == "schema_error"
    )
    assert gw.service.latest(d.mapping.writer) is None


@pytest.mark.parametrize("change", [False, True])
def test_case_J02_fenced_reply_is_once_only_and_needs_another_w01(
    opened_decision, assigned, change
):
    from novel.writing import decision

    d, batch, job = opened_decision
    original = recall(batch.items[2])
    seen = []
    actions = handlers(decision, seen)
    replay, gw = transport(assigned, 1, d.packet, original, fenced=True)
    task = d.job.request.task_id
    with pytest.raises(DispatchError, match="repair_required"):
        decision.Decision(gw, batch).submit(claim(gw, task), actions)
    replay.finish()
    assert not seen and gw.service.latest(task).attempt == 1
    with pytest.raises(DispatchError, match="missing_approval"):
        d.resume()
    assert (
        gw.service.db.read(lambda c: graph.current(c, gw.service.book, task)["state"]) == "blocked"
    )
    req = replace(job.request, task_id=task + 1, request_id="审执笔决定修复")
    gw.service.db.write(
        lambda c: graph.add(
            c,
            req.book_id,
            req.run_id,
            (
                graph.Task(
                    req.task_id, "check", req.expected.snapshot_id, "格式修正重审", "W01", chapter=1
                ),
            ),
        )
    )
    second = d.correction_review(req, job)
    ((follow, packet),) = second.job.review_items
    assert (
        follow.request == d.job.request
        and follow.attempt == 2
        and "B04" in packet.compiled.template.parts
    )
    assert packet.frozen.fingerprint != batch.packet
    assert second.job.blocks[-1].reason == batch.packet
    replay, gw = transport(assigned, 1, d.gateway.prepare(second.job), delivery.PASS)
    second.submit(gw, claim(gw, req.task_id))
    replay.finish()
    d.resume()
    replay, gw = transport(assigned, 2, packet, recall(batch.items[1]) if change else original)

    def run():
        decision.Decision(gw, batch).submit(claim(gw, task), actions, correction=True)

    if change:
        with pytest.raises(DispatchError, match="schema_error"):
            run()
        assert not seen
    else:
        run()
        (chosen,) = seen
        assert chosen.value.model_dump() == original
        assert chosen.packet == packet.frozen.fingerprint and chosen.original == batch.packet
    replay.finish()
    assert gw.service.latest(task).attempt == 2


def test_case_J02_revision_never_borrows_other_actions_even_for_one_item(stage, assigned):
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey
    from novel.writing import decision

    q, run, job, lease, data = stage
    writer = job.review_items[0][0]
    initial = writer.blocks[0]
    revision = replace(
        writer,
        schema=ReplySchema(RoundKey("V04")),
        receiver=replace(writer.receiver, role="V04"),
        blocks=tuple(
            replace(initial, slot=slot)
            for slot in ("问题", "视角", "修改范围", "通过条件", "待换原文或原意", "接缝")
        ),
    )
    single = run.gateway.approval.prepare(
        run.gateway, job.request, (revision,), limits=job.blocks[4], basis=job.blocks[5]
    )
    boundary = replace(data.signals[-1], source=q.Event("修订接缝", 32, 1, 1))
    batch = q.freeze(run.gateway, single.job, lease, replace(data, signals=(boundary,)))
    review = batch.prepare(run.gateway, single.job)
    answer = dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    replay, gw = transport(assigned, 1, run.gateway.prepare(review.job), answer)
    review.submit(gw, lease)
    replay.finish()
    d = decision.Decision(gw, batch)
    (item,) = batch.items
    bad = dict(
        决定="请求范例",
        目标问题号=item.alias,
        原打算=item.effect,
        可变处=item.focus,
        阅读问题=item.question,
    )
    missing = dict(
        决定="退回任务", 退回原因="越过停点", 依据=[citation("原句1", "写到目送渡船为止")]
    )
    for value in (bad, missing):
        with pytest.raises(ReplyError):
            decode(d, value)
    assert d.resolve(decode(d, dict(决定="可以执笔")).value) == ("V04", None)
    assert d.resolve(decode(d, dict(missing, 目标问题号=item.alias)).value) == ("V02", item)
