"""D04. Story time, placement and permission are separate claims on the original."""

import pytest

from novel.book import intent, verify
from novel.book.extract.protocol import Item
from novel.book.verify.protocol import misplaced
from novel.memory.opening import Opening, disclosable, happened, planning
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import FIRST, SECOND, THIRD
from tests.test_commission_intent import claim
from tests.test_commission_resolve import group, person, proposal
from tests.test_commission_verify import line, report
from tests.test_opening_memory import item

pytestmark = pytest.mark.offline
START = "故事从沈禾第一次进城写起。"
LATER = "进城第三天，纪川递上名帖，这场必须写。"


def delivery(*, kind="前史", action="递上", day="开篇后第三日"):
    return item(
        1,
        2,
        LATER,
        "纪川",
        action,
        "名帖",
        kind=kind,
        day=day,
        public="材料1第2段" if kind == "前史" else "未说明",
    )


@pytest.fixture
def batches(mode):
    def reply(batch):
        if batch == 1:
            return dict(
                条目=[item(1, 1, START, "沈禾", "进城", "城", kind="开场", public="材料1第1段")],
                段落覆盖=[dict(段号=1, 条目序号=[1])],
                待回查=[],
            )
        record = (
            delivery()
            if mode == "time"
            else delivery(action="川递上" if mode == "name" else "递上", day="进城第三天")
        )
        return dict(
            条目=[record],
            段落覆盖=[dict(段号=2, 条目序号=[1]), dict(段号=3, 条目序号=[])],
            待回查=[],
        )

    return START + FIRST[FIRST.index("见附件") :], LATER + SECOND[SECOND.index("雨。") :], reply


@pytest.mark.parametrize("mode", ["time", "name", "meaning", "unresolved"])
def test_case_D04_opening_recheck_prevents_premature_history(mode, chain):
    # Reuse the real active two-batch tape, replacing only synthetic commission data.
    book, reopen, queue, seen = chain
    first = group([(person(1, "沈禾"), 1, START)])
    bad = group([(person(2, "纪川"), 2, LATER)])
    queue.extend(
        [
            ("I02", proposal(first, bad)),
            ("I03", dict(独读=[dict(段号=2, 必要含义="进城之后才有这场递帖。", 仍可有的读法=[])])),
            (
                "I03",
                report(
                    line(1, 1, START),
                    line(
                        2, 2, LATER, "解释过强" if mode in ("meaning", "unresolved") else "原文支持"
                    ),
                    line(3, "无须登记", THIRD, "无须登记"),
                ),
            ),
        ]
    )
    with reopen() as (db, story, worker, check):
        worker.execute(*worker.schedule())
        check.execute(*check.schedule())
        text = seen[-1][1]
        assert START in text and LATER in text and THIRD not in text
        assert "候选与归并" not in text and "材料1第2段" not in text
        check.execute(*check.schedule())
        assert "公开时点" in seen[-1][1] and "姓名" in seen[-1][1]
        assert story.gateway.committer.current().memory == 0
        (step,) = check.schedule()
        frozen = story.gateway.prepare(check.job(step)).frozen.fingerprint
    corrected = (
        delivery() if mode == "unresolved" else delivery(kind="未来硬要求", day="进城第三天")
    )
    queue.extend(
        [
            ("I01", dict(条目=[corrected], 段落覆盖=[dict(段号=2, 条目序号=[1])], 待回查=[])),
            ("I02", proposal(group([(person(3, "纪川"), 2, LATER)]))),
            ("I03", report(line(2, 3, LATER))),
        ]
    )
    with reopen() as (db, story, _, check):
        assert story.gateway.prepare(check.job(step)).frozen.fingerprint == frozen
        check.execute(step)
        assert START in seen[-1][1] and LATER in seen[-1][1] and THIRD not in seen[-1][1]
        check.execute(*check.schedule())
        check.execute(*check.schedule())
        assert START in seen[-1][1] and not check.schedule() and not queue
        outcome = db.read(lambda c: verify.results(c, book))
        service, store = story.gateway.service, check.store
        if mode == "unresolved":
            assert outcome.paused == (2,)
            with pytest.raises(ValueError, match="verification_paused"):
                Opening(service, store).publish()
            return
        assert set(outcome.approved) == {1, 3}
        note = claim(1, 2, LATER, "明确", "未来硬要求", [3], LATER)
        queue.append(
            ("I04", dict(整书意图=[note], 叙述与阅读感受=[], 可变处和待辨处=[], 可见短版=[]))
        )
        stage = intent.Intention(story.gateway, store, story.receivers, profiles=story.profiles)
        stage.execute(*stage.schedule())
        head = Opening(service, store).publish().actual
        start, record = db.read(lambda c: planning(c, head)).records
        assert (start.disclosure, start.visible_at, start.access) == ("材料1第1段", None, "规划")
        assert (record.action, record.kind, record.state) == ("递上", "要求", "待办")
        assert record not in db.read(lambda c: happened(c, head))
        assert not db.read(lambda c: disclosable(c, head))


def test_case_D04_late_disclosure_allows_flashback_and_distinct_repeated_characters():
    quote = "江来来看戏。"
    row = item(1, 1, quote, "江来", "来看", "戏", kind="前史", day="开篇前", public="第8章")
    row["适用时点或章位"]["叙述章位"] = "第8章"
    assert not misplaced(Item.model_validate(row), quote)
