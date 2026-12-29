"""A late whole-outline check can continue an unselected, spent I04 without replacing source."""

import pytest

from novel.book import verify
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_active_intent import batches as batches
from tests.test_active_intent import direction, interpret
from tests.test_active_intent import verified as verified
from tests.test_active_intent_recovery import stopped

pytestmark = pytest.mark.offline


def test_case_D04_semantic_after_length(verified):
    book, reopen, queue, seen = stopped(verified)
    with reopen() as (db, story, _, audit):
        owner = interpret(story, audit.store)
        parent = owner.prepare_recovery()
        before = db.read(lambda c: verify.results(c, book))
        rows = []
        for n in (2, 3, 4):
            item = before.approved[n].item
            a = item.原称与内容
            rows.append(
                dict(
                    候选号=n,
                    来源段号=item.段号与原句[0].段号,
                    类别=item.类别,
                    主体=a.原称,
                    动作=a.动作,
                    内容=a.内容,
                    否定=a.否定,
                    说者=a.说者,
                    性质=a.性质,
                    条件=a.条件,
                    故事时间=item.适用时点或章位.故事时间,
                    知情者=item.谁知情与何时能公开.知情者,
                    理由="保持原义",
                )
            )
        queue.extend(
            [
                (
                    "I03",
                    dict(
                        独读=[
                            dict(段号=n, 必要含义="区分起点与目标", 仍可有的读法=[])
                            for n in [1, 2, 3]
                        ]
                    ),
                ),
                ("I03", dict(逐项核对=rows, 范围=[1, 2], 结论="可发布", 待补原句=[])),
            ]
        )
        audit.semantic_review(parent=parent)
        assert not queue and "正式登记前" in seen[-1][1] and "正式登记前" not in seen[-2][1]
        assert db.read(lambda c: verify.results(c, book)).approved == before.approved
        queue.append(
            ("I03", dict(逐项核对=rows[:1], 范围=[rows[0]["来源段号"]], 结论="可发布", 待补原句=[]))
        )
        audit.reconcile([2], parent=parent)
        assert not queue and "跨段冲突复查" in seen[-1][1]
    with reopen() as (_, story, _, audit):
        audit.reconcile([2], parent=parent)
        from novel.core.material.model import MaterialError

        with pytest.raises(MaterialError, match="wrong_recovery"):
            audit.reconcile([3], parent=parent)
        with pytest.raises(MaterialError, match="wrong_recovery"):
            audit.reconcile([3], parent=parent, from_source=True)
        from novel.book.verify import semantic
        from novel.memory.opening.model import classify

        item = before.approved[2].item
        mixed = semantic.Judgment(
            **(
                rows[0]
                | dict(主体="甲、乙", 动作="离开，追上", 类别="前史", 性质="叙述", 知情者="甲")
            )
        )
        projection = semantic.updated(item, mixed)
        assert classify(projection) == ("未决", "待证")
        assert projection.原称与内容.内容 == item.段号与原句[0].原句
        future = semantic.updated(item, mixed.model_copy(update={"类别": "未来硬要求"}))
        assert classify(future) == ("要求", "待办")
        assert future.谁知情与何时能公开.知情者 == "未说明"
        revised = dict(rows[0], 内容="独立重读原文")
        queue.append(
            (
                "I03",
                dict(逐项核对=[revised], 范围=[rows[0]["来源段号"]], 结论="可发布", 待补原句=[]),
            )
        )
        audit.reconcile([2], parent=parent, from_source=True)
        assert not queue and "独立重建" in seen[-1][1] and "原称与内容" not in seen[-1][1]
        audit.reconcile([2], parent=parent, from_source=True)
        assert audit._read()[0].candidates[2].item.原称与内容.内容 == "独立重读原文"
    with reopen() as (_, story, _, audit):
        owner = interpret(story, audit.store)
        assert owner.recover_main() == 1
        queue.append(("I04", direction()))
        owner.execute(1)
        assert not queue
