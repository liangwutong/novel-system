"""D04. Preserve distinct preferences within one sentence and never apply layout rules."""

from dataclasses import replace

import pytest

from novel.book import extract, resolve, verify
from novel.book.extract.results import Candidate
from novel.book.verify.ledger import Review
from novel.book.verify.protocol import assess
from tests import test_commission_extract as first
from tests import test_commission_resolve as second
from tests import test_commission_verify as third
from tests.test_commission_extract import source as source

pytestmark = pytest.mark.offline

BOTH = "全书最多两万字，每章不少于1800字。"


def limit(i, quote, name, *, low=None, high=None):
    raw = first.entry(i, 1, quote, "未来硬要求", "限制篇幅")
    raw["原称与内容"].update(原称=name, 内容="正文字数")
    raw["关联事项"] = [
        dict(
            首项=str(i),
            次项="未说明",
            关系="取值",
            单位="字",
            启用条件="未说明",
            下界="无界" if low is None else str(low),
            上界="无界" if high is None else str(high),
        )
    ]
    return raw


def prefer(i, quote, name, content=None, *, paragraph=1):
    raw = first.entry(i, paragraph, quote, "偏好", "预期篇幅")
    raw["原称与内容"].update(原称=name, 内容=content or quote)
    return raw


def edge(i, anchor):
    return dict(来源候选号=i, 事项序号=1, 首项=str(i), 次项="未说明", 关系="取值", 时间锚=anchor)


def evidence(request, monkeypatch, text):
    monkeypatch.setattr(first, "FIRST", text)
    _, svc, store, _ = request.getfixturevalue("source")
    return svc.db.read(lambda c: extract.read(c, svc.book, store))


def compare(rows, *entries, retry=False):
    data = extract.Extract.model_validate(
        dict(
            条目=[x for x, _ in entries],
            段落覆盖=[dict(段号=1, 条目序号=list(range(1, len(entries) + 1)))],
            待回查=[],
        )
    )
    found = extract.verify(data, rows, (1,))
    assert found is not None
    candidates = {i: Candidate(1, item, found[i]) for i, item in enumerate(data.条目, 1)}
    group = []
    replies = []
    for i, (item, anchor) in enumerate(entries, 1):
        quote = item["段号与原句"][0]["原句"]
        name = second.person(i, item["原称与内容"]["原称"], category="事项")
        record = [(name, 1, quote)]
        group.append(
            second.group(record, "关联两项要求", relations=[edge(i, anchor)])
            if anchor
            else second.group(record)
        )
        replies.append(third.line(1, i, quote))
    rules = resolve.verify(resolve.Proposal.model_validate(second.proposal(*group)), candidates)
    assert rules is not None
    current = Review(candidates, [], set(), list(rules), len(entries), 1, 1, [])
    scope = dict(ids=list(candidates), paragraphs=[1], retry=retry)
    if not entries:
        replies.append(third.line(1, "无须登记", rows[1].citation.quote, "无须登记"))
    report = verify.Comparison.model_validate(third.report(*replies))
    return assess(report, scope, current, rows), rules


def test_case_D04_two_preferences_one_sentence_and_unreported_omissions(request, monkeypatch):
    rows = evidence(request, monkeypatch, BOTH)
    book = prefer(1, BOTH, "全书", "全书最多两万字"), None
    chapter = prefer(2, BOTH, "每章", "每章不少于1800字"), None
    decision, rules = compare(rows, book, chapter)
    assert decision["approved"] == [1, 2] and not decision["missing"] and not rules
    for entries in ((), (book,)):
        assert compare(rows, *entries)[0]["missing"] == [1]
        assert compare(rows, *entries, retry=True)[0]["paused"] == [1]
    for wrong in (
        (prefer(1, BOTH, "全书", "每章不少于1800字"), None),
        (prefer(1, BOTH, "全书", "全书最多两万零一字"), None),
        (prefer(1, BOTH, "每卷", "全书最多两万字"), None),
        (limit(1, BOTH, "全书", high=20000), "全书正文"),
        (limit(1, BOTH, "全书", high=20000), "故事时间"),
    ):
        decision, _ = compare(rows, wrong, chapter, retry=True)
        assert decision["approved"] == [2] and decision["paused"] == [1]


def test_case_D04_named_volume_chapter_and_thousands(request, monkeypatch):
    text = "每卷正文上限4,500字，第二卷最多三千字，第8章至少八百字。"
    rows = evidence(request, monkeypatch, text)
    answer, rules = compare(
        rows,
        (prefer(1, text, "每卷", "每卷正文上限4,500字"), None),
        (prefer(2, text, "第二卷", "第二卷最多三千字"), None),
        (prefer(3, text, "第8章", "第8章至少八百字"), None),
    )
    assert answer["approved"] == [1, 2, 3] and not answer["missing"] and not rules


def test_case_D04_historical_scope_is_readable_but_cannot_enter_new_approval(request, monkeypatch):
    from novel.book.verify.lengths import scope

    rows = evidence(request, monkeypatch, BOTH)
    decision, rules = compare(
        rows,
        (limit(1, BOTH, "全书", high=20000), "全书正文"),
        (limit(2, BOTH, "每章", low=1800), "每章正文"),
    )
    assert [scope(r) for r in rules] == ["全书正文", "每章正文"]
    assert not scope(replace(rules[0], lhs=2))
    assert decision["repair"] == [1, 2] and not decision["approved"]


@pytest.mark.parametrize(
    ("text", "amount"), [("全书上限一万五字。", 10005), ("全书最多二千三字。", 2003)]
)
def test_case_D04_abbreviated_chinese_limit_must_not_be_guessed(request, monkeypatch, text, amount):
    rows = evidence(request, monkeypatch, text)
    wrong = limit(1, text, "全书", high=amount), "全书正文"
    for entries in ((), (wrong,)):
        decision, _ = compare(rows, *entries, retry=True)
        assert decision["paused"] == [1] and not decision["approved"]


def test_case_D04_story_count_is_not_a_body_limit(request, monkeypatch):
    from novel.book.verify.lengths import scope

    text = "沈禾誊写的书信最多两万字。"
    rows = evidence(request, monkeypatch, text)
    story = limit(1, text, "沈禾", high=20000)
    story["原称与内容"].update(动作="誊写", 内容="书信")
    decision, (rule,) = compare(rows, (story, "书信篇幅"))
    assert decision["approved"] == [1] and not decision["missing"] and scope(rule) is None
