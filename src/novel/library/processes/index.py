"""Build C03 records from independently located literal passages, in source order."""

from collections import Counter
from dataclasses import replace

from novel.core.rights import Selection, Window
from novel.core.rights.policy import require
from novel.library.evidence import (
    Awareness,
    Description,
    Disclosure,
    Link,
    Member,
    Name,
    Process,
    Quote,
    Record,
    Relation,
)
from novel.library.evidence.checks import locate, validate
from novel.library.scenes import Group
from novel.library.verify import Item
from novel.library.verify.proof import exact

from .protocol import Path


def quotes(marks, parts, version):
    require(marks and all(exact(m, parts) for m in marks), "unresolved_quote")
    return tuple(Quote(version, m.段号, m.扩引 or m.原句) for m in marks)


def shares(a, b):
    return any(
        x.paragraph == y.paragraph and (x.text in y.text or y.text in x.text) for x in a for y in b
    )


def sample(lines, lengths):
    """Limit representative samples to their original paragraphs, never join their words."""
    return tuple(Window(n, 0, n, lengths[n - 1]) for n in sorted(set(lines)) if lengths[n - 1])


def verify(reviewer, kind, left, right, claim, anchors):
    ends = reviewer.records[left].quotes + reviewer.records[right].quotes
    paragraphs = sorted({q.paragraph for q in ends + anchors})
    first, last = paragraphs[0], paragraphs[-1]
    lengths = reviewer.lengths
    visible = Window(first, 0, last, lengths[last - 1])
    samples = ()
    if sum(lengths[first - 1 : last]) > 6000:
        samples = sample(paragraphs, lengths)
    case = Item(reviewer.version, kind, left, right, visible, visible, claim=claim, samples=samples)
    review = reviewer.run((case,))
    if not review.approved:
        return False
    proof = review.approved[0].verdict.依据
    return all(
        any(m.段号 == q.paragraph and (m.原句 in q.text or q.text in m.原句) for m in proof)
        for q in anchors
    )


class Index:
    """One publication candidate. All sequence numbers are edition-local and deterministic."""

    def __init__(self, reviewer, audit):
        self.audit = audit
        self.reviewer = reviewer
        self.version = reviewer.version
        self.counts = Counter()
        self.counts[Description] = max(
            (n for k, n in reviewer.records if k == "description"), default=0
        )
        self.paths = []
        self.descriptions = []
        self.pending = [f"缺章{g.first}-{g.last}" for g in reviewer.prepared.gaps]
        self.added = []
        self.proved = set()

    def add(self, data, proof, verified=True):
        self.counts[type(data)] += 1
        record = Record(self.counts[type(data)], data, proof, verified)
        self.added.append(record)
        return record

    def start(self, group, parts):
        self.proved.clear()
        self.added.clear()
        self.group = group
        self.parts = parts
        self.people = {}
        # Only a proof already available at this mention may affect a historical lookup.
        for link in self.audit.approved:
            if link.verdict.身份 != "同人":
                continue
            early, later = sorted((link.item.left[1], link.item.right[1]))
            q = self.reviewer.records["name", later].quotes[0]
            if q.paragraph not in parts:
                continue
            line = parts[q.paragraph][1]
            end = line.index(q.text) + len(q.text)
            if all(
                m.段号 < q.paragraph
                or (
                    m.段号 == q.paragraph
                    and line.index(m.扩引 or m.原句) + len(m.扩引 or m.原句) <= end
                )
                for m in link.verdict.依据
            ):
                self.people[later] = min(early, self.people.get(later, later))
        for n in sorted(self.people):
            old = self.people[n]
            self.people[n] = self.people.get(old, old)

    def finish(self):
        def original(r):
            data = r.data
            if isinstance(data, Name):
                data = data.model_copy(update={"person": self.people.get(r.number, r.number)})
            if isinstance(data, Relation):
                data = data.model_copy(
                    update={
                        "sender": self.people.get(data.sender, data.sender),
                        "recipient": self.people.get(data.recipient, data.recipient),
                    }
                )
            if isinstance(data, Description) and ("scene", data.object_id) in self.proved:
                # Publish only literal voice excerpts, not an unconfirmed style claim.
                scene = self.reviewer.records["scene", data.object_id].data
                quote = scene.speech or r.quotes[0].text
                return replace(
                    r,
                    data=Description(
                        target="scene",
                        object_id=data.object_id,
                        search=quote,
                        voice=quote,
                        revision="L02-literal",
                    ),
                    verified=True,
                )
            return replace(
                r, data=data, verified=(type(data).__name__.lower(), r.number) in self.proved
            )

        for r in self.group.records:
            if isinstance(r.data, Name) and ("scene", r.data.scene) in self.proved:
                self.proved.add(("name", r.number))
        for later, n in self.people.items():
            if ("name", later) in self.proved:
                self.proved.update(
                    (("name", n), ("scene", self.reviewer.records["name", n].data.scene))
                )
        base = tuple(
            row
            for r in self.group.records
            if not (
                isinstance((row := original(r)).data, Relation)
                and row.data.sender == row.data.recipient
            )
        )
        batch = base + tuple(self.added)
        area = self.group.responsibility
        review = self.reviewer
        segment = next(s for s in review.prepared.sections if s.covers(area))
        checked = locate(
            batch,
            Selection(review.grant, segment),
            self.parts,
            review.catalog,
            area,
            review.prepared,
        )
        validate({}, checked)
        return Group(area, batch)

    def path(self, question, batches, required):
        records = self.reviewer.records
        members = []
        links = []
        awareness = []
        disclosures = []
        gaps = []
        unresolved = []
        seen = set()
        process = None
        last = 0

        for visible, body, parts in batches:
            require(body.问题 == question, "wrong_question")
            gaps.extend(body.缺口)
            unresolved.extend(body.未决)
            last = visible.last
            for step in body.成员:
                proof = quotes(step.原段, parts, self.version)
                scene = records.get(("scene", step.场号))
                require(scene and all(shares((q,), scene.quotes) for q in proof), "wrong_scene")
                self.proved.add(("scene", step.场号))
                if step.事件号:
                    event = records.get(("event", step.事件号))
                    require(
                        event and event.data.scene == step.场号 and shares(proof, event.quotes),
                        "wrong_event",
                    )
                    self.proved.update((("event", event.number), ("name", event.data.actor)))
                    seen.add(event.number)
                require(
                    not step.结果 or any(step.结果 in q.text for q in proof), "unsupported_result"
                )
                if process is None:
                    process = self.add(Process(question=question), proof[:1])
                data = Member(
                    process=process.number,
                    position=len(members) + 1,
                    scene=step.场号,
                    event=step.事件号 or None,
                    when=step.时点 or None,
                    result=step.结果 or None,
                )
                members.append(self.add(data, proof))
        if not members:
            self.pending.append("未定位成员")
            return
        if set(required) - seen:
            gaps.append("未核中间行动")
        status = batches[-1][1].状态
        if status == "已有结果" and not any(m.data.result for m in members):
            gaps.append("未定位结果")
        if gaps:
            status = "开放"
            self.pending.extend(gaps)

        def at(n):
            require(1 <= n <= len(members), "unknown_member")
            return members[n - 1]

        def checked(kind, a, b, claim, proof):
            if gaps or not a.data.event or not b.data.event:
                return False
            return verify(
                self.reviewer, kind, ("event", a.data.event), ("event", b.data.event), claim, proof
            )

        prior = 0
        supplied = {}
        for _, body, parts in batches:
            supplied.update(parts)
            n = prior + len(body.成员)
            for edge in body.联系:
                require(edge.从 != edge.至 and max(edge.从, edge.至) <= n, "invalid_link")
                a, b = at(edge.从), at(edge.至)
                proof = quotes(edge.依据, supplied, self.version)
                require(shares(a.quotes, proof) and shares(b.quotes, proof), "unlocated_link")
                ok = checked(edge.性质, a, b, edge.说明, proof)
                if not ok:
                    self.pending.append("未核" + edge.性质)
                relation = {
                    "先后": "before",
                    "因果": "cause",
                    "呼应": "echo",
                    "回应": "response",
                    "解释": "reinterpret",
                }[edge.性质]
                links.append(
                    self.add(
                        Link(left=a.number, right=b.number, relation=relation, basis=edge.说明),
                        proof,
                        ok,
                    )
                )
            for note in body.获知:
                require(prior < note.成员 <= n, "unknown_member")
                m = at(note.成员)
                proof = quotes([note.引证], parts, self.version)
                name = records.get(("name", note.称号))
                require(
                    name and name.data.scene == m.data.scene and shares(m.quotes, proof),
                    "unknown_hearer",
                )
                ok = bool(
                    m.data.event
                    and verify(
                        self.reviewer,
                        "获知",
                        ("event", m.data.event),
                        ("name", name.number),
                        note.命题,
                        proof,
                    )
                )
                if ok:
                    self.proved.add(("name", name.number))
                    awareness.append(
                        self.add(
                            Awareness(
                                member=m.number,
                                person=self.people.get(name.number, name.number),
                                claim=note.命题,
                                source=note.来源,
                                layer=note.层次,
                                basis=note.引证.原句,
                                when=note.时点,
                                attitude=note.态度,
                            ),
                            proof,
                        )
                    )
                else:
                    self.pending.append("未核获知")
            for note in body.披露:
                require(
                    prior < note.成员 <= n and note.前号 <= len(disclosures), "unknown_disclosure"
                )
                m = at(note.成员)
                proof = quotes([note.引证], parts, self.version)
                require(shares(m.quotes, proof), "wrong_disclosure")
                old = disclosures[note.前号 - 1] if note.前号 else None
                ok = True
                if old:
                    before = next(r for r in members if r.number == old.data.member)
                    ok = old.verified and checked("解释", before, m, note.说法, old.quotes + proof)
                    if not ok:
                        self.pending.append("未核后证")
                disclosures.append(
                    self.add(
                        Disclosure(
                            member=m.number,
                            claim=note.说法,
                            scope=note.范围,
                            previous=old.number if old else None,
                        ),
                        proof,
                        ok,
                    )
                )
            prior = n
        self.paths.append(
            Path(
                question,
                status,
                last,
                tuple(members),
                tuple(links),
                tuple(awareness),
                tuple(disclosures),
                tuple(gaps),
                tuple(unresolved),
            )
        )

    def summary(self, target, number, body, stages, parts):
        if not body.阶段依据:
            self.pending.append("缺阶段引证")
            return
        basis = quotes(body.阶段依据, parts, self.version)
        exceptions = quotes(body.例外, parts, self.version) if body.例外 else ()
        proof = tuple(
            sorted(
                set(basis + exceptions),
                key=lambda q: (q.paragraph, parts[q.paragraph][1].find(q.text)),
            )
        )
        first, last = stages[0], stages[-1]
        claim = body.model_dump_json()
        ok = (
            not body.待补段
            and all(shares(stage.quotes, basis) for stage in stages)
            and verify(
                self.reviewer, "归纳", ("scene", first.number), ("scene", last.number), claim, proof
            )
        )
        if not ok:
            self.pending.append("阶段依据不足")
        record = self.add(
            Description(
                target=target,
                object_id=number,
                search=" ".join((body.概览, *body.题材候选)),
                voice=body.声音特征,
                revision="L02-1",
            ),
            proof,
            ok,
        )
        self.descriptions.append(record)
