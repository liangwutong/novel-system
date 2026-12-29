"""Read author-stated work scale only from verified, book-wide preferences."""

from types import SimpleNamespace

import pytest

from novel.planning import scale
from tests import test_commission_extract as first
from tests.test_commission_extract import source as source
from tests.test_commission_resolve import person
from tests.test_length_verification import prefer
from tests.test_opening_memory import commission, item

pytestmark = pytest.mark.offline


def test_case_D04_book_scale_appears_only_after_verified_opening(request, monkeypatch):
    from novel.book import extract
    from novel.memory.opening import Opening

    text = "一万字左右短篇。"
    entries = [
        item(1, 1, "沈禾守在渡口。", "沈禾", "驻守", "渡口", day="开篇前"),
        prefer(2, text, "全书"),
        item(1, 2, "沈禾须亲手将原账册交给许川。", "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    profiles = [
        person(1, "沈禾"),
        person(2, "全书", category="事项"),
        person(3, "沈禾", category="事项"),
    ]
    reference = first.reference

    def scoped(api, service, store, batch):
        if batch != 1:
            return reference(api, service, store, batch)
        rows = service.db.read(lambda c: extract.read(c, service.book, store))
        _, blocks = extract.pack(rows, (1,), service.book)
        with monkeypatch.context() as patch:
            patch.setattr(first, "INFO", blocks[0].text)
            return reference(api, service, store, batch)

    monkeypatch.setattr(first, "reference", scoped)
    svc, store = commission(request, monkeypatch, entries, profiles, "保持不同")
    before = svc.db.read(lambda c: scale.read_spec(c, svc.book))
    assert not before.get("form") and before["target_chars"] is None
    Opening(svc, store).publish()
    after = svc.db.read(lambda c: scale.read_spec(c, svc.book))
    assert after["form"] == "短篇" and after["target_chars"] == 10000
    assert after["choices"] == {"form": "memory", "target_chars": "memory"}
    assert "短篇，全篇预期约10000字" in scale.scene_context(after, None, 1, 1, 1, 1, False)
    assert "10000" not in scale.guidance(after, stage="学习")
    assert "沈禾" not in str(after) and "原账册" not in str(after)


def record(text, **kwargs):
    return SimpleNamespace(
        **(
            dict(
                kind="偏好",
                state="参考",
                action="预期篇幅",
                name="全书",
                content=text,
                nature="要求",
                negative="否",
                activation="未说明",
                replaced_by=None,
            )
            | kwargs
        )
    )


def test_case_D04_preserve_submitted_values_override_only_known_config_and_never_guess():
    memo = SimpleNamespace(records=(record("一万字左右短篇"),))
    for origins in ({"target_chars": "submit"}, {}):
        original = dict(form="中篇", target_chars=52000, choices=origins)
        assert scale.from_memory(original, memo) == original
    spec = dict(target_chars=52000, choices={"target_chars": "config"})
    inferred = scale.from_memory(spec, memo)
    assert inferred["form"] == "短篇" and inferred["target_chars"] == 10000
    assert spec == dict(target_chars=52000, choices={"target_chars": "config"})
    assert scale.from_memory(inferred, memo) == inferred
    memo.records += (record("十万字中篇"),)
    assert scale.from_memory({}, memo) == {}
    memo.records = (record("3万字"), record("三万字。"))
    assert scale.from_memory({}, memo) == dict(
        target_chars=30000, choices={"target_chars": "memory"}
    )


def test_case_D04_keep_only_the_whole_book_phrase_without_a_quota_or_private_text():
    rows = (
        record("每章1800字", name="每章"),
        record("全文10万字", state="已替代", replaced_by=3),
        record("一万字", activation="若能交稿"),
        record("一万字短篇", nature="例子"),
        record("三万字", state="待证"),
        record("抄三万字", action="抄"),
        record("六万字。终章才知沈禾的秘密。"),
        record("第2卷三万字"),
    )
    assert scale.from_memory({}, SimpleNamespace(records=rows)) == {}
    for phrase in ("8000至12000字", "不超过5万字", "一万五字"):
        memo = SimpleNamespace(records=(*rows, record("全文" + phrase, name="全文")))
        result = scale.from_memory(dict(target_chars=None), memo)
        assert result["target_chars"] is None and result["scale_hint"] == phrase
        assert result["choices"] == {"scale_hint": "memory"}
        text = scale.guidance(result, stage="主笔", layout=SimpleNamespace(target=99999))
        assert phrase in text and "99999" not in text and "沈禾" not in text
        assert phrase not in scale.guidance(result, stage="学习")
