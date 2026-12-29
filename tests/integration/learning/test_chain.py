"""G15. Service integration ends at W01 approval, never at fictional adoption."""

import json

import pytest

from novel.core.rights import Receiver
from novel.learning.question import Desk, Permit, Topic
from novel.storage.sqlite import Database
from tests import test_gateway_approval as w

from .collection import collection
from .delivery import approve, compare
from .reading import study
from .replay import config, script

pytestmark = pytest.mark.offline


def inquiry(main, i):
    gw = main.gateway()
    permit = Permit(w.digest(("匿名" + str(i)).encode()), 2, 3)
    desk = Desk(
        gw, gw, lambda _: permit, Receiver("L04", "deepseek", "cn", 0, False, False), w.REVIEWER
    )
    n = i * 10
    stages = ("开书", "开卷", "重大专项", "关键章", "语体", "开书")
    topic = Topic(
        w.request(n + 1),
        "决定" + str(i),
        stages[i],
        "主笔" if i == 4 else "规划",
        "陆七",
        1,
        0,
        1,
        w.block("任务", "青石关雁栈里徒弟等师父开口。", 1),
        (w.block("本书依据", "师父瞒下了徒弟父亲的去向。", 2),),
        w.block("可变处", "先应答或先把手头的事做完。", 3),
        w.block("外查限制", "禁止外发专名。", 4),
        ("雁栈", "陆七", "青石关"),
        sample=False,
        changed=True,
        event="汇合",
        revisit=True,
    )
    question = dict(
        决定="请求范例",
        眼前写法="隔墙报了三户人名",
        关系与处境="捡到的契纸与补偿权利有关，众人催促，等人归来才确认。",
        需读范围=dict(起="发现契纸", 止="两印对上", 粒度="跨卷过程"),
        回避条件="无",
    )
    if i == 4:
        question.update(
            眼前写法="徒弟说师娘住院等着钱，别跟公司拧。",
            关系与处境="徒弟劝师父让步，师父递给他饭盒。",
            需读范围=dict(起="徒弟劝解", 止="师父避答", 粒度="场景"),
        )
    if i == 5:
        question.update(眼前写法="陆 七含糊答应。")
    main.expect("L04", "main", question, "雁栈")
    desk.open(topic, w.claim(gw, n + 1), n + 4)
    result = desk.decide(topic)
    if i == 5:
        assert result == {"决定": "直接继续"} and desk.release(topic) is None
        return
    assert result == question
    main.expect("W01", "main", {"条目": [w.ALLOW]}, "本地作品学习服务")
    desk.review(topic, w.claim(gw, n + 1), n + 5)
    raw = desk.release(topic)
    assert raw and desk.release(topic) == raw
    assert set(json.loads(raw)) == {
        "匿名请求号",
        "用途凭证",
        "预算",
        "眼前写法",
        "关系与处境",
        "需读范围",
        "回避条件",
    }
    assert all(x not in raw.decode() for x in topic.restricted)
    return topic, permit, raw


def test_case_G15_book_library_and_five_reviewed_receivers(tmp_path):
    cfg = config(tmp_path)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        main = script(db, cfg, book=True)
        inquiry(main, 5)
        assert [call[0] for call in main.calls] == [("L04", "main")]
        topics = [inquiry(main, i) for i in range(5)]
        with collection(tmp_path, main.gateway()) as books:
            assert len(books.releases) == len(topics)
            for i, (topic, permit, raw) in enumerate(topics):
                with study(tmp_path, main, books, raw, i) as samples:
                    approved = approve(main, books, samples, i, topic, permit)
                    if not i:
                        held = approved
            compare(main, books, held)
            assert {x[0] for x in main.calls} == {("L04", "main"), ("W01", "main"), ("L07", "plan")}


def test_case_G15_unsectioned_story_reaches_the_actual_writer_packet(tmp_path):
    cfg = config(tmp_path)
    with Database(tmp_path / "story.db", subject=cfg.subject, book_id="甲") as db:
        main = script(db, cfg, book=True)
        topic, permit, raw = inquiry(main, 4)
        with collection(tmp_path, main.gateway(), unsectioned=(4,)) as books:
            with study(tmp_path, main, books, raw, 4) as samples:
                (part,) = samples.outcome
                key = part.part.ref.version
                source = books.versions[key].prepared
                assert source.manifest.work_id == "末班车"
                assert source.manifest.total == 1 and source.manifest.chapters[0].title is None
                assert not source.gaps and len(source.sections) == 1
                assert [
                    (line.volume, line.chapter, line.ordinal)
                    for line in source.edition.catalog.lines
                ] == [(None, 1, i) for i in range(1, len(books.originals[key]) + 1)]
                assert part.complete and any("饭盒" in c.quote for c in part.reading.citations)
                approve(main, books, samples, 4, topic, permit)
                assert any(k[0] == "W01" and "饭盒" in text for k, text, _ in main.calls)
                assert not any(k[0] == "W04" for k, _, _ in main.calls)
