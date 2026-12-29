"""One ephemeral projection per book and candidate branch. No writes, locks or approvals."""

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from novel.core.material import TextVersion
from novel.core.material.model import check, number

if TYPE_CHECKING:
    from novel.verify.extract import Located

Point = tuple[int, int, int]  # chapter, batch and ordinal, stable within the selected source
ORIGIN = (0, 0, 0)


@dataclass(frozen=True)
class Chapter:
    number: int
    version: TextVersion
    changes: tuple["Located", ...]
    moment: int | None = None


@dataclass(frozen=True)
class Asset:
    key: str
    edition: str
    units: int = 1
    unit: str = "份"


@dataclass(frozen=True)
class Interest:
    asset: str
    right: str
    party: str
    quantity: int = 1
    start: Point = ORIGIN
    end: Point | None = None
    expires: str = "无"
    location: str = "待证"
    grantor: str | None = None

    def valid(self, day):
        if self.end is not None:
            return False
        if self.right != "使用" or self.expires in ("无", "不限", "永久"):
            return True
        # Retain unresolved terms as evidence. They cannot establish authority on a given day.
        if day is None:
            return False
        match = re.fullmatch(r"第([0-9]{1,18})日", self.expires)
        return bool(match and day <= int(match[1]))


@dataclass(frozen=True)
class Duty:
    key: int
    asset: str
    edition: str
    giver: str
    recipient: str
    quantity: int = 1
    due: int | None = None
    witnesses: tuple[str, ...] = ()


@dataclass(frozen=True)
class Basis:
    book: str
    aliases: dict[str, tuple[str, ...]]
    assets: tuple[Asset, ...]
    opening: tuple[Interest, ...]
    obligations: tuple[Duty, ...]
    unclassified: tuple[int, ...] = ()
    # Eligible first-appearance chapter for a single physical object. No rights implied.
    origins: tuple[tuple[str, int], ...] = ()

    def identify(self, term):
        keys = self.aliases.get(term, ())
        if len(keys) == 1 and term not in ("待证", "未说明"):
            return keys[0]
        return None


@dataclass(frozen=True)
class Credit:
    duty: int
    amount: int
    point: Point
    events: tuple["Located", ...] = field(repr=False)


@dataclass(frozen=True)
class Change:
    point: Point
    action: str
    target: str
    value: str
    detail: str
    when: str
    end: Point | None = None


# A contrast at this exact occurrence is a reason to defer identity,
# never evidence for creating a different person or granting possession.
_DISTINCT = re.compile(
    r"另(?:外)?一[位名个人件枚本把只张支块份座家]"
    r"(?:(?P<same>也|同样)?(?P<named>名叫|名为|叫作?|唤作)|同名的)?[“「『]?$"
)


def distinct_mention(version, mention, *, proposed=False):
    hit = mention.spans[0]
    if not hit.start:
        return False
    before = version.excerpt(hit.paragraph, max(0, hit.start - 12), hit.paragraph, hit.start)
    marker = _DISTINCT.search(before.quote)
    # A different member of a group can be named here for the first time.
    # Explicitly sharing the name still calls for disambiguation.
    return bool(marker and not (proposed and marker["named"] and not marker["same"]))


def distinct_participant(version, row, basis):
    item = row.item
    names = {item.主体, item.对象}
    if item.种类 == "物件":
        names.update((item.附项.交出方, item.附项.接收方))
    return any(
        q.quote in names
        and distinct_mention(
            version, q, proposed=(basis.identify(q.quote) or "").startswith("拟议人物:")
        )
        for q in row.mentions
    )


def _disputed_single(row, unit="份"):
    """Only a measure attached to this object can contradict its single-item identity."""
    name = re.escape(row.item.对象)
    count = r"((?:第|约|近)?[\d零〇一二两三四五六七八九十百千万几多半]+(?:[.．点]\d+)?)"
    measure = count + rf"(?:[份件枚支把只块本张个套]|{re.escape(unit)})"
    patterns = (measure + name, name + r"(?:一共|共)?" + measure)
    # A numeral in a participant's name followed by 把 is not a classifier.
    # Exclude just that mention, not a separate count elsewhere in the same sentence.
    members = {
        row.item.主体,
        getattr(row.item.附项, "交出方", None),
        getattr(row.item.附项, "接收方", None),
    }
    names = [s for m in row.mentions if m.quote in members for s in m.spans]
    for q in row.citations:
        for span, line in zip(q.spans, re.split(r"\r\n?|\n", q.quote), strict=True):
            for pattern in patterns:
                for hit in re.finditer(pattern, line):
                    if hit[1] in ("一", "1", "１"):
                        continue
                    if not any(
                        s.paragraph == span.paragraph
                        and s.start <= span.start + hit.start(1)
                        and span.start + hit.end(1) <= s.end
                        for s in names
                    ):
                        return True
    return False


def _quantity(asset, row):
    if asset.units == 1:
        return None if _disputed_single(row, asset.unit) else 1
    values = re.findall(
        r"(?<![第.．点半约近余0-9一二三四五六七八九十百千万两])([0-9]{1,12}|[一二三四五六七八九两])"
        + re.escape(asset.unit + row.item.对象),
        row.source.quote,
    )
    if len(values) != 1:
        return None
    n = values[0].replace("两", "二")
    return int(n) if n.isdecimal() else "零一二三四五六七八九".index(n)


_ORIGINS = ("新制", "无主")


def first_holding(item):
    """Select a physical acquisition claim for review, not proof of possession."""
    return (
        item.种类 == "行动"
        and item.附项.动作 == "取得"
        and (item.前态 in _ORIGINS or item.后态.replace("已经", "已") == "已持有")
    )


def disputed_origin(row):
    """Detect contradictions in an asserted single-item origin. A match grants no rights."""
    e = row.item
    if not first_holding(e):
        return False
    proof = "".join(q.quote for q in row.citations)
    result = e.附项.结果.removeprefix(e.对象)
    # An indirect acquisition need not literally use 取得. A mere sighting or
    # an explicit non-event cannot be converted to custody by assigning a label.
    return (
        e.前态 not in _ORIGINS
        or e.后态.replace("已经", "已") not in ("已持有", "已取得")
        or result in ("", "待证", "未说明", "无")
        or re.search("^(?:仍未|未|还未|尚未|没|准备|打算|仅看|只看|看见|听说)", result)
        or _disputed_single(row)
        or (
            re.search("看见|看到|望见|瞥见|查验|打量|听说|本想|打算", proof)
            and not re.search("制成|做成|收进|捡起|拾起|拿到|揣|装进|取得|捞起|攥|收好", proof)
        )
    )


class View:
    """Only the event journal is persisted. Every derived row keeps its source point."""

    def __init__(self, basis):
        self.basis = basis
        self.assets = {x.key: x for x in basis.assets}
        self.obligations = {x.key: x for x in basis.obligations}
        check(
            len(self.assets) == len(basis.assets)
            and len(self.obligations) == len(basis.obligations),
            "ambiguous_basis",
        )
        self.periods = list(basis.opening)
        for asset in basis.assets:
            number(asset.units, 1)
            for kind in ("持有", "所有"):
                check(
                    sum(
                        i.quantity
                        for i in self.periods
                        if i.asset == asset.key and i.right == kind and i.end is None
                    )
                    <= asset.units,
                    "conflicting_interests",
                )
        for entry in (*self.periods, *basis.obligations):
            number(entry.quantity, 1)
            check(entry.asset in self.assets, "missing_asset")
        self.digest = None
        self.events = {}
        self.credits = []
        self.unresolved = []
        self.in_transit = {}
        self.dispatches = {}
        self._transfers = set()
        self._disputed_sends = set()
        self.agreements = []
        self.attributes = {}
        self.intentions = {}
        self.positions = {}
        self.travel = {}
        self.routes = {}
        self.ended = []

    def balance(self, key):
        return self.obligations[key].quantity - sum(x.amount for x in self.credits if x.duty == key)

    def due(self, chapter):
        return self.basis.unclassified + tuple(
            k
            for k, v in self.obligations.items()
            if v.due is not None and v.due <= chapter and self.balance(k)
        )

    def amount(self, asset, right, party, *, day=None):
        return sum(
            i.quantity
            for i in self.periods
            if (i.asset, i.right, i.party) == (asset, right, party) and i.valid(day)
        )

    def apply(self, point, row, moment, *, version=None):
        check(point not in self.events, "duplicate_event")
        self.events[point] = row
        e = row.item
        # Raw projection uses provisional aliases. Published replay already
        # supplies resolved, per-event identities (including later corrections).
        distinct = (
            version is not None
            and e.种类 in ("物件", "行动")
            and distinct_participant(version, row, self.basis)
        )
        if distinct and e.种类 == "行动":
            self.unresolved.append((point, "同名所指待核"))
            return
        if (
            e.种类 in ("物件", "行动")
            and e.时点 not in ("本场当时", "当时", "此时")
            and not (moment and e.时点 == f"第{moment}日")
        ):
            # Preserve a flashback for review, but never use narrative order as elapsed time.
            self.unresolved.append((point, "故事时点待核"))
            return
        if e.种类 == "约定":
            self.agreements.append(row)
        if e.种类 == "物件":
            self._handoff(point, row, distinct)
        elif e.种类 == "行动":
            if first_holding(e):
                self._acquire(point, row)
            else:
                self._move(point, e)

    def _acquire(self, point, row):
        e = row.item
        key = self.basis.identify(e.对象)
        holder = self.basis.identify(e.主体)
        labels = [q.quote for q in row.mentions]
        if not (
            holder
            and key
            and holder != key
            and any(k == key and chapter <= point[0] for k, chapter in self.basis.origins)
            and key not in self.assets
            and not disputed_origin(row)
            and labels.count(e.主体) == labels.count(e.对象) == 1
        ):
            self.unresolved.append((point, "首次持有证据不足"))
            return
        self.assets[key] = Asset(key, "单件")
        self.periods.append(Interest(key, "持有", holder, start=point, location=e.附项.地点))

    def _handoff(self, point, row, distinct):
        e = row.item
        info = e.附项
        resolve = self.basis.identify
        asset = self.assets.get(resolve(e.对象))
        sender = resolve(info.交出方)
        recipient = resolve(info.接收方)
        if not (
            asset
            and sender
            and recipient
            and sender != recipient
            and resolve(e.主体) in (sender, recipient)
        ):
            self.unresolved.append((point, "物件或双方未明"))
            return
        key = asset.key
        # A second sentence naming the recipient cannot turn a disputed
        # dispatch into an independent receipt of the same handoff.
        pair = (point[0], key, info.事项, sender, recipient)
        proof = tuple(q.quote for q in row.citations)
        if distinct and e.后态 == "已交出":
            self._disputed_sends.add(pair)
        named = all(
            any(label in line for line in proof) for label in (e.对象, info.交出方, info.接收方)
        )
        fresh_send = e.后态 == "已交出" and named
        if distinct or (pair in self._disputed_sends and not fresh_send):
            self.unresolved.append((point, "同名所指待核"))
            return
        if asset.edition == "原件" and any(re.search("副本|抄本|复印件|影印本", q) for q in proof):
            self.unresolved.append((point, "物件版本有出入"))
            return
        identity = (key, info.事项, point[0], row.source.source, row.source.spans)
        if identity in self._transfers:
            self.unresolved.append((point, "同一结果重复提取"))
            return
        if info.事项 == "使用":
            # A holder need not be the owner. Unverified delegation remains a claim.
            if (
                e.后态 == "已许可"
                and re.search("准许|同意|许可|授权|允许", row.source.quote)
                and not re.search(
                    "只有|条件|要是|前提|除非|若|如果|须先|待证|否认|未获|不准|不允|不得|自称|声称|限.{0,5}次",
                    row.source.quote,
                )
                and (info.期限 in ("无", "不限", "永久") or info.期限 in row.source.quote)
                and self.amount(key, "所有", sender) == asset.units
                and named
            ):
                self._transfers.add(identity)
                self.periods.append(
                    Interest(key, "使用", recipient, start=point, expires=info.期限, grantor=sender)
                )
            else:
                self.unresolved.append((point, "未核使用授权"))
            return
        count = _quantity(asset, row)
        if not count or count > asset.units or self.amount(key, info.事项, sender) < count:
            self.unresolved.append((point, "份额或原权利不明"))
            return
        token = (key, info.事项, sender, recipient, count)
        if e.后态 == "已交出":
            self._disputed_sends.discard(pair)
            self._transfers.add(identity)
            self.in_transit.setdefault(token, []).append(row)
            return
        expected = "已接收" if info.事项 == "持有" else "已转让"
        if e.后态 != expected:
            self.unresolved.append((point, "结果待证"))
            return
        sent = self.in_transit.get(token, [])
        if len(sent) > 1:
            self.unresolved.append((point, "多次交出待配对"))
            return
        events = (*sent, row)
        proof = tuple(q.quote for r in events for q in r.citations)
        if not all(any(s in line for line in proof) for s in (e.对象, info.交出方, info.接收方)):
            self.unresolved.append((point, "缺交接原称"))
            return
        self._transfers.add(identity)
        self.in_transit.pop(token, None)
        remaining = count
        for n, prior in enumerate(self.periods):
            if (prior.asset, prior.right, prior.party) != (
                key,
                info.事项,
                sender,
            ) or not prior.valid(None):
                continue
            self.periods[n] = replace(prior, end=point)
            if prior.quantity > remaining:
                self.periods.append(
                    replace(prior, start=point, quantity=prior.quantity - remaining)
                )
            remaining -= min(remaining, prior.quantity)
            if not remaining:
                break
        self.periods.append(
            Interest(
                key, info.事项, recipient, count, point, expires=info.期限, location=info.存放处
            )
        )
        if info.事项 != "持有":
            return
        if sent:
            # Keep E02's actual pair even when there is no numbered commission duty.
            self.dispatches[point] = sent[0]
        seen = {
            resolve(w.原称)
            for w in e.感知者
            if w.原称 in row.source.quote
            and e.对象 in w.所见所闻
            and info.接收方 in w.所见所闻
            and re.search("接过|接收|收下|收到|交付|交给", w.所见所闻)
            and not re.search("没|未|否认|传闻|听说", w.所见所闻)
        }
        matches = [
            d
            for d in self.obligations.values()
            if (d.asset, d.edition, d.giver, d.recipient) == (key, asset.edition, sender, recipient)
            and self.balance(d.key)
            and set(d.witnesses) <= seen
        ]
        if len(matches) == 1:
            duty = matches[0].key
            self.credits.append(Credit(duty, min(count, self.balance(duty)), point, events))
        elif matches:
            self.unresolved.append((point, "相同标的多项义务"))

    def _move(self, point, e):
        name = e.附项.动作
        if name not in ("属性变化", "形成意图", "调整意图", "放弃意图", "位置变化", "空间关系"):
            return
        actor = self.basis.identify(e.主体)
        place = name in ("位置变化", "空间关系")
        target = self.basis.identify(e.对象) if place else e.对象
        if not actor or not target or e.后态 == "待证":
            self.unresolved.append((point, "行动所指或结果不明"))
            return
        value = Change(point, name, target, e.后态, e.附项.结果, e.时点)

        def set_value(table, key, current=value):
            if key in table:
                self.ended.append(replace(table.pop(key), end=point))
            if current:
                table[key] = current

        if name == "属性变化":
            set_value(self.attributes, (actor, target))
        elif name.endswith("意图"):
            set_value(self.intentions, (actor, target))
        elif name == "位置变化" and e.后态 in ("在途", "已抵达"):
            set_value(self.travel, actor, value if e.后态 == "在途" else None)
            set_value(self.positions, actor, value if e.后态 == "已抵达" else None)
        elif name == "空间关系" and e.后态 in ("单向可达", "双向可达", "不可达"):
            old = self.routes.get((actor, target))
            reverse = self.routes.get((target, actor))
            if e.后态 == "单向可达" and old and reverse and old.point == reverse.point:
                set_value(self.routes, (target, actor), None)
            set_value(self.routes, (actor, target))
            if e.后态 == "双向可达":
                set_value(self.routes, (target, actor), replace(value, target=actor))
        else:
            self.unresolved.append((point, "时空结果待证"))
