"""Resource evidence. A model-supplied number or transfer label is not a receipt."""

import re
from dataclasses import dataclass

from novel.book.verify.lengths import _exact
from novel.core.material import Citation, Span

_UNKNOWN = ("", "无", "未说明", "未明", "待证", "未知")
_DIGITS = r"[零〇一二三四五六七八九十百千万亿两0-9]+"
# Transaction names are permitted in 适用范围. The verb and ID still need evidence.
_BALANCE = ("实存", "账面", "报称")
_CREDIT = ("借入", "新增", "接收")
_DEBIT = ("支出", "发出", "损耗", "实支")
_RESERVE = ("预留", "释放")
_VERBS = _BALANCE + _CREDIT + _DEBIT + _RESERVE
_UNCERTAIN = re.compile(
    "据说|听说|有人说|谎称|报称|传闻|账面|将要|打算|准备|尚未|未曾|并未|不曾|没有|约定|承诺|假如|如果|计划|拟于|答应"
)


@dataclass(frozen=True, slots=True)
class Account:
    owner: int | None
    resource: str
    batch: str
    site: str
    unit: str


@dataclass(frozen=True, repr=False)
class Entry:
    event: int
    day: int | None
    account: Account
    kind: str
    link: str
    amount: int | None
    before: int | None
    after: int | None
    citations: tuple[Citation, ...]
    keeper: int | None = None
    detail: int = 1
    conversion: str = ""
    issue: str = ""


def _number(raw, unit):
    text = raw.removesuffix(unit)
    if not re.fullmatch(r"[+-]?" + _DIGITS, text):
        return None
    n = _exact(text.lstrip("+-"))
    return -n if n and text.startswith("-") else n


def _role(e, name):
    ids = {p.entity for p in e.parties if p.role == name}
    return ids.pop() if len(ids) == 1 else None


def _kind(scope, text):
    name, _, ref = scope.replace("：", ":").partition(":")
    if name not in _VERBS:
        found = [word for word in _VERBS if word in text]
        if len(found) != 1:
            return "", ""
        name = found[0]
        if name in ("发出", "接收", "预留", "实支", "释放"):
            ref = scope
    return name, ref


def _quantities(text, unit):
    # Do not extract the fractional part, the tail of a number or an approximate count.
    for m in re.finditer(
        r"(?<![约近半.．点余第])(" + _DIGITS + r")" + re.escape(unit) + r"(?!半|多|左右|上下)", text
    ):
        if m.start() and re.fullmatch(_DIGITS, text[m.start() - 1]):
            continue
        value = _exact(m[1])
        if value is not None:
            yield value


def _convert(text, outgoing, unit, amount):
    for match in re.finditer(r"每([\u4e00-\u9fff]{1,3}?)(" + _DIGITS + ")" + re.escape(unit), text):
        scale = _exact(match[2])
        if (
            scale
            and list(_quantities(outgoing, match[1])) == [amount // scale]
            and amount % scale == 0
        ):
            return match[0]
    return ""


def parse(e, version):
    item = e.row.item
    d = item.附项
    a = Account(_role(e, "主体"), item.对象, d.批次, d.保管处, d.单位)
    unit = a.unit
    delta = _number(d.增减量, unit)
    before, after = (_number(word, unit) for word in (item.前态, item.后态))
    text = e.row.source.quote
    # A shortened quote cannot drop an immediately preceding negation or hearsay marker.
    first = e.row.source.spans[0]
    lead = version.cite((Span(first.paragraph, 0, first.start),)).quote if first.start else ""
    sentence = re.split("[。！？!?]", lead)[-1] + text
    kind, link = _kind(d.适用范围, text)
    issue = ""
    conversion = ""
    # A conversion factor and the original balance are not quantities transacted.
    left, _, right = text.partition(kind) if kind else ("", "", "")
    clause = re.split("[，,。；;！!?？]", right)[0]
    amounts = list(_quantities(clause, unit))
    if list(_quantities(left, unit)) != [before] or not any(
        k in left for k in ("期初", "原有", "实存")
    ):
        before = None
    if kind not in _BALANCE and (
        after not in set(_quantities(right, unit))
        or not any(k in right for k in ("还剩", "结余", "剩余", "实存"))
    ):
        after = None
    if not a.owner or any(
        x in _UNKNOWN or x not in text for x in (item.主体, a.resource, a.batch, a.site, unit)
    ):
        issue = "主体、资源、批次、保管处或单位待证"
    elif e.moment is None:
        issue = "发生日期待证"
    elif not kind or kind not in text or "未" + kind in sentence or "没" + kind in sentence:
        issue = "实际发生待证"
    elif kind not in ("账面", "报称") and _UNCERTAIN.search(sentence):
        issue = "报称、账面、意向或否定不能作为实存"
    elif (link or kind in ("预留", "实支", "释放", "发出", "接收")) and (
        link in _UNKNOWN
        or link not in text
        or kind not in ("预留", "实支", "释放", "发出", "接收", "损耗")
    ):
        issue = "转移号或预留号待证"
    elif kind in _BALANCE:
        if after is None or amounts != [after] or delta not in (None, 0):
            issue = "余额原句待证"
    elif not delta or (delta < 0) != (kind in _DEBIT):
        issue = "增减方向或数额待证"
    elif amounts != [abs(delta)]:
        conversion = _convert(text, clause, unit, abs(delta))
        if not conversion:
            issue = "增减量、原单位或换算依据待证"
    return Entry(
        e.event,
        e.moment,
        a,
        kind,
        link,
        delta,
        before,
        after,
        e.row.citations,
        _role(e, "保管处"),
        conversion=conversion,
        issue=issue,
    )


def opening_entries(c, store, snapshot):
    """Use only a literal, unqualified pre-story count. There is no generic D06 lot field."""
    from novel.memory import opening

    versions = {}
    for r in opening.happened(c, snapshot):
        if not (
            r.action == "实存"
            and r.subject
            and r.story == "开篇前"
            and r.negative == "否"
            and r.position in ("开篇前", "未说明")
            and r.activation in ("无", "无条件", "未说明")
        ):
            continue
        quotes = opening.evidence(c, store, snapshot, r.id, versions=versions)
        if len(quotes) != 1:
            continue
        m = re.fullmatch(
            rf"{re.escape(r.name)}在([\u4e00-\u9fff]+?)实存([\u4e00-\u9fff0-9]+?批){re.escape(r.content)}({_DIGITS})([\u4e00-\u9fff]{{1,2}})。?",
            quotes[0].quote,
        )
        if m and (n := _exact(m[3])) is not None and not m[4].endswith(("半", "多", "余")):
            key = Account(r.subject, r.content, m[2], m[1], m[4])
            yield Entry(0, 0, key, "实存", "", 0, n, n, quotes, detail=r.id)
