"""Preserve quoted scale preferences. Numeric conversion remains for unrelated conditions and historical reads."""

import re
import unicodedata

FREE = ("无", "无条件", "未说明")
_NUMERAL = r"[0-9零〇一二三四五六七八九十百千万亿两]+"
_NAME = rf"(?:全书|全文|每章|每卷|第{_NUMERAL}[章卷])"
_SCOPE = rf"(?:{_NAME}|每场|每个场景|一个场景|每场景|场景)"
_AMOUNT = rf"{_NUMERAL}(?:,[0-9]{{3}})*(?:\.[0-9]+[万亿]?)?"
_EXTENT = re.compile(
    rf"(?:请)?(?:创作|写作|写)?(?:一篇|一部)?({_SCOPE})?(?:正文)?(?:字数|篇幅)?"
    r"(?:严格)?(?P<limit>预计|预期|约|大约|至少|最多|最少|至多|上限|下限|不超过|不得超过|不得少于|不少于|不低于|必须)?[为是:]?"
    rf"(?P<amount>{_AMOUNT})(?P<range>字?(?:至|到|[-~—]){_AMOUNT})?字(?P<suffix>左右|上下|以内|以上|以下)?"
    r"的?(?P<form>短篇|中篇|长篇|超长篇)?(?:小说)?"
)


def _number(word):
    word = word.replace(",", "").translate(
        str.maketrans("零〇一二两三四五六七八九", "001223456789")
    )
    if word.isdecimal():
        return int(word) if len(word) <= 19 else -1
    # Consume the whole phrase. Never accept 一 from 一百, or a decimal's integer prefix.
    if len(word) > 24:
        return -1
    for unit, base in (("亿", 100000000), ("万", 10000), ("千", 1000), ("百", 100), ("十", 10)):
        if unit in word:
            if word.count(unit) != 1:
                return -1
            prefix, suffix = word.split(unit)
            left = _number(prefix or "1")
            right = _number(suffix or "0")
            return left * base + right if left > 0 and 0 <= right < base else -1
    return -1


def _exact(word):
    # A trailing digit after a hundreds-or-larger unit can elide its place.
    if re.search("[百千万亿][一二三四五六七八九两1-9]$", word):
        return None
    value = _number(word)
    return value if 0 <= value < 2**63 else None


def _anchor(name):
    name = name.removesuffix("正文")
    if name == "全文":
        return "全书正文"
    if name in ("全书", "每章", "每卷"):
        return name + "正文"
    if re.fullmatch(_NAME, name):
        n = _exact(name[1:-1])
        if n:
            return f"第{n}{name[-1]}正文"


def scope(rule):
    """Recognize a historic I02 condition when reading earlier records only."""
    if (
        rule.unit == "字"
        and rule.relation == "取值"
        and rule.owner == rule.lhs
        and rule.rhs is None
        and rule.activation in FREE
        and not rule.pending
        and (rule.low is not None or rule.high is not None)
        and min(rule.low or 0, rule.high or 0) >= 0
        and rule.anchor == _anchor(rule.anchor)
    ):
        return rule.anchor


def _clean(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).strip("。!?;")


def declared(text):
    """Only self-contained declarations can prove an omission. Do not detach a story object."""
    found = set()
    for sentence in re.split("[。!?;]", _clean(text)):
        for clause in re.split(r"(?<=字)[,、]", sentence):
            m = _EXTENT.fullmatch(clause)
            if not m:
                break
            found.add((m[1] or "全书", clause))
    return found


def concerns_extent(item, text):
    body = item.原称与内容
    if body.动作 in ("预期篇幅", "限制篇幅", "限字"):
        return True
    if re.fullmatch(_SCOPE, _clean(body.原称).removesuffix("正文")):
        return any(r.单位 == "字" for r in item.关联事项) or bool(
            re.search(r"[0-9零〇一二三四五六七八九十百千万亿两]字|篇幅|字数", _clean(text))
        )
    return False


def claim(item, text):
    """A known scope and its exact wording must belong to the same quoted clause."""
    body = item.原称与内容
    name, content = _clean(body.原称).removesuffix("正文"), _clean(body.内容)
    for label, clause in declared(text):
        if label == name and content in (clause, clause.removeprefix(label)):
            return label, clause


def whole_preference(name, content):
    """Project only the approved scale vocabulary, never a paragraph or a midpoint."""
    name = _clean(name).removesuffix("正文")
    if name not in ("全书", "全文"):
        return None, None
    text = _clean(content)
    m = _EXTENT.fullmatch(text)
    if not m:
        form = re.fullmatch(r"(短篇|中篇|长篇|超长篇)(?:小说)?", text)
        return (form[1] if form else None), None
    if m[1] not in (name, None):
        return None, None
    if (
        not m["range"]
        and m["limit"] in (None, "预计", "预期", "约", "大约", "必须")
        and m["suffix"] in (None, "左右", "上下")
    ):
        n = _exact(m["amount"])
        if n:
            return m["form"], n
    phrase = (m["limit"] or "") + m["amount"] + (m["range"] or "") + "字" + (m["suffix"] or "")
    return m["form"], phrase
