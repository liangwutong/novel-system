"""D04. An objection first raised on recheck gets one source-bound correction."""

import json

import pytest

from novel.book import verify
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import NEGATIVE, SECOND, THIRD, answer, entry
from tests.test_commission_resolve import group, person, proposal
from tests.test_commission_verify import independent, line, report

pytestmark = pytest.mark.offline
OPEN = "故事从沈禾进城写起。"
VOW = "沈禾早年答应，若平安便报信。"
LETTER = "进城次日，沈禾必须交出密信。"


def filing(*items):
    ids = [v["局部序号"] for v in items]
    return dict(条目=list(items), 段落覆盖=[dict(段号=1, 条目序号=ids)], 待回查=[])


def vow():
    fact = entry(1, 1, VOW, "前史", "答应")
    fact["原称与内容"].update(性质="叙述", 条件="若平安", 内容="报信")
    return fact


@pytest.fixture
def batches(end):
    def reply(batch):
        if batch != 1:
            return answer(batch)
        first = vow()
        first["关联事项"].append(
            dict(
                首项="平安",
                次项="报信",
                关系="先于",
                下界="无界",
                上界="无界",
                单位="未说明",
                启用条件="未说明",
            )
        )
        if end in ("settled_link", "unclear_link"):
            first = vow()
        second = entry(2, 1, LETTER, "前史", "交出")
        second["原称与内容"].update(性质="叙述", 内容="交给县令的密信")
        start = entry(3, 1, OPEN, "开场", "进城")
        if end == "multiple":
            start["原称与内容"]["内容"] = "夜里进城"
        return filing(first, second, start)

    return OPEN + VOW + LETTER + "见附件1第1段。" + "阴。" * 9, SECOND, reply


def distinct(*pairs):
    return group([(person(i, "沈禾"), 2 if q == NEGATIVE else 1, q) for i, q in pairs])


@pytest.mark.parametrize(
    "end",
    [
        "release",
        "multiple",
        "still_unbound",
        "future_as_history",
        "requested",
        "new",
        "new_pending",
    ],
)
def test_case_D04_unexamined_timing_and_recipient_get_one_late_review(chain, end):
    book, reopen, queue, seen = chain
    original = proposal(distinct((2, LETTER), (3, OPEN)))
    original["未处理编号"] = [1]
    reading = independent()
    reading["独读"].append(dict(段号=1, 必要含义="开场进城，次日交信。", 仍可有的读法=[]))
    concern = line(1, 2, LETTER, "解释过强")
    concern["理由"] = "原话没有明示收信人，交信在开篇之后。"
    opening = line(1, 3, OPEN)
    if end == "multiple":
        opening.update(判定="解释过强", 理由="没有指定昼夜。")
    queue.extend(
        [
            ("I02", original),
            ("I02", proposal(distinct((4, NEGATIVE)))),
            ("I03", reading),
            (
                "I03",
                report(
                    line(1, 1, VOW),
                    line(1, 2, LETTER),
                    line(1, 3, OPEN),
                    line(2, 4, NEGATIVE),
                    line(3, "无须登记", THIRD, "无须登记"),
                    conclusion="需局部重提",
                ),
            ),
            ("I02", dict(proposal(), 未处理编号=[1])),
            ("I03", report(line(1, 1, VOW), concern, opening, conclusion="需局部重提")),
        ]
    )
    if end == "requested":
        queue[-1][1]["待补原句"] = [1]
    with reopen() as (db, story, worker, audit):
        for part in worker.schedule():
            worker.execute(part)
        while queue:
            audit.execute(*audit.schedule())
        previous = db.read(lambda c: verify.results(c, book))
        assert previous.paused == (1,)
        if end == "multiple":
            # Another comparison must not replace the evidence for the deferred objection.
            queue.extend([("I03", independent()), ("I03", report(line(2, 4, NEGATIVE)))])
            audit.execute(*audit.reopen((2,), "e" * 64))
            audit.execute(*audit.schedule())
        (step,) = audit.schedule()
        assert json.loads(audit._lookup(step)["scope"])["replace"] == [1, 2]
        frozen = story.gateway.prepare(audit.job(step)).frozen.fingerprint
    future = entry(2, 1, LETTER, "未来硬要求", "交出")
    future["原称与内容"]["内容"] = "密信"
    future["适用时点或章位"]["故事时间"] = "开篇后次日"
    if end == "future_as_history":
        future["类别"] = "前史"
    links = proposal(distinct((5, VOW), (6, LETTER)))
    if end == "still_unbound":
        links = dict(proposal(distinct((6, LETTER))), 未处理编号=[5])
    queue.append(("I01", filing(vow(), future)))
    if end == "multiple":
        queue.append(("I01", filing(entry(1, 1, OPEN, "开场", "进城"))))
        links = proposal(distinct((5, VOW), (6, LETTER), (7, OPEN)))
    queue.append(("I02", links))
    with reopen() as (db, story, _, audit):
        assert story.gateway.prepare(audit.job(step)).frozen.fingerprint == frozen
        audit.execute(step)
        assert all(w in seen[-1][1] for w in ("先于", "开篇", "收信人"))
        if end == "multiple":
            audit.execute(*audit.schedule())
            assert "没有指定昼夜" in seen[-1][1]
        audit.execute(*audit.schedule())
        state, _ = audit._read()
        assert state.paused == {1}
        assert state.unresolved == ({1, 2, 3} if end == "multiple" else {1, 2})
        (step,) = audit.schedule()
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
    with reopen() as (db, _, _, audit):
        state, inputs = audit._read()
        scope = json.loads(audit._lookup(step)["scope"])
        claims = [line(1, 5, VOW), line(1, 6, LETTER)]
        partial = verify.Comparison.model_validate(report(*claims))
        assert verify._check(scope, state, inputs.rows, partial) is None
        start = 7 if end == "multiple" else 3
        if end in ("new", "new_pending"):
            queue.append(
                ("I03", report(*claims, line(1, start, OPEN, "解释过强"), conclusion="需局部重提"))
            )
            audit.execute(step)
            state, _ = audit._read()
            assert state.paused == {1} and state.unresolved == {1, 2, 3}
            (next_step,) = audit.schedule()
            assert json.loads(audit._lookup(next_step)["scope"])["replace"] == [3]
            queue.extend(
                [
                    ("I01", filing(entry(1, 1, OPEN, "开场", "进城"))),
                    ("I02", proposal(distinct((7, OPEN)))),
                ]
            )
            audit.execute(next_step)
            audit.execute(*audit.schedule())
            assert audit._read()[0].unresolved == {1, 2, 3}
            (step,) = audit.schedule()
            start = 7
        if end == "new_pending":
            queue.append(
                ("I03", report(*claims, line(1, start, OPEN, "解释过强"), conclusion="需局部重提"))
            )
        else:
            queue.append(("I03", report(*claims, line(1, start, OPEN))))
        audit.execute(step)
        assert not queue and not audit.schedule()
        result = db.read(lambda c: verify.results(c, book))
        assert result.receipts[: len(previous.receipts)] == previous.receipts
        assert result.checks[:2] == previous.checks
        if end in ("release", "multiple", "requested", "new"):
            assert result.publishable and set(result.approved) == {start, 4, 5, 6}
            assert not result.unresolved and not audit._read()[0].unresolved
            assert result.approved[6].item.类别 == "未来硬要求"
        else:
            assert result.paused == (1,) and {1, 2} <= audit._read()[0].unresolved
    with reopen() as (_, _, _, audit):
        assert not audit.schedule()


def test_case_D04_recheck_event_names_need_source_and_correct_direction():
    from novel.book import resolve
    from novel.book.extract.protocol import Relation
    from novel.book.resolve.materials import directory_entry
    from tests.test_commission_resolve import sample

    records = [(person(1, "柳三"), 1, "柳三点燃灯笼。"), (person(2, "陈立"), 1, "次日陈立回城。")]
    batch = sample(records, ["点燃", "回城"])
    event = Relation.model_validate(
        dict(
            首项="柳三点燃灯笼",
            次项="陈立回城",
            关系="先于",
            下界="未说明",
            上界="未说明",
            单位="未说明",
            启用条件="次日",
        )
    )
    item = batch[1].item
    from dataclasses import replace

    item = item.model_copy(
        update=dict(
            原称与内容=item.原称与内容.model_copy(update=dict(内容="灯笼")), 关联事项=[event]
        )
    )
    batch[1] = replace(batch[1], item=item)
    old = directory_entry(1, 1, event, batch)
    new = directory_entry(1, 1, event, batch, event_labels=True)
    assert old["首项可选"] == old["次项可选"] == []
    assert (new["首项可选"], new["次项可选"]) == ([1], [2])
    link = dict(来源候选号=1, 事项序号=1, 首项="1", 次项="2", 关系="先于", 时间锚="故事时间")

    def resolve_order():
        row = proposal(group(records, "关联两项要求", relations=[link]))
        return resolve.verify(resolve.Proposal.model_validate(row), batch)

    (rule,) = resolve_order()
    assert (rule.lhs, rule.rhs) == (1, 2) and not rule.pending
    link.update(首项="2", 次项="1")
    assert resolve_order() is None
    link.update(首项="1", 次项="2")
    quote = item.段号与原句[0].model_copy(update=dict(原句="柳三未曾点燃灯笼。"))
    batch[1] = replace(batch[1], item=item.model_copy(update=dict(段号与原句=[quote])))
    assert not directory_entry(1, 1, event, batch, event_labels=True)["首项可选"]


@pytest.mark.parametrize("end", ["settled_link", "unclear_link"])
def test_case_D04_reopen_only_the_unresolved_reference_after_extraction(chain, end):
    book, reopen, queue, seen = chain
    reading = independent()
    reading["独读"].append(dict(段号=1, 必要含义="开场进城，次日交信。", 仍可有的读法=[]))
    future = entry(1, 1, LETTER, "未来硬要求", "交出")
    future["原称与内容"]["内容"] = "密信"
    future["适用时点或章位"]["故事时间"] = "开篇后次日"

    def verdict():
        return report(line(1, 1, VOW), line(1, 5, LETTER), line(1, 3, OPEN))

    queue.extend(
        [
            ("I02", proposal(distinct((1, VOW), (2, LETTER), (3, OPEN)))),
            ("I02", proposal(distinct((4, NEGATIVE)))),
            ("I03", independent()),
            (
                "I03",
                report(
                    line(1, 1, VOW),
                    line(1, 2, LETTER, "解释过强"),
                    line(1, 3, OPEN),
                    line(2, 4, NEGATIVE),
                    line(3, "无须登记", THIRD, "无须登记"),
                    conclusion="需局部重提",
                ),
            ),
            ("I01", filing(future)),
            ("I02", dict(proposal(), 未处理编号=[5])),
            ("I03", dict(独读=reading["独读"][-1:])),
            ("I03", verdict()),
        ]
    )
    with reopen() as (db, story, worker, audit):
        for p in worker.schedule():
            worker.execute(p)
        while queue:
            audit.execute(*audit.schedule())
        hold = db.read(lambda c: verify.results(c, book))
        assert not hold.publishable
        (step,) = audit.schedule()
        pending = json.loads(audit._lookup(step)["scope"])
        assert pending["mode"] == "I02" and pending["ids"] == [5] and pending["expand_context"]
    with reopen() as (db, story, worker, audit):
        decided = end == "settled_link"
        answer = proposal(distinct((5, LETTER))) if decided else dict(proposal(), 未处理编号=[5])
        queue.extend([("I02", answer), ("I03", verdict())])
        audit.execute(step)
        assert "邻段不新增候选" in seen[-1][1]
        assert audit._read()[0].paused == {1}
        audit.execute(*audit.schedule())
        assert not audit.schedule() and not queue
        result = db.read(lambda c: verify.results(c, book))
        assert result.publishable == decided
        assert (5 in result.approved) == decided
        assert result.receipts[: len(hold.receipts)] == hold.receipts
