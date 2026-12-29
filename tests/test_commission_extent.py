"""D04. Original scale preferences survive the real pipeline, including a hard-reply retry."""

import pytest

from tests.test_length_verification import compare, evidence, limit, prefer
from tests.test_length_verification import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "text,name",
    [
        ("全文严格不得超过一万字。", "全文"),
        ("全文8000至12000字", "全文"),
        ("全文正文8,000字至12,000字。", "全文"),
        ("不超过5万字", "全书"),
        ("约一万字。", "全书"),
        ("3万字。", "全书"),
        ("全文十至二十万字。", "全文"),
        ("创作一篇8000字的短篇", "全书"),
        ("创作一部5万字的中篇", "全书"),
        ("创作一部100万字的长篇", "全书"),
        ("每章约3000字", "每章"),
        ("一个场景预计800字", "一个场景"),
    ],
)
def test_case_D04_extent_is_a_preference_even_under_stern_language(
    request, monkeypatch, text, name
):
    rows = evidence(request, monkeypatch, text)
    decision, rules = compare(rows, (prefer(1, text, name), None))
    assert decision["approved"] == [1] and not decision["missing"] and not rules
    assert compare(rows)[0]["missing"] == [1]
    bad = limit(1, text, name, high=10000)
    refused, _ = compare(rows, (bad, "全书正文"), retry=True)
    assert refused["paused"] == [1] and not refused["approved"]


@pytest.mark.parametrize(
    "text",
    (
        "每章的信件不超过5万字。",
        "沈禾写的状纸，全文8000至12000字。",
        "沈禾说：“全文严格不得超过一万字。”",
        "全书上限未定。",
    ),
)
def test_case_D04_story_and_unknown_count_cannot_create_an_extent(request, monkeypatch, text):
    rows = evidence(request, monkeypatch, text)
    assert not compare(rows)[0]["missing"]
    for claim in (
        (limit(1, text, "全书", high=10000), "全书正文"),
        (prefer(1, text, "全书", "全书一万字"), None),
    ):
        refused, _ = compare(rows, claim, retry=True)
        assert refused["paused"] == [1] and not refused["approved"]


@pytest.mark.parametrize("wrong", [False, True])
def test_case_D04_extent_independent_replay_and_original_only_correction(
    request, monkeypatch, wrong
):
    from novel.book import extract, resolve, verify
    from tests import test_commission_extract as first
    from tests import test_commission_resolve as second
    from tests import test_commission_verify as third
    from tests.integration.learning.replay import Script
    from tests.test_length_verification import edge

    quote, soft = "全文严格不得超过一万字。", "全文8000至12000字"
    monkeypatch.setattr(first, "FIRST", quote)
    monkeypatch.setattr(first, "SECOND", soft)
    cfg, service, store, _ = request.getfixturevalue("source")
    script = Script(cfg, service)
    right = prefer(1, quote, "全文")
    target = prefer(2, soft, "全文", paragraph=2)
    script.expect(
        "I01",
        "main",
        dict(
            条目=[limit(1, quote, "全文", high=10000) if wrong else right, target],
            段落覆盖=[dict(段号=i, 条目序号=[i] if i < 3 else []) for i in (1, 2, 3)],
            待回查=[],
        ),
        quote,
        soft,
        "预期篇幅",
    )

    def record(i, n, t):
        return [(second.person(i, "全文", category="事项"), n, t)]

    old = second.group(record(1, 1, quote), "关联两项要求", relations=[edge(1, "全书正文")])
    script.expect(
        "I02",
        "main",
        second.proposal(
            old if wrong else second.group(record(1, 1, quote)), second.group(record(2, 2, soft))
        ),
        "篇幅偏好",
        quote,
        soft,
    )
    script.expect(
        "I03",
        "independent",
        dict(独读=[dict(段号=1, 必要含义="全书一万字以内的篇幅期待", 仍可有的读法=[])]),
        quote,
        "偏好",
    )
    script.expect(
        "I03",
        "compare",
        third.report(
            third.line(1, 1, quote),
            third.line(2, 2, soft),
            third.line(3, "无须登记", first.THIRD, "无须登记"),
        ),
        quote,
        soft,
        "全书一万字以内的篇幅期待",
        "偏好",
    )
    if wrong:
        script.expect(
            "I01",
            "main",
            dict(条目=[right], 段落覆盖=[dict(段号=1, 条目序号=[1])], 待回查=[]),
            quote,
            "预期篇幅",
        )
        script.expect(
            "I02", "main", second.proposal(second.group(record(3, 1, quote))), quote, "篇幅偏好"
        )
        script.expect("I03", "compare", third.report(third.line(1, 3, quote)), quote, "偏好")
    gateway = script.gateway()
    for op in (
        extract.Extraction(gateway, store, first.WHO),
        resolve.Resolution(gateway, store, second.TARGET),
        verify.Verification(gateway, store, third.ROLES),
    ):
        while steps := op.schedule():
            op.execute(steps[0])
    checked = service.db.read(lambda c: verify.results(c, service.book))
    assert not script.queue and checked.publishable and not checked.conditions
    assert set(checked.approved) == ({2, 3} if wrong else {1, 2})
    assert all(c.item.类别 == "偏好" and not c.item.关联事项 for c in checked.approved.values())
    assert checked.approved[2].item.原称与内容.内容 == soft
    assert checked.approved[3 if wrong else 1].item.段号与原句[0].原句 == quote


def test_case_D04_narrative_deadline_remains_hard_beside_a_scale(request, monkeypatch):
    text = "全书不得超过一万字，沈禾最迟在第8章取回签条。"
    rows = evidence(request, monkeypatch, text)
    deadline = limit(2, text, "沈禾", high=8)
    deadline["原称与内容"].update(动作="取回签条", 内容="签条")
    deadline["关联事项"][0].update(单位="章")
    decision, (rule,) = compare(
        rows, (prefer(1, text, "全书", "全书不得超过一万字"), None), (deadline, "叙述章位")
    )
    assert decision["approved"] == [1, 2] and not decision["missing"]
    assert (rule.unit, rule.high, rule.owner) == ("章", 8, 2)
    deadline["关联事项"][0].update(上界="9")
    assert compare(
        rows, (prefer(1, text, "全书", "全书不得超过一万字"), None), (deadline, "叙述章位")
    )[0]["repair"] == [2]


def test_case_D04_loose_language_does_not_authorize_a_hard_claim(request, monkeypatch):
    text = "全文务必控制在八千到一万字之间。"
    rows = evidence(request, monkeypatch, text)
    raw = prefer(1, text, "全文")
    ok, _ = compare(rows, (raw, None))
    assert ok["approved"] == [1] and not ok["missing"]
    raw.update(类别="未来硬要求")
    raw["原称与内容"].update(动作="控制在")
    assert compare(rows, (raw, None))[0]["repair"] == [1]
