"""G02. Edition-local proposals, blind reading, evidence comparison and split projection."""

import json
from collections import defaultdict
from dataclasses import asdict, replace
from itertools import pairwise

from novel.core.material import RecordRef
from novel.core.rights import Action, Selection, Use, Window, authorize
from novel.core.rights.policy import fingerprint, positive, require
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.library.evidence import Record
from novel.library.evidence.checks import excerpts
from novel.prompts import RoundKey
from novel.prompts.compile import Block, External
from novel.prompts.compile.model import canonical

from .proof import exact, impact, project, supported
from .protocol import Audit, Decision, Finding, Initial, Item
from .work import Work

__all__ = ["Verifier", "Audit", "Item", "Finding", "Initial", "Decision"]
_TYPES = {
    "身份": ("name", "name"),
    "边界": ("scene", "scene"),
    "因果": ("event", "event"),
    "解释": ("event", "event"),
    "获知": ("event", "name"),
    "归纳": ("scene", "scene"),
    "回应": ("event", "event"),
    "呼应": ("event", "event"),
    "先后": ("event", "event"),
}


def _key(r):
    return type(r.data).__name__.lower(), r.number


class Verifier:
    def __init__(self, scenes, receiver, *, gateway=None, profiles=None):
        self.gw = gateway or scenes.gw
        require(
            self.gw.service is scenes.service
            and self.gw.authority.reader is scenes.reader
            and receiver.role == "L03",
            "annotation_scope",
        )
        self.work = Work(self.gw)
        self.reader, self.grant = scenes.reader, scenes.grant
        self.catalog = scenes.prepared.edition.catalog
        self.lengths = tuple(line.length for line in self.catalog.lines)
        self.version = scenes.prepared.version
        self.use = Use(self.grant.subject, self.work.book, "summary", Action.ANNOTATE, receiver)
        self.profiles = profiles or {}
        report = scenes.run()
        require(report.groups and not report.gaps, "incomplete_scenes")
        self.prepared = scenes.prepared
        self.annotations = report.annotations
        self.groups = report.groups
        self.records = {_key(r): r for g in self.groups for r in g.records}
        self.names = defaultdict(list)
        for (kind, n), r in self.records.items():
            if kind == "name":
                q = r.quotes[0]
                self.names[q.paragraph].append((n, q.text))

    def _allow(self, w):
        require(any(s.covers(w) for s in self.prepared.sections), "outside_selection")
        self.reader.authority.require_active((self.grant,))
        authorize(self.grant, self.use, w, self.reader.now())

    def candidates(self, *, cutoff=None):
        """Local same-name and surname checks, plus neighboring scenes. No identity inference."""
        limit = len(self.lengths) if cutoff is None else cutoff
        positive(limit)
        require(limit <= len(self.lengths), "outside_edition")
        proposals = []
        for group in self.groups:
            area = group.responsibility
            end = min(area.last, limit)
            if end < area.first:
                continue
            while not self.lengths[end - 1]:
                end -= 1

            def propose(kind, left, right, area=area, end=end):
                begin = min(q.paragraph for r in (left, right) for q in r.quotes)
                last = max(q.paragraph for r in (left, right) for q in r.quotes)
                if last - begin > 8:
                    return

                def window(pad):
                    lo = max(area.first, begin - pad)
                    hi = min(end, last + pad)
                    while not self.lengths[lo - 1]:
                        lo += 1
                    while not self.lengths[hi - 1]:
                        hi -= 1
                    return Window(
                        lo,
                        area.start if lo == area.first else 0,
                        hi,
                        area.end if hi == area.last else self.lengths[hi - 1],
                    )

                visible, bounds = window(1), window(3)
                self._allow(bounds)
                proposals.append(Item(self.version, kind, _key(left), _key(right), visible, bounds))

            recent = {}
            previous_action = None
            adjacent = []
            for record in group.records:
                if any(q.paragraph > end for q in record.quotes):
                    continue
                kind, _ = _key(record)
                if kind == "name":
                    name = record.data.original
                    for previous in dict.fromkeys((recent.get(name), recent.get(name[0]))):
                        if previous:
                            propose("身份", previous, record)
                    recent[name] = recent[name[0]] = record
                if kind == "event":
                    event = record.data
                    if (
                        previous_action
                        and previous_action.scene != event.scene
                        and previous_action.actor != event.actor
                        and (previous_action.target, previous_action.choice)
                        == (event.target, event.choice)
                    ):
                        propose(
                            "身份",
                            self.records["name", previous_action.actor],
                            self.records["name", event.actor],
                        )
                    previous_action = event
                if kind == "scene":
                    adjacent.append(record)
            for left, right in pairwise(adjacent):
                propose("边界", left, right)
        return tuple(dict.fromkeys(proposals))

    def _parts(self, window, samples=()):
        selections = tuple(Selection(self.grant, w) for w in samples or (window,))
        reading = self.reader.prepare(self.use, selections)
        return {n: p for c in reading.citations for n, p in excerpts(c).items()}

    def _validate(self, item):
        require(type(item) is Item and item.version == self.version, "wrong_edition")
        self.catalog.check_window(item.visible)
        self.catalog.check_window(item.bounds)
        require(
            item.bounds.covers(item.visible)
            and any(g.responsibility.covers(item.bounds) for g in self.groups),
            "outside_scope",
        )
        self._allow(item.bounds)
        require(
            item.kind in _TYPES and (item.left != item.right or item.kind == "归纳"), "invalid_pair"
        )
        require(type(item.claim) is str and type(item.samples) is tuple, "bad_claim")
        if item.samples:
            require(
                item.claim.strip()
                and item.kind != "身份"
                and not item.missing
                and all(type(w) is Window and item.visible.covers(w) for w in item.samples)
                and all(a.last < b.first for a, b in pairwise(item.samples)),
                "bad_samples",
            )
        require(
            type(item.missing) is tuple
            and all(
                type(n) is int and item.bounds.first <= n <= item.bounds.last for n in item.missing
            ),
            "invalid_missing",
        )
        parts = self._parts(item.visible, item.samples)
        for key, kind in zip((item.left, item.right), _TYPES[item.kind], strict=True):
            require(
                type(key) is tuple
                and len(key) == 2
                and key[0] == kind
                and type(key[1]) is int
                and key in self.records,
                "unknown_endpoint",
            )
            for q in self.records[key].quotes:
                require(q.paragraph in parts and q.text in parts[q.paragraph][1], "late_endpoint")

        left, right = self.records[item.left], self.records[item.right]
        if item.kind in ("边界", "解释"):
            require(left.number < right.number, "wrong_order")
        if item.kind == "边界":
            require(left.number + 1 == right.number, "not_adjacent")

    def _ask(self, item, pin, visible, step, initial=None, correction=None):
        mode = "verify" if initial is not None else "initial"
        key = RoundKey("L03", mode)
        profile = self.profiles.get(key)
        schema = ReplySchema(
            key, Decision if initial else Initial, route=self.gw.route_for(key, profile)
        )
        req = self.work.request(pin, mode + str(step), {"window": asdict(visible)})
        blocks = []

        def add(slot, text):
            blocks.append(
                Block(
                    slot,
                    text,
                    RecordRef(self.work.book, "核验", req.task_id, len(blocks) + 1),
                    "anonymous",
                )
            )

        add("版本", "同一版原文。以段号和逐字原句定位，重复时附唯一扩引，否则扩引留空。")
        add(
            "范围",
            f"原段{visible.first}至{visible.last}，首段从码点{visible.start}起，末段取到码点{visible.end}前。段号从首段所列数字顺数，空行也计数。",
        )
        add(
            "邻段",
            "只用所示原段。缺段只报必需的相邻段号，听者无明证留空，不把转述当作亲历。原称按原句填写，所指只写引句内的对应原称或对象，不能确定留空。",
        )
        if item.samples:
            blocks[1] = replace(
                blocks[1],
                text="原段按下列独立范围依次呈现。各范围按所列起段顺数，不补写间隔。"
                + canonical([(w.first, w.last) for w in item.samples]),
            )
        if initial is not None:

            def target(k):
                record = self.records[k]
                return dict(
                    类别=k[0],
                    定位=[(q.paragraph, q.text) for q in record.quotes],
                    原称=getattr(record.data, "original", ""),
                )

            candidate = dict(候选号=1, 核对=item.kind, 甲=target(item.left), 乙=target(item.right))
            if item.claim:
                candidate["待核说法"] = item.claim
            if correction:
                candidate["修订"] = [m.model_dump() for m in correction.修订]
            add("初读结果", initial.model_dump_json())
            add(
                "候选索引",
                canonical(candidate)
                + "。身份项判同人、异人或待辨，其余填非身份。修改后再核时给最小替换引句，牵连项填本次受影响段号，其余留空。可采用时仍缺留空。",
            )
        job = Job(
            req,
            schema,
            tuple(blocks),
            self.use.receiver,
            "summary",
            "原作标注",
            visible.last,
            0,
            step=step,
            external=External(
                self.reader,
                self.use,
                tuple(Selection(self.grant, w) for w in item.samples or (visible,)),
            ),
            profile=profile,
        )
        return self.work.send(job, lambda d: initial is None or d.候选号 == 1)

    def _verify(self, item):
        payload = asdict(item)
        if not item.claim and not item.samples:
            del payload["claim"], payload["samples"]
        pin = fingerprint(payload)
        visible = item.visible
        missing = item.missing
        spent = 0
        while True:
            if missing:
                visible, spent, issue = self.work.expand(
                    pin,
                    self.use.receiver,
                    visible,
                    item.bounds,
                    self.lengths,
                    missing,
                    spent,
                    allow=self._allow,
                    profile=self.profiles.get(RoundKey("B03", "L03")),
                )
                if issue:
                    return Finding(item, visible, issue)
            initial = self._ask(item, pin, visible, 1 + spent)
            parts = self._parts(visible, item.samples)
            if not all(
                exact(o.依据, parts)
                and o.原称 in o.依据.原句
                and all(
                    any(name in text for _, text in parts.values()) for name in (*o.在场者, *o.听者)
                )
                for o in initial.观察
            ):
                return Finding(item, visible, "unresolved_quote", initial)
            missing = tuple(initial.缺段)
            if not missing:
                break
            if (
                item.samples
                or spent >= 2
                or any(not item.bounds.first <= n <= item.bounds.last for n in missing)
            ):
                return Finding(item, visible, "insufficient", initial)
        correction = None
        for step in (1, 2):
            answer = self._ask(item, pin, visible, step, initial, correction)
            if not all(exact(m, parts) for m in (*answer.依据, *answer.修订)) or not all(
                n in parts for n in answer.牵连项
            ):
                reason = "unresolved_quote"
            elif answer.结论 == "修改后再核" and answer.修订 and not correction:
                correction = answer
                continue
            elif supported(
                item.kind, self.records[item.left], self.records[item.right], initial, answer
            ):
                reason = "accepted"
            else:
                reason = "insufficient"
            return Finding(item, visible, reason, initial, answer, correction)

    def _audit(self, findings):
        names = set()
        for f in findings:
            for n, (_, line) in self._parts(f.window, f.item.samples).items():
                names.update(i for i, text in self.names.get(n, ()) if text in line)
        rows = self.work.db.read(
            lambda c: c.execute(
                "SELECT outputs FROM receipts WHERE book_id=? AND operation='withdraw_identity'",
                (self.work.book,),
            ).fetchall()
        )
        affected = set()
        for row in rows:
            refs = {(kind, n) for _, kind, n, _ in json.loads(row["outputs"])}
            if any(kind == "name" and n in names for kind, n in refs):
                affected.update(refs)
        return project(findings, sorted(names), affected)

    def run(self, items):
        items = tuple(items)
        for item in items:
            self._validate(item)
        return self._audit(tuple(self._verify(i) for i in dict.fromkeys(items)))

    def withdraw(self, audit, mention, *, related=()):
        positive(mention)
        key = ("name", mention)
        require(
            any(
                f.item.kind == "身份"
                and f.verdict.身份 == "同人"
                and key in (f.item.left, f.item.right)
                for f in audit.approved
            ),
            "unknown_merge",
        )
        for f in audit.approved:
            self._validate(f.item)
        records = self.records.copy()
        for record in related:
            require(
                type(record) is Record
                and record.quotes
                and all(q.version == self.version for q in record.quotes)
                and _key(record) not in records,
                "wrong_reference",
            )
            positive(record.number)
            records[_key(record)] = record
        self.work.withdraw(mention, impact(records, mention))
        return self._audit(audit.approved + audit.pending)
