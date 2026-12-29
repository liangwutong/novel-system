"""J01. Real chapter, public assignment and gateway, with trusted preflight inputs."""

from dataclasses import replace

import pytest

from novel.workflow import graph
from tests import test_release as delivery
from tests.test_commission_verify import transport
from tests.test_gateway_approval import claim
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter import prepared as prepared
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_release import assigned as assigned
from tests.test_release_projection import released as released
from tests.test_titles import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def stage(assigned):
    from novel.writing import questions as q

    run = delivery.send(assigned, "P08", delivery.TASK)
    job = run.job()
    lease = claim(run.gateway, job.request.task_id)
    real = job.review_items[0][0]
    assert real.blocks[0].slot == "任务" and real.viewpoint == "沈禾"
    grant = q.Access("沈禾", ("补查前情", "请求范例", "退回任务"), "核定1")
    signals = tuple(
        q.Signal(
            q.Event("前场变化", 7, 1, i),
            1,
            category,
            "原账册",
            focus,
            "许川收到原账册",
            (1,),
            grant,
        )
        for i, (category, focus) in enumerate(
            (
                ("写法选择", "亲手"),
                ("前情疑点", "许川"),
                ("前情疑点", "沈禾"),
                ("范围争议", "目送渡船"),
            ),
            1,
        )
    )
    facts = q.Inputs((1,), 1, "已核", "无须学习", signals, reads=1, examples=1)
    return q, run, job, lease, facts


def test_case_J01_recover_and_review_two_exact_targets(stage, assigned):
    q, run, job, lease, facts = stage
    batch = q.freeze(run.gateway, job, lease, facts)
    assert [i.category for i in batch.items] == ["范围争议", "前情疑点", "前情疑点", "写法选择"]
    assert [i.focus for i in batch.items[1:3]] == ["沈禾", "许川"]
    assert len({i.question_id for i in batch.items}) == 4
    assert [i.alias for i in batch.items] == [f"{batch.prefix}-{i}" for i in range(1, 5)]
    assert [i.actions for i in batch.items] == [
        ("退回任务",),
        ("补查前情",),
        ("补查前情",),
        ("请求范例",),
    ]
    review = batch.prepare(run.gateway, job)
    [(decision, packet), (writer, target)] = review.job.review_items
    assert not decision.tools and decision.schema.key.card == "W03"
    assert "船主等着结账" not in packet.compiled.user
    assert "原账册" in packet.compiled.user and target == job.review_items[0][1]
    answer = dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    replay, _ = transport(
        assigned[1], review.job.step, run.gateway.prepare(review.job).frozen, answer
    )
    again = delivery.prepare(assigned, replay)
    restored = q.freeze(again.gateway, job, lease, facts)
    assert restored.items == batch.items
    restored.prepare(again.gateway, job).submit(again.gateway, lease)
    replay.finish()
    again.gateway.approval.require(decision, packet)
    again.gateway.approval.require(writer, target)
    assert (
        run.db.read(lambda c: graph.current(c, run.book, writer.request.task_id)["reason"])
        == "writing_questions"
    )
    assert (
        run.db.read(lambda c: graph.current(c, run.book, decision.request.task_id)["state"])
        == "ready"
    )
    assert (
        run.db.read(lambda c: q.lookup(c, decision.request, packet.frozen.fingerprint)).items
        == batch.items
    )


def test_case_J01_no_hard_gap_can_be_skipped(stage):
    q, run, job, lease, facts = stage
    for changed in (dict(hard="待取证"), dict(learning="未执行"), dict(hard="矛盾")):
        with pytest.raises(ValueError):
            q.freeze(run.gateway, job, lease, replace(facts, signals=(), **changed))
    batch = q.freeze(run.gateway, job, lease, replace(facts, signals=()))
    assert not batch.items and batch.decision is None
    assert batch.prepare(run.gateway, job).job.review_items == job.review_items


def test_case_J01_only_approved_evidence_can_affect_selection(stage):
    q, run, job, lease, data = stage
    a, b, c, d = data.signals
    for bad in (
        replace(a, subject="船主"),
        replace(a, optional=False),
        replace(a, evidence=(900,)),
        replace(a, source=True),
        replace(a, source=997),
        replace(a, scene=2),
        replace(a, resolved=True),
        replace(a, source=replace(a.source, kind="修订接缝")),
    ):
        with pytest.raises(ValueError):
            q.freeze(run.gateway, job, lease, replace(data, signals=(bad,)))
    blocked = replace(a, access=replace(a.access, purpose="planning"))
    wrong = replace(b, access=replace(b.access, viewpoint="许川"))
    batch = q.freeze(
        run.gateway, job, lease, replace(data, signals=(blocked, wrong, c, d), reads=0)
    )
    assert [i.category for i in batch.items] == ["范围争议"]
    assert "补查前情余" not in batch.decision.blocks[-2].text
    assert "请求范例余" not in batch.decision.blocks[-2].text
    for request, fp in (
        (replace(batch.decision.request, branch="乙"), batch.packet),
        (batch.decision.request, "0" * 64),
    ):
        with pytest.raises(ValueError, match="stale_mapping"):
            run.db.read(lambda conn, r=request, p=fp: q.lookup(conn, r, p))


def test_case_J01_positive_identity_and_indistinguishable_signals(stage):
    q, run, job, lease, data = stage
    a, b, c, d = data.signals
    a = replace(a, matter="第六场紧接停船")
    twin = replace(a, source=q.Event("称谓歧义", 12, 2, 1))
    other = replace(b, source=q.Event("称谓歧义", 13, 2, 1))
    facts = replace(data, signals=(a, b, c, d, a, twin, other))
    batch = q.freeze(run.gateway, job, lease, facts)
    assert [i.focus for i in batch.items] == ["目送渡船", "沈禾", "亲手"]
    rows = run.db.read(
        lambda conn: list(
            conn.execute(
                "SELECT disposition,representative FROM question_entries ORDER BY question_id"
            )
        )
    )
    assert len(rows) == 6 and [r[0] for r in rows].count("不可区分") == 2
    assert [r[1] for r in rows if r[0] == "同题"] == [batch.items[-1].question_id]
    with pytest.raises(ValueError, match="question_collision"):
        q.freeze(run.gateway, job, lease, replace(data, signals=(replace(a, focus="原账册"),)))


def test_case_J01_independent_private_basis_and_immutable_aliases(stage, monkeypatch):
    q, run, job, lease, data = stage
    monkeypatch.setattr(q.ledger.secrets, "token_hex", lambda _: "4394ce052798")
    batch = q.freeze(run.gateway, job, lease, data)
    original = batch.prepare(run.gateway, job)
    changed = replace(
        job,
        blocks=(
            *job.blocks[:5],
            replace(job.blocks[5], text="隐情有变，船主已结账。"),
            *job.blocks[6:],
        ),
    )
    reread = q.freeze(run.gateway, changed, lease, data)
    checked = reread.prepare(run.gateway, changed)
    assert original.expected != checked.expected
    assert [p.frozen.data for _, p in original.job.review_items] == [
        p.frozen.data for _, p in checked.job.review_items
    ]
    assert (
        original.job.review_items[0][1].compiled.user
        == checked.job.review_items[0][1].compiled.user
    )
    assert batch.prefix == "4394ce052798" and reread.items == batch.items
    with pytest.raises(ValueError, match="changed_questions"):
        q.freeze(run.gateway, job, lease, replace(data, examples=0))
    run.db.write(
        lambda c: c.execute("UPDATE question_entries SET alias='乱序' WHERE ordinal=2").rowcount
    )
    with pytest.raises(ValueError, match="wrong_mapping"):
        run.db.read(lambda c: q.lookup(c, batch.decision.request, batch.packet))


def test_case_J01_prefix_budget_including_empty_replay(stage):
    from novel.prompts.compile import Budget

    q, run, job, lease, data = stage

    # Only the second whole question is oversized. A smaller third question must not jump it.
    def counter(route, text):
        return 40000 if "回读与“沈禾”" in text else len(text.encode())

    batch = q.freeze(run.gateway, job, lease, data, budget=Budget(counter=counter))
    assert [i.category for i in batch.items] == ["范围争议"]
    assert (
        run.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM question_entries WHERE disposition='超额未采用'"
            ).fetchone()[0]
        )
        == 3
    )


def test_case_J01_unfittable_first_item_remains_empty_after_restart(stage):
    from novel.prompts.compile import Budget

    q, run, job, lease, data = stage
    for _ in range(2):
        empty = q.freeze(run.gateway, job, lease, data, budget=Budget(effective_limit=4000))
        assert not empty.items and not empty.prefix and not empty.decision


def test_case_J01_revision_and_trial_choices_do_not_request_examples(stage):
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey

    q, run, job, lease, data = stage
    writer = job.review_items[0][0]
    draft = replace(writer, schema=ReplySchema(RoundKey("W04", "trial")))
    choices = dict(enumerate(data.signals, 1))
    offered, _ = q.select(draft, RoundKey("W03"), data, choices, manifest=draft.blocks)
    assert [s.actions for s in offered] == [("退回任务",)]
    revision = replace(
        writer,
        schema=ReplySchema(RoundKey("V04")),
        receiver=replace(writer.receiver, role="V04"),
        blocks=tuple(
            replace(writer.blocks[0], slot=slot)
            for slot in ("问题", "视角", "修改范围", "通过条件", "待换原文或原意", "接缝")
        ),
    )
    prep = run.gateway.approval.prepare(
        run.gateway, job.request, (revision,), limits=job.blocks[4], basis=job.blocks[5]
    )
    a, b, c, d = data.signals
    fix = replace(d, source=q.Event("修订接缝", 7, 1, 1))
    batch = q.freeze(run.gateway, prep.job, lease, replace(data, signals=(a, b, c, fix)))
    assert batch.decision.schema.key == RoundKey("W03", "revision")
    assert [x.category for x in batch.items] == ["范围争议", "前情疑点", "前情疑点"]
    assert [
        j.schema.key.card for j, _ in batch.prepare(run.gateway, prep.job).job.review_items
    ] == ["W03", "V04"]


def test_case_J01_real_p07_review_binding_and_coverage(prepared):
    from novel.writing import questions as q
    from novel.writing.questions.ledger import _identities
    from tests import test_planning_chapter as plan
    from tests.test_gateway_approval import A

    module, (_, svc, _, _), *_ = prepared
    p = plan.proposal(prepared)
    p["场次与候选材料编号"][0]["执笔待决项"] = [
        plan.question(),
        plan.question("许川会不会先伸手？"),
    ]
    plan.send(prepared, "P07", p)
    head = plan.send(prepared, "P02", plan.report(p, ("可选", "已解决"))).adopt().actual
    adopted = svc.db.read(lambda c: module.results(c, head))
    writer = replace(
        A,
        scene=1,
        request=replace(A.request, book_id=svc.book, expected=head, branch=adopted.branch),
    )
    first, resolved = adopted.questions
    signal = q.Signal(
        first.id,
        1,
        "写法选择",
        "交接",
        "描写",
        "只写所见",
        (1, 2),
        q.Access("沈禾", ("请求范例",), "已核写法"),
        binding="A1",
    )

    def link(*signals):
        data = q.Inputs((1,), 1, "已核", "无须学习", signals, examples=1)
        return svc.db.read(lambda c: _identities(c, adopted, writer, data))

    assert link(signal, signal) == ({first.id: signal}, [])
    with pytest.raises(ValueError, match="unmapped_question"):
        link()
    with pytest.raises(ValueError, match="unverified_question"):
        link(signal, replace(signal, source=resolved.id))
    with pytest.raises(ValueError, match="unverified_question"):
        link(replace(signal, binding="M1"))


def test_case_J01_mixed_verdict_does_not_give_writer_the_decision_permission(stage, assigned):
    from novel.gateway.dispatch import DispatchError

    q, run, job, lease, data = stage
    batch = q.freeze(run.gateway, job, lease, data)
    review = batch.prepare(run.gateway, job)
    limits = review.job.blocks[4].text.splitlines()[0]
    deny = dict(
        范围="件2",
        决定="需补证",
        原句=[],
        依据=[dict(材料别号="限制", 段号=1, 引句=limits)],
        最小处置="现场补足依据",
        复查条件="能辨明交接人",
    )
    answer = dict(条目=[dict(范围="件1", 决定="可发送"), deny])
    replay, _ = transport(
        assigned[1], review.job.step, run.gateway.prepare(review.job).frozen, answer
    )
    again = delivery.prepare(assigned, replay)
    review.submit(again.gateway, lease)
    replay.finish()
    first, second = review.job.review_items
    run.gateway.approval.require(*first)
    with pytest.raises(DispatchError):
        run.gateway.approval.require(*second)
