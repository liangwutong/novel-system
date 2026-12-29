"""D05/D06. Reopen the verified book before releasing its public projection and initial memory."""

from dataclasses import replace

import pytest

from novel.book import intent, verify
from novel.core.runtime import Phase
from novel.memory import opening
from novel.prompts import RoundKey
from novel.prompts.compile import Budget
from novel.workflow import graph
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import THIRD, entry
from tests.test_commission_intent import PUBLIC, SECRET, main
from tests.test_commission_resolve import group, person, proposal
from tests.test_commission_verify import line, report
from tests.test_opening_memory import item

pytestmark = pytest.mark.offline

CURRENT = "沈禾看守渡口。"
FUTURE = "最后沈禾须把账簿留在渡口。"
CLAUSES = ((1, PUBLIC), (1, SECRET), (2, CURRENT), (2, FUTURE))


@pytest.fixture
def batches():
    style = entry(1, 1, PUBLIC, "偏好", "语气平实")
    style["谁知情与何时能公开"]["公开时点"] = "可公开"
    hidden = item(2, 1, SECRET, "沈禾", "本名", "柳荫", public="终章")
    now = item(1, 2, CURRENT, "沈禾", "看守", "渡口", public="开篇", day="开篇前")
    goal = item(2, 2, FUTURE, "沈禾", "留在渡口", "账簿", kind="未来硬要求")

    def reply(n):
        coverage = [dict(段号=n, 条目序号=[1, 2])]
        if n == 2:
            coverage.append(dict(段号=3, 条目序号=[]))
        return dict(条目=[style, hidden] if n == 1 else [now, goal], 段落覆盖=coverage, 待回查=[])

    first = PUBLIC + SECRET + "见附件1第1段。" + "阴。" * 13
    return first, CURRENT + FUTURE + "雨。" * 12, reply


@pytest.fixture
def verified(chain):
    book, reopen, queue, seen = chain
    names = [
        (person(n, "沈禾", category="人物" if n == 3 else "事项"), p, text)
        for n, (p, text) in enumerate(CLAUSES, 1)
    ]
    approved = report(
        *(line(p, n, text) for n, (p, text) in enumerate(CLAUSES, 1)),
        line(3, "无须登记", THIRD, "无须登记"),
    )
    # Four independent claims are issued in two frozen parts by the active reasoning route.
    queue.extend(
        [
            ("I02", proposal(group(names[:3]))),
            ("I02", proposal(group(names[3:]))),
            ("I03", approved),
        ]
    )
    with reopen() as (db, _, resolve, check):
        parts = resolve.schedule()
        assert parts == (1, 2)
        for part in parts:
            resolve.execute(part)
        assert not resolve.pending()
        check.execute(*check.schedule())
        outcome = db.read(lambda c: verify.results(c, book))
        assert outcome.publishable and set(outcome.approved) == {1, 2, 3, 4}
        assert seen[-1][0] == RoundKey("I03", "compare") and not queue
    return chain


def direction():
    data = main()
    data["整书意图"][1]["依据"][0]["引句"] = FUTURE
    return data


def interpret(story, store, *, budget=None):
    return intent.Intention(
        story.gateway, store, story.receivers, profiles=story.profiles, budget=budget
    )


def test_case_D05_active_repair_and_local_invalidation(verified):
    book, reopen, queue, seen = verified
    bad = direction()
    bad["可见短版"][0]["短句"] = SECRET
    queue.append(("I04", bad))
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        key, message = seen[-1]
        assert key == RoundKey("I04") and message.index(PUBLIC) < message.index(
            SECRET
        ) < message.index(FUTURE) < message.index(THIRD)
        assert db.read(lambda c: c.execute("SELECT count(*) FROM intent_short").fetchone()[0]) == 0
        with pytest.raises(ValueError, match="incomplete_intent"):
            opening.Opening(check.service, check.store).publish()

    queue.append(("I04", direction()))
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        (step,) = worker.schedule()
        receipt = worker.execute(step)
        assert worker.execute(step) == receipt and not worker.schedule()
        assert "仅重拟可见短版" in seen[-1][1] and not queue
        private = db.read(lambda c: intent.results(c, book))
        notes = {i.note.编号: i for i in private.items}
        assert notes[2].note.解释 == SECRET and notes[2].evidence and notes[2].recipient == "P01"
        assert notes[3].note.强度 == "参考" and notes[3].note.另一种读法 != "未说明"
        affected = db.read(lambda c: intent.results(c, book, changed=(2,)))
        assert {v.note.编号 for v in affected.items} == {1, 2}
        visible = db.read(lambda c: intent.public(c, book))
        assert visible == (intent.Public(1, PUBLIC, "偏好"),)
        assert db.read(lambda c: intent.public(c, book, changed=(2,))) == visible
        assert not db.read(lambda c: intent.public(c, book, changed=(1,)))
        assert not db.read(lambda c: intent.public(c, book, recipient="W04"))
        assert story.gateway.committer.current().memory == 0


def test_case_D05_active_batches_and_independent_review(verified):
    book, reopen, queue, seen = verified
    first, second, whole = direction(), direction(), direction()
    first["整书意图"].pop()
    second["整书意图"].pop(0)
    second["叙述与阅读感受"] = []
    first["可见短版"], second["可见短版"] = [], []
    whole["整书意图"][1]["限制范围"] = ["结局"]
    blind = dict(独读=[dict(段号=2, 必要含义="只明确账簿的去处", 仍可有的读法=["暂时托管"])])
    compared = report(line(2, 3, FUTURE, "解释过强"), conclusion="材料不足")
    queue.extend(
        [("I04", first), ("I04", second), ("I04", whole), ("I03", blind), ("I03", compared)]
    )

    # Force a split only for the all-in-one attempt. All actual bytes use normal accounting.
    def count(route, text):
        return route.window + 1 if "整读模式" in text else len(text.encode())

    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store, budget=Budget(counter=count))
        for mode in ("batch", "batch", "merge", "independent", "compare"):
            worker.execute(*worker.schedule())
            assert seen[-1][0] == RoundKey("I04" if mode in {"batch", "merge"} else "I03", mode)
        start, end, merge, independent, review = (msg for _, msg in seen[-5:])
        assert PUBLIC in start and FUTURE not in start and FUTURE in end
        assert all(s in merge for s in (PUBLIC, FUTURE, "分批记录", "关键原段"))
        assert FUTURE in independent and SECRET not in independent and "归还账簿" not in independent
        assert "归还账簿" in review and "只明确账簿的去处" in review
        assert {v.note.编号 for v in db.read(lambda c: intent.results(c, book)).items} == {1, 2}
        assert not worker.schedule() and not queue


def test_case_D06_active_recover_opening_and_read_by_role(verified):
    book, reopen, queue, seen = verified
    queue.append(("I04", direction()))
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        before = story.gateway.committer.current()
        calls = len(seen)
        clock = check.service.runtime.clock

        def interrupt(event):
            if event.phase == Phase.AFTER_WRITE and event.key.operation == "opening":
                raise InterruptedError("mid_opening")

        clock.pause = interrupt
        with pytest.raises(InterruptedError, match="mid_opening"):
            opening.Opening(check.service, check.store).publish()
        clock.pause = lambda _: None
        clock.seconds += 100
        assert story.gateway.committer.current() == before
        assert not db.read(
            lambda c: c.execute("""SELECT EXISTS(SELECT 1 FROM memory_records)
        OR EXISTS(SELECT 1 FROM memory_publications) OR EXISTS(SELECT 1 FROM memory_evidence)
        OR EXISTS(SELECT 1 FROM tasks WHERE acceptance='P01')""").fetchone()[0]
        )

    with reopen() as (_, _, _, check):
        published = opening.Opening(check.service, check.store).publish()
        assert published.actual == replace(before, snapshot_id="opening1", memory=1)
    with reopen() as (db, story, _, check):
        assert opening.Opening(check.service, check.store).publish() == published
        assert (
            story.gateway.committer.current() == published.actual
            and len(seen) == calls
            and not queue
        )
        (successor,) = published.successors
        assert db.read(lambda c: graph.current(c, book, successor)["state"]) == "ready"
        assert (
            db.read(
                lambda c: c.execute("SELECT count(*) FROM tasks WHERE acceptance='P01'").fetchone()[
                    0
                ]
            )
            == 1
        )
        head = published.actual
        plan = db.read(lambda c: opening.planning(c, head))
        assert SECRET in repr(plan.intent.items) and plan.intent_records == {
            1: (1,),
            2: (2,),
            3: (),
        }
        assert (plan.records[3].kind, plan.records[3].state) == ("要求", "待办")
        for n, (_, text) in enumerate(CLAUSES, 1):
            record = dict(published.mapping)[n]
            (proof,) = db.read(
                lambda c, record=record: opening.evidence(c, check.store, head, record)
            )
            assert proof.source.owner_id == book and proof.quote == text
        task = successor + 1
        db.write(
            lambda c: graph.add(
                c,
                book,
                "planning",
                (graph.Task(task, "write", head.snapshot_id, "渡口", "P08", chapter=1),),
            )
        )
        scene = opening.Scene(task, tuple(dict(published.mapping).values()))
        (line,) = db.read(lambda c: opening.writer(c, head, scene))
        assert line.name == "沈禾" and line.text == CURRENT
        assert not db.read(lambda c: opening.writer(c, head, replace(scene, cutoff=1)))


@pytest.mark.parametrize("repeat", [False, True])
def test_case_D05_active_resume_only_metered_truncation(verified, repeat):
    from novel.gateway.dispatch import DispatchError

    book, reopen, queue, seen = verified
    queue.extend([("I04", "length"), ("I04", "length" if repeat else direction())])
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        (step,) = worker.schedule()
        with pytest.raises(DispatchError, match="truncated"):
            worker.execute(step)
        assert len(queue) == 1 and worker.pending() == (step,)
        assert db.read(lambda c: c.execute("SELECT count(*) FROM intent_short").fetchone()[0]) == 0
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.service.runtime.clock.seconds += 100
        worker.service.recover()
        if repeat:
            with pytest.raises(DispatchError, match="truncated"):
                worker.execute(step)
            worker.service.runtime.clock.seconds += 100
            worker.service.recover()
            with pytest.raises(DispatchError, match="truncated"):
                worker.execute(step)
            assert worker.pending() == (step,)
        else:
            ref = worker.execute(step)
            assert worker.execute(step) == ref and not worker.pending()
        assert not queue and "失效条件必须" in seen[-1][1] and "失效条件必须" not in seen[-2][1]
        assert PUBLIC in seen[-1][1] and FUTURE in seen[-1][1]


@pytest.mark.parametrize("changed", [False, True])
def test_case_D05_rewrite_keeps_private_reading_and_checks_public_selection(verified, changed):
    from novel.gateway.dispatch import DispatchError

    book, reopen, queue, seen = verified
    private = direction()
    private["可见短版"][0]["短句"] = SECRET
    changed_body = direction()
    changed_body["整书意图"][0]["理由"] = "擅自改写"
    patch = {key: [] for key in private}
    patch["可见短版"] = (private if changed else direction())["可见短版"]
    queue.extend([("I04", private), ("I04", changed_body), ("I04", patch)])
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        (step,) = worker.schedule()
        if changed:
            with pytest.raises(DispatchError, match="schema_error"):
                worker.execute(step)
            assert worker.pending() == (step,)
            assert (
                db.read(lambda c: c.execute("SELECT count(*) FROM intent_short").fetchone()[0]) == 0
            )
        else:
            worker.execute(step)
            assert db.read(lambda c: intent.public(c, book)) == (intent.Public(1, PUBLIC, "偏好"),)
            result = db.read(lambda c: intent.results(c, book))
            assert "擅自改写" not in repr(result.items) and SECRET in repr(result.items)
        assert not queue and "三个私有列表" in seen[-1][1]


@pytest.mark.parametrize("missing", [False, True])
def test_case_D05_review_keeps_one_verdict_per_intent_evidence(verified, missing):
    from novel.gateway.dispatch import DispatchError

    book, reopen, queue, seen = verified
    whole = direction()
    note = whole["整书意图"][1]
    note["限制范围"] = ["结局"]
    note["依据"].append(dict(段号=2, 引句=CURRENT))
    blind = dict(独读=[dict(段号=2, 必要含义="两件事", 仍可有的读法=[])])
    partial = report(line(2, 3, FUTURE))
    full = report(line(2, 3, FUTURE), line(2, 3, CURRENT, "解释过强"), conclusion="材料不足")
    queue.extend(
        [("I04", whole), ("I03", blind), ("I03", partial), ("I03", partial if missing else full)]
    )
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        worker.execute(*worker.schedule())
        (step,) = worker.schedule()
        if missing:
            with pytest.raises(DispatchError, match="schema_error"):
                worker.execute(step)
            assert worker.pending() == (step,)
            with pytest.raises(ValueError, match="incomplete_intent"):
                db.read(lambda c: intent.results(c, book))
        else:
            worker.execute(step)
            assert {v.note.编号 for v in db.read(lambda c: intent.results(c, book)).items} == {1, 2}
        assert not queue and "逐项核对须有2行" in seen[-1][1]
        assert "逐项核对须有" not in seen[-2][1]

    if missing:
        rows = [line(2, 3, "引证3-1"), line(2, 3, "引证3-2", "解释过强")]
        queue.append(("I03", report(*rows, conclusion="材料不足")))
        from novel.book.extract import read
        from ops import story_baseline
        from ops.story_intake import Originals

        def authority(worker):
            rows = worker.db.read(lambda c: read(c, book, worker.store))
            originals = Originals(
                {r.version.text.source: r.version for r in rows.values()}, len(rows)
            )
            return story_baseline._rights(
                worker.service,
                worker.store,
                originals,
                "c" * 64,
                worker.gateway.committer.current(),
            )[0]

        with reopen() as (db, story, _, check):
            worker = interpret(story, check.store)
            original = worker.job(step)
            bound = authority(worker)
            child = worker._task()
            role = replace(story_baseline.RECEIVER, role="I03")
            req = replace(
                original.request,
                request_id=f"intent_{child}",
                task_id=child,
                parent=original.request.task_id,
                payload=dict(original.request.payload, indexed=True),
            )
            block = original.blocks[-1]
            assert bound.lookup(req, block, role, "summary") == "c" * 64
            assert not bound.lookup(replace(req, parent=1), block, role, "summary")
            assert not bound.lookup(
                replace(req, payload=dict(req.payload, previous="other")), block, role, "summary"
            )
            assert not bound.lookup(req, block, replace(role, role="I02"), "summary")
        with reopen() as (db, story, _, check):
            worker = interpret(story, check.store)
            worker.execute(step)
            assert not queue and "引证3-1" in seen[-1][1]
        with reopen() as (db, story, _, check):
            worker = interpret(story, check.store)
            assert not worker.schedule() and not worker.schedule()
            assert {v.note.编号 for v in db.read(lambda c: intent.results(c, book)).items} == {1, 2}
            assert opening.Opening(story.gateway.service, check.store).publish().actual.memory == 1
