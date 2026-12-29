"""N06. Rebuild a single locked prefix; open quantities do not become spendable."""

from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
from itertools import chain

from novel.core.material import Domain
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.memory.replay import frames
from novel.memory.replay.projection import Event, Party, project
from novel.planning.bounds import Interval
from novel.planning.resources import Flow, Resources, Stock
from novel.prompts.compile.model import canonical

from .evidence import Account, Entry, opening_entries, parse

__all__ = ["Account", "Entry", "Ledger", "read", "replay", "review"]

_SHORT = "超支，复查发生日、借入、透支规则及重复扣减"


@dataclass(repr=False)
class Balance:
    actual: int | None = None
    change: int = 0
    reported: int | None = None
    booked: int | None = None
    holds: dict[str, int] = field(default_factory=dict)
    entries: list[Entry] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def reserved(self):
        return sum(self.holds.values())

    @property
    def available(self):
        if self.actual is not None and not self.issues:
            return self.actual - self.reserved
        return None


class Ledger:
    """In-transit units have no spendable Account. Cross-owner receipts require the same waybill."""

    def __init__(self, book):
        self.book = book
        self._accounts = defaultdict(Balance)
        self._sent = {}
        self._moving = {}
        self.losses = defaultdict(int)
        self._seen = {}
        self._unbound = set()
        self.pending = []
        self._steps = {}

    def balance(self, key):
        return self._accounts.get(key, Balance())

    def transit(self, link):
        return self._moving.get(link)

    def _arrived(self, e):
        src = self._sent.get(e.link)
        a = e.account
        return (
            src
            and not self._accounts[src].issues
            and (src.resource, src.batch, src.unit) == (a.resource, a.batch, a.unit)
            and (e.kind != "损耗" or src == a)
            and abs(e.amount) <= self._moving[e.link]
        )

    def _apply(self, b, e):
        if e.issue:
            return e.issue
        if e.kind == "账面":
            b.booked = e.after
        elif e.kind == "报称":
            b.reported = e.after
        elif e.kind == "实存":
            if b.actual is not None and b.actual != e.after:
                return "实存与上次核定不符，复查明细"
            b.actual = e.after
        elif e.kind == "预留":
            b.holds[e.link] = b.holds.get(e.link, 0) + e.amount
        else:
            if e.kind in ("释放", "实支"):
                left = b.holds.get(e.link, 0) - abs(e.amount)
                if left < 0:
                    return "缺少对应的足额预留"
                b.holds[e.link] = left
                if e.kind == "释放":
                    return ""
            if e.kind == "发出" and e.link in self._sent:
                return "转移号重复发出"
            if e.link and e.kind in ("接收", "损耗"):
                if not self._arrived(e):
                    return "未匹配同一批次、单位与足额在途凭据"
                if e.kind == "损耗":
                    self._moving[e.link] += e.amount
                    self.losses[e.link] -= e.amount
                    return ""
            if b.actual is None:
                b.actual = e.before
            elif e.before is not None and b.actual != e.before:
                return "期初不符，复查日期、借入和重复入账"
            b.change += e.amount
            if b.actual is not None:
                b.actual += e.amount
                if e.after is not None and e.after != b.actual:
                    return "明细与结存不符"
        if b.actual is not None and b.actual < b.reserved:
            return _SHORT
        # Only a proven, affordable debit creates a waybill. Keep disputed debits for review.
        if e.kind == "发出":
            if b.available is None or replace(e.account, owner=None) in self._unbound:
                return "发出方期初或明细未核清"
            self._sent[e.link] = e.account
            self._moving[e.link] = -e.amount
        elif e.kind == "接收":
            self._moving[e.link] -= e.amount
        return ""

    def _post(self, e):
        key = e.event, e.account, e.detail
        if key in self._seen:
            check(self._seen[key] == e, "changed_resource_event")
            return
        self._seen[key] = e
        b = self._accounts[e.account]
        b.entries.append(e)
        problem = self._apply(b, e)
        if problem:
            if not e.account.owner and (e.amount is None or e.amount < 0 or e.kind == "预留"):
                self._unbound.add(e.account)
            b.issues.append(problem)
            self.pending.append(e)
        if e.event < 0:
            self._steps[e.event] = (e, b.actual, b.available, b.reserved, problem)

    def resources(self, stage, claims):
        """Join all demands on one account to one H05 reservoir. No projected income."""
        stocks, flows = [], []
        indexes = {}
        proof = []
        for account, at, n in claims:
            number(n, 1)
            number(account.owner, 1)
            if account not in indexes:
                balance = self.balance(account)
                q = balance.available
                initial = Interval() if q is None else Interval(q, q)
                batch = canonical([account.owner, account.resource, account.batch])
                stocks.append(Stock(batch, account.site, account.unit, initial))
                indexes[account] = len(stocks)
                proof.append([asdict(account), [asdict(e) for e in balance.entries]])
                if balance.issues:
                    proof[-1].append(balance.issues)
            flows.append(Flow(indexes[account], None, Interval(n, n), at))
        return Resources(
            stage, fingerprint([self.book, proof]), stocks=tuple(stocks), flows=tuple(flows)
        )


def _source(ledger, e, version, candidate=False):
    src = version.text.source
    check(
        src.owner_id == ledger.book
        and (
            src.domain is Domain.CANDIDATE
            if candidate
            else src.domain is Domain.FINAL and src.local_id == e.chapter
        ),
        "wrong_ledger_source",
    )
    for q in e.row.citations:
        version.verify(q)
    return parse(e, version)


def replay(projection, versions, *, day=None):
    return _replay(projection, versions, day)


def _replay(projection, versions, day, initial=(), draft=()):
    if day is not None:
        number(day)
    result = Ledger(projection.view.basis.book)
    for entry in initial:
        result._post(entry)
    items = list(draft)
    for e in chain(projection.events, projection.unresolved):
        if getattr(e.row.item, "种类", None) != "资源":
            continue
        if e.moment is not None and day is not None and e.moment > day:
            continue
        number(e.event, 1)
        items.append(e)
    # A conflict is a stop at the date of the competing counts. It is not a third posting.
    disputed = {}
    for revision, pair in projection.disputes.items():
        first = min(pair, key=lambda e: e.position)
        if first.row.item.种类 == "资源" and (day is None or first.moment <= day):
            items.append(first)
            disputed[first.event] = revision
    # Undated rows only register uncertainty. Apply this restriction before any dated issue.
    for e in sorted(
        items, key=lambda e: (e.moment is not None, e.moment or 0, e.position, abs(e.event))
    ):
        entry = _source(result, e, versions[e.chapter], e.event < 0)
        if e.event in disputed:
            balance = result._accounts[entry.account]
            balance.actual = None
            balance.issues.append(f"定稿实存冲突{disputed[e.event]}")
        else:
            result._post(entry)
    # An unbound debit is not evidence that a same-lot account remains untouched.
    if result._unbound:
        for key, b in result._accounts.items():
            if key.owner and replace(key, owner=None) in result._unbound:
                b.issues.append("同批支出主体待核")
    return result


def _history(c, store, snapshot, day=None, cutoff=None, *, candidate=None, draft=()):
    pages = frames(c, store, snapshot, through=cutoff[0] if cutoff else None)
    projection = project(c, snapshot, pages, cutoff=cutoff)
    versions = {f.chapter: f.version for f in pages}
    if candidate:
        versions[candidate.chapter] = candidate.version
    initial = opening_entries(c, store, snapshot) if projection.published else ()
    return _replay(projection, versions, day, initial, draft)


def read(c, store, snapshot, *, day=None, cutoff=None):
    return _history(c, store, snapshot, day, cutoff)


def review(c, store, snapshot, aggregate, view, issues, basis, *, groups=()):
    """V02 comparison only. Candidate figures are provisional and never enter the locked index."""
    draft = aggregate.candidate
    suffix = []
    for n, row in enumerate(aggregate.changes, 1):
        if row.item.种类 != "资源":
            continue
        p = row.source.spans[-1].paragraph
        moment = next(
            (g.moment for g in groups if g.first <= p <= g.last),
            draft.manifest["calls"][0]["moment"],
        )
        roles = []
        for role, name in (("主体", row.item.主体), ("保管处", row.item.附项.保管处)):
            key = view.basis.identify(name)
            entity = int(key[2:]) if key and key.startswith("实体") else None
            roles.append(Party(role, name, entity))
        suffix.append(Event(-n, draft.chapter, snapshot.memory, moment or None, row, tuple(roles)))
    book = _history(c, store, snapshot, candidate=draft, draft=suffix)
    result = list(issues)
    for i, x in enumerate(issues):
        if x.kind != "变化" or -x.changes[0] not in book._steps:
            continue
        e, actual, available, reserved, problem = book._steps[-x.changes[0]]
        b = book.balance(e.account)
        notes = dict(
            实存=actual,
            可用=available,
            预留=reserved,
            单位=e.account.unit,
            最近凭据=[
                (k.event, k.detail, k.day)
                for k in b.entries
                if k.event >= 0 and k.day is not None and e.day is not None and k.day <= e.day
            ][-4:],
            复核=problem
            or ("余额未证，不得据此分配" if available is None else "核对主体、批次及收付原句"),
        )
        basis[x.basis[0]] += "\n资源核算" + canonical(notes)
        if problem or b.issues:
            # Unquantified narrative states are evidence, not arithmetic claims.
            if e.amount is not None or e.after is not None:
                result[i] = replace(x, missing=True)
    return tuple(result)
