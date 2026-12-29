"""N05. Rebuild a point-in-story authority ledger from a verified E10 prefix."""

from collections import defaultdict
from dataclasses import dataclass, replace

from novel.core.material import Domain
from novel.core.material.model import check, number
from novel.memory.opening.model import UNKNOWN, coordinate, grant_terms
from novel.memory.replay import frames
from novel.memory.replay.projection import project

from .candidate import review

__all__ = ["Authority", "Need", "Decision", "read", "review"]

ENDED = {"撤销", "已撤销", "离任", "已离任", "失效", "已失效", "到期", "已到期", "废止"}
EMPTY = {"", "待证", UNKNOWN}


@dataclass(frozen=True)
class Need:
    actor: int
    target: str
    action: str
    site: str


@dataclass(frozen=True)
class Decision:
    allowed: bool
    events: tuple[int, ...]
    reason: str = ""
    remaining: int | None = None


def _actor(e, role="主体"):
    ids = {p.entity for p in e.parties if p.role == role}
    return next(iter(ids)) if len(ids) == 1 else None


def _term(e, day, start):
    """None is unparsed, not unbounded. A right acquired later cannot back a prior grant."""
    d = e.row.item.附项
    term = d.任期 if e.row.item.种类 == "任职" else d.起止
    if e.moment > start:
        return False
    if term in ("永久", "不限"):
        return True
    left, _, right = term.rpartition("至")
    low = coordinate(left, "日") if left else e.moment
    high = coordinate(right, "日")
    if low is None or high is None:
        return None
    return low <= start <= day <= high


def _key(e):
    x = e.row.item
    d = x.附项
    if x.种类 == "权限":
        return _actor(e, "授予方"), d.授予方, d.事项, x.对象, d.范围, d.条件
    return d.地点, d.适用方, d.行为, x.对象, d.效果


def _limit(e):
    condition = e.row.item.附项.条件
    return grant_terms(condition)[0]


class Authority:
    def __init__(self, projection, day):
        number(day)
        check(projection.published, "unpublished_memory")
        self.controls = projection.view
        self.offices, self.grants, self.rules = {}, {}, {}
        self.used = defaultdict(set)
        self.day = day
        self.events = {}
        self.names = defaultdict(set)
        self.control = {}
        self.executions = {}
        tables = {"任职": self.offices, "权限": self.grants, "规则": self.rules}
        for e in projection.events:
            item = e.row.item
            if e.moment is None or e.moment > day:
                continue
            for party in e.parties:
                if party.role != "提及" and party.entity:
                    self.names[party.name].add(party.entity)
            if item.种类 not in (*tables, "行动", "关系"):
                continue
            source = e.row.source.source
            check(
                source.owner_id == self.controls.basis.book
                and source.domain is Domain.FINAL
                and source.local_id == e.chapter,
                "wrong_authority_source",
            )
            if e.event in self.events:
                check(self.events[e.event] == e, "changed_event")
                continue
            self.events[e.event] = e
            if item.种类 == "关系":
                if (
                    _actor(e)
                    and item.后态 in ("实际控制", "解除控制")
                    and item.后态 in e.row.source.quote
                ):
                    self.control[_actor(e), item.对象] = e
            elif item.种类 == "行动":
                self._exercise(e)
            else:
                tables[item.种类][e.event] = e

    def _exercise(self, e):
        x = e.row.item
        d = x.附项
        who = _actor(e)
        if not who or x.后态 not in ("已完成", "已行使", "已执行") or d.结果 != x.后态:
            return
        need = Need(who, x.对象, d.动作, d.地点)
        if not all(s in e.row.source.quote for s in (x.主体, x.对象, d.动作, d.地点)):
            return
        self.executions[e.event] = need
        decision = self._resolve(need, e.moment, e.moment, ())
        if decision.allowed:
            for n in decision.events:
                if n in self.grants and _limit(self.grants[n]) is not None:
                    self.used[n].add(e.event)

    def _condition(self, text, q, day, start):
        if text in ("无", "无条件"):
            return ()
        if text.startswith("任") and text.endswith("期间"):
            for e in reversed(self.offices.values()):
                d = e.row.item.附项
                if _actor(e) == q.actor and text == f"任{d.组织}{d.职位}期间":
                    if (
                        e.row.item.后态 in ("在任", "已任职")
                        and d.性质 not in EMPTY
                        and _term(e, day, start)
                        and d.组织 in e.row.source.quote
                        and d.职位 in e.row.source.quote
                    ):
                        return (e.event,)
                    break
        return None

    def _resolve(self, q, day, start, path, *, delegating=False, ceiling=None):
        if q in path:
            return Decision(False, (), "转授或承认循环")
        active = {}
        history = []
        for n, e in self.rules.items():
            x = e.row.item
            d = x.附项
            if (
                _actor(e) != q.actor
                or x.对象 != q.target
                or d.行为 != q.action
                or d.地点 not in (q.site, "不限")
                or d.适用方 != x.主体
            ):
                continue
            history.append(n)
            if x.后态 in ENDED:
                active = {k: v for k, v in active.items() if _key(v) != _key(e)}
                continue
            term = _term(e, day, day)
            if term is False:
                continue
            if not term or x.后态 not in ("有效", "已生效", "生效"):
                return Decision(False, tuple(history), "规则期限或效力待核")
            if d.效果 not in ("允许", "允许转授", "禁止") and not (
                d.效果.startswith("承认") and d.效果[2:] not in EMPTY
            ):
                return Decision(False, tuple(history), "适用规则效果待核")
            if not all(term in e.row.source.quote for term in (d.适用方, d.行为, d.效果, x.对象)):
                return Decision(False, tuple(history), "规则原文待核")
            if d.例外 == x.主体:
                continue
            if d.例外 != "无" or d.代价 != "无" or self._condition(d.条件, q, day, day) is None:
                return Decision(False, tuple(history), "规则条件、代价或例外待核")
            if d.覆盖关系 != "无":
                older = d.覆盖关系.removeprefix("覆盖")
                matches = [k for k, v in active.items() if older and older in v.row.source.quote]
                if len(matches) != 1 or older == d.覆盖关系 or d.覆盖关系 not in e.row.source.quote:
                    return Decision(False, tuple(history), "覆盖依据待核")
                del active[matches[0]]
            active[n] = e

        def accept(extra=(), remaining=None):
            return Decision(True, tuple(dict.fromkeys((*history, *extra))), remaining=remaining)

        if any(e.row.item.附项.效果 == "禁止" for e in active.values()):
            return Decision(False, tuple(history), "规则相斥或禁止")
        for e in active.values():
            d = e.row.item.附项
            if not _term(e, day, start) or (
                ceiling and e.moment == start and e.position >= ceiling
            ):
                continue
            if d.效果 == "允许转授" or (not delegating and d.效果 == "允许"):
                return accept(self._condition(d.条件, q, day, day))
            if d.效果.startswith("承认") and not path:
                origin = d.效果.removeprefix("承认")
                original = self._resolve(
                    replace(q, site=origin), day, start, (q,), delegating=delegating
                )
                if original.allowed:
                    return accept(original.events, original.remaining)

        retired = set()
        valid = []
        for n, e in reversed(self.grants.items()):
            x = e.row.item
            d = x.附项
            if (
                _actor(e) != q.actor
                or x.对象 != q.target
                or d.事项 != q.action
                or d.范围 != "不限"
                and q.site not in d.范围.split("、")
            ):
                continue
            if x.后态 in ENDED:
                retired.add(_key(e))
                continue
            if _key(e) in retired or (ceiling and e.moment == start and e.position >= ceiling):
                continue
            if x.后态 not in ("有效", "已获授权", "已授权", "已许可") or not _term(e, day, start):
                continue
            issuer = _actor(e, "授予方")
            if not issuer or (delegating and grant_terms(d.转授限制)[1] != "允许"):
                continue
            quota = _limit(e)
            if quota is not None:
                remaining = quota - len(self.used.get(n, ()))
                if remaining <= 0:
                    continue
                support = ()
            else:
                remaining = None
                support = self._condition(d.条件, q, day, e.moment)
                if support is None:
                    continue
            parent = self._resolve(
                replace(q, actor=issuer),
                day,
                e.moment,
                (*path, q),
                delegating=True,
                ceiling=e.position,
            )
            if not parent.allowed:
                continue
            candidates = [v for v in (remaining, parent.remaining) if v is not None]
            valid.append(accept((n, *support, *parent.events), min(candidates, default=None)))
        if len(valid) == 1:
            return valid[0]
        return Decision(False, tuple(history), "多份授权未指明" if valid else "缺少有效授权链")

    def can_revoke(self, item):
        d = item.附项
        identities = self.names.get(item.主体, ())
        issuers = self.names.get(d.授予方, ())
        if len(identities) != 1 or len(issuers) != 1:
            return False
        key = (next(iter(issuers)), d.授予方, d.事项, item.对象, d.范围, d.条件)
        return any(
            _actor(e) in identities and _key(e) == key and e.row.item.后态 not in ENDED
            for e in self.grants.values()
        )

    def can_grant(self, issuer, action, target, sites):
        people = self.names.get(issuer, ())
        if len(people) != 1:
            return False
        return all(
            self._resolve(
                Need(next(iter(people)), target, action, site),
                self.day,
                self.day,
                (),
                delegating=True,
            ).allowed
            for site in sites.split("、")
        )

    def can_use(self, actor, action, target, site):
        people = self.names.get(actor, ())
        return (
            len(people) == 1 and self.decide(Need(next(iter(people)), target, action, site)).allowed
        )

    def decide(self, need):
        number(need.actor, 1)
        if EMPTY.intersection((need.target, need.action, need.site)):
            return Decision(False, (), "待核事项")
        return self._resolve(need, self.day, self.day, ())

    def planning(self, need, visible):
        """Every edge must be covered in this H09 scope and cited by the H12 proposal."""
        from novel.memory.continuity import _inside
        from novel.planning.parties import Matter, Proof, Question

        d = self.decide(need)
        matters = []
        records = []
        for n in d.events or (0,):
            m = Matter("许可", f"实体{need.actor}", need.target, need.action, (f"事件{n}",))
            matters.append(m)
            if n:
                event = self.events[n]
                label = next(
                    (name for name, q in visible.items() if _inside(event.row.source, (q,))), None
                )
                if label:
                    records.append(
                        Proof(
                            label,
                            f"事件{n}",
                            m,
                            self.day,
                            "证实" if d.allowed else "待证",
                            self.day,
                            (need.site,),
                            detail=d.reason,
                        )
                    )
        return Question("S03", self.day, need.site, tuple(matters)), tuple(records)


def read(c, store, snapshot, *, day, cutoff=None):
    pages = frames(c, store, snapshot, through=cutoff[0] if cutoff else None)
    return Authority(project(c, snapshot, pages, day=day, cutoff=cutoff), day)
