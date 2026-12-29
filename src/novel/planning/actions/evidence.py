"""Compare numbered referents without changing a single character of the source."""

import re

from novel.book.verify.lengths import _exact

from .terms import delegated, occasion_allowed, personal, public, visual

_NUMBER = re.compile(
    r"[0-9０-９零〇一二三四五六七八九十百千万亿两]+(?=号|艘|册|枚|次|条|份|张|人|日|年|月|层|章|卷)"
)


def _value(match):
    raw = match[0]
    if len(raw) > 1 and raw[0] in "0０零〇":
        return raw
    n = _exact(raw)
    return str(n) if n is not None else raw


def _canonical(label):
    # Only normalize diagnosed, unambiguous surface differences in an extracted
    # result, never the prose or the action itself. Qualifiers stay intact.
    text = _NUMBER.sub(_value, label).replace("已经", "已")
    if text.endswith("已抵岸"):
        return text.removesuffix("已抵岸") + "已靠岸"
    return text


def at_site(item, result):
    field = {
        "行动": "地点",
        "能力": "环境",
        "物件": "存放处",
        "关系": "场合",
        "称谓": "场合",
        "规则": "地点",
    }.get(item.种类)
    return not field or occasion_allowed(result.场合, getattr(item.附项, field))


def witnessed(row, name, observation, *, sight):
    """Require an attributable observation on this change, never a phrase from a plan."""
    if not observation or name in ("", "未说明", "待证", "无") or observation == name:
        return False
    quotes = [q.quote for q in row.citations]
    if sum(t.count(observation) for t in quotes) != 1:
        return False
    clause = next(t for t in quotes if observation in t)
    if name not in clause:
        return False
    # Test the whole surrounding clause. A model can select the positive tail of a denial.
    left, _, right = clause.partition(observation)
    part = re.split("[。！？；]", left)[-1] + observation + re.split("[。！？；]", right)[0]
    if name not in part or re.search("听说|传言|转述|听闻|未见|没见", part):
        return False
    if sight:
        # Keep perception tied to the named speaker's own clause, not a
        # sight verb belonging to a different person later in the sentence.
        focus = re.split("[，,：:]", part.partition(name)[2], maxsplit=1)[0]
        if re.search("未|没有|没|不曾|无法|听人", focus):
            return False
        return bool(re.search("亲眼|亲见|目睹|看见|看到|眼看|眼见|目送|目光|眼前|盯着|注视", focus))
    return True


def present(row, rule):
    """An explicit public result may be shown by the audience's reactions."""
    if not (public(rule) or visual(rule)):
        return True
    others = [o for o in row.item.感知者 if o.原称 != row.item.主体]
    if visual(rule) and not any(witnessed(row, o.原称, o.所见所闻, sight=True) for o in others):
        return False
    if not public(rule):
        return True
    if any(public(q.quote) for q in row.citations) and not any(
        "私下" in q.quote for q in row.citations
    ):
        return True
    audience = {o.原称 for o in others if witnessed(row, o.原称, o.所见所闻, sight=False)}
    return len(audience) > 1 or any(
        re.search("众|人群|全场|诸|们$|的人$", name) for name in audience
    )


HANDOFF = ("交给", "交付", "交出", "归还")


def proxy(row):
    return any(delegated(q.quote) for q in row.citations)


def supports(row, result, rule):
    """A received asset still needs E02 credit. This only checks occurrence and circumstances."""
    item = row.item
    if not present(row, rule):
        return False
    if result.动作 in HANDOFF:
        return (
            item.种类 == "物件"
            and item.后态 == "已接收"
            and at_site(item, result)
            and not (personal(rule) and proxy(row))
        )
    return identified(item, result)


def same_result(actual, wanted):
    return actual == wanted or _canonical(actual) == _canonical(wanted)


def _positive(item):
    return (
        item.附项.结果 not in ("待证", "未说明", "无", "")
        and item.后态 not in ("待证", "未说明", "在途", "明确否定")
        and not item.后态.removeprefix(getattr(item, "对象", "")).startswith(
            (
                "未",
                "尚未",
                "仍未",
                "还未",
                "没",
                "拟",
                "打算",
                "准备",
                "声称",
                "不曾",
                "无法",
                "尚在",
            )
        )
    )


def affirmed(item):
    return item.种类 == "行动" and _positive(item)


def identified(item, result, *, explicit=False):
    """A change ID locates an occurrence. It cannot turn news into the reported event."""
    verb, expected = result.动作, result.完成标准
    if expected in ("", "待证", "未说明", "无"):
        return False
    detail = item.附项
    if not at_site(item, result):
        return False
    if item.种类 == "行动":
        return affirmed(item) and detail.动作 == verb and same_result(detail.结果, expected)
    if item.后态 in ("待证", "未说明", "无", "明确否定"):
        return False
    # These actions concern a speech act or a change of knowledge in its own right.
    # Their proposition is not the completion of a physical act mentioned inside it.
    if item.种类 == "知情":
        attitudes = {
            "听闻": {"听闻", "存疑", "认定"},
            "知情": {"认定"},
            "获知": {"认定"},
            "存疑": {"存疑"},
            "否认": {"否认"},
        }
        if detail.态度 not in attitudes.get(verb, ()):
            return False
    elif item.种类 == "言语":
        if verb not in ("言语", "告知", "声明", "表达", "表态", "承认"):
            return False
    elif item.种类 == "约定":
        if verb != detail.性质 or detail.进展 in ("待证", "撤销", "未成立"):
            return False
    elif item.种类 == "能力":
        if verb != detail.阶段 or not same_result(detail.结果, expected):
            return False
        if detail.阶段 != "失效" and not _positive(item):
            return False
        return True
    elif item.种类 != verb:
        return False
    return same_result(item.后态, expected)
