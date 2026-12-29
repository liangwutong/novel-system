"""K04. Private consequences of a signed result. No action or emotion is generated here."""

from dataclasses import dataclass, replace

from novel.core.material import Citation
from novel.core.material.model import check, number
from novel.memory.continuity import long
from novel.memory.search import View
from novel.planning import consequences, impact, parties, timelines
from novel.planning import volume as volumes
from novel.planning.book.protocol import project
from novel.planning.consequences.archive import Trace
from novel.planning.design import Design, Trial


@dataclass(frozen=True, repr=False)
class Dependency:
    action: tuple[int, int]
    destination: str
    due: int
    recheck: int
    status: str
    source: Citation
    lock: str
    plan: int
    requirements: tuple
    received: tuple
    origin_lock: str
    results: tuple
    when: str


def reception(trace, heard):
    """One actor may hear only a fragment. A shared location is not a receipt."""
    evidence = []
    for person, words in heard:
        side = trace.people.get(person)
        matches = [k for k in side.knowledge if k.text == words and k.event] if side else []
        if not matches:
            return None
        evidence.append((person, matches[0]))
    return tuple(evidence)


@dataclass(frozen=True, repr=False)
class Review:
    scope: View
    history: long.Planning
    report: consequences.Report
    trace: Trace
    impacts: impact.Report
    positions: dict
    end: int

    @property
    def cause(self):
        return self.trace.event

    @property
    def results(self):
        return tuple(k for k, v in self.impacts.links.items() if self.cause.event in v)

    @property
    def affected(self):
        """Actual result users and participants worth reviewing, not assigned scenes."""
        index = self.impacts.index
        keys = {(self.report.plan.graph.version, i) for i in self.trace.downstream}
        for result in self.results:
            keys.update(point[:2] for point in index.users.get(result, ()))
        for actor in self.informed.union(self.trace.beneficiaries):
            keys.update(index.by_party.get(f"实体{actor}", ()))
        return tuple(sorted(keys.intersection(self.impacts.actions)))

    @property
    def informed(self):
        return frozenset(k for k, v in self.trace.people.items() if v.knowledge)

    @property
    def missing(self):
        return self.trace.people.keys() - self.informed

    @property
    def promises(self):
        # Agreements that have not yet gone through F02 are evidence to check, not new duties.
        archived = {p.source.event for p in self.history.promises}
        return tuple(p.source for p in self.history.outstanding) + tuple(
            e
            for e in self.history.chain.agreements
            if e.event not in archived and e.row.item.附项.性质 in ("约定", "承诺")
        )

    def response(self, person):
        """Return a witnessed action, never a guess about its cause or the person's feelings."""
        return next(
            (
                e
                for e in self.trace.people[person].effects
                if e not in self.history.chain.projection.unresolved
                and e.row.item.种类 in ("行动", "物件")
                and any(p.entity == person and p.role in ("主体", "交出方") for p in e.parties)
            ),
            None,
        )

    def due(self, key):
        check(key in self.impacts.actions and key in self.positions, "unknown_action")
        return self.positions[key]

    def route(self, key, *, heard=(), rights=(), consent=None, proofs=()):
        """An affected action is still pending. Only a proven invalid alternative set goes to F01."""
        due = self.due(key)
        s = self.scope.snapshot
        # At the inter-volume P03 handoff the previous F02 is already signed.
        if self.scope.role == "P03" and self.end == s.last_chapter:
            destination = "P03"
        else:
            destination = "F02" if due > self.end else "P07" if due == s.last_chapter + 1 else "P03"
        status = self.impacts.actions[key].status
        requirements = tuple(
            d
            for d in self.report.responsibilities.values()
            if (d.result.version, d.result.action) == key
        )
        received = reception(self.trace, heard)
        grants = [self.history.rights.get(r) for r in rights]
        agreed = consent is None or (
            consent.day == self.history.chain.day
            and consent.needs
            and all(m.kind == "同意" for m in consent.needs)
            and parties.assess(consent, proofs).ready
        )
        if self.impacts.stopped or self.impacts.overdue:
            status = "停止"
        elif status == "失效":
            destination, status = "F01", "重排"
        elif (
            received is None
            or any(not g or not g.allowed for g in grants)
            or not agreed
            or self.impacts.warnings
            or self.impacts.referrals
            or status != "满足"
        ):
            status = "待查"
        else:
            status = "复核" if destination == "F02" else "可规划"
        return Dependency(
            key,
            destination,
            due,
            min(due, self.end),
            status,
            self.cause.row.source,
            self.history.chain.receipt,
            s.plan,
            requirements,
            received or (),
            self.history.chain.frames[self.cause.chapter - 1].receipt,
            self.results,
            self.impacts.index.graphs[key[0]].actions[key[1]].最迟核对处,
        )

    def protected(self, through, *, until=None):
        """An earlier preparation can be mandatory even for a much later undertaking."""
        head = self.scope.cutoff
        number(through, head)
        check(through <= self.report.plan.layout.ends[-1], "outside_book")
        if until is not None:
            number(until)
        book = self.report.plan
        timed = {
            r.id
            for r in book.graph.memory.records
            if r.day is not None and until is not None and r.day <= until
        }
        return tuple(
            x.要求号
            for x in book.proposal.要求落实表
            if (d := self.report.responsibilities.get(x.要求号))
            and d.status != "已兑现"
            and (
                x.止章 <= through
                or x.要求号 in timed
                or any(head < i <= through for i in x.准备章位)
                or self.positions.get((d.result.version, d.result.action), x.止章) <= through
            )
        )

    def schedule(self, terms):
        """Rebuild the H10 trial with D09 placements and the actual locked prefix."""
        b = self.report.plan
        chain = self.history.chain
        s = self.scope.snapshot
        proof = chain.last.request.payload["proof"]
        actual = tuple(self.report.actual.items())
        inputs = dict(
            snapshot=s,
            last_receipt=chain.receipt,
            locked=tuple(proof["words"][: s.last_chapter]),
            actual=actual,
            absent=tuple(i for i in b.graph.actions if i not in self.report.actual),
        )
        spec = dict(chapters=len(b.layout.chapters), target_chars=b.layout.target)
        p = project(b.proposal, b.graph, spec, prepare=True, **inputs)
        inputs.update(
            placements=p.placements,
            spans=tuple(e for e in p.spans if e.source in ("卷界", "要求落实")),
        )
        return Trial(b.graph, b.layout, terms, inputs)

    def skip(self, through, *, until=None, terms=None):
        if self.impacts.stopped or self.impacts.overdue:
            return "停止"
        if self.protected(through, until=until):
            return "保留行动"
        if self.impacts.failed:
            return "重排"
        if until is None and any(
            r.day is not None
            and r.id in self.report.responsibilities
            and self.report.responsibilities[r.id].status != "已兑现"
            for r in self.report.plan.graph.memory.records
        ):
            return "待查"
        if self.impacts.warnings or self.impacts.referrals or terms is None:
            return "待查"
        return "可省略" if self.schedule(terms).check() else "退排程"

    def specialties(self, *, reactions=False, elapsed=False):
        return tuple(k for k, needed in (("S07", reactions), ("S06", elapsed)) if needed)

    def design(
        self,
        engine,
        ticket,
        brief,
        *,
        reactions=False,
        elapsed: timelines.Materials | None = None,
        through=None,
        learning=None,
    ):
        """Reuse a registered H09 split. Keep S06 and S07 source restrictions intact."""
        cards = self.specialties(reactions=reactions, elapsed=elapsed is not None)
        if not cards:
            return None
        search = engine.inquiry.search
        parent = self.scope.task
        if elapsed is not None:
            check(
                elapsed.parent == parent
                and elapsed.search is search
                and elapsed.brief == brief
                and elapsed.schedule is not None,
                "wrong_schedule",
            )
            check(not self.protected(through, until=elapsed.day), "required_scene")
            check(
                not (self.impacts.failed or self.impacts.overdue or self.impacts.stopped),
                "invalid_schedule",
            )
            check(
                self.schedule(elapsed.schedule.terms).seal() == elapsed.schedule.seal(),
                "wrong_schedule",
            )
        reaction = consequences.Materials(
            search, parent, brief, event=self.cause.event, people=tuple(self.trace.people)
        )

        def load(c, node):
            self.fence(c, search, parent)
            card = node.data.get("卡号")
            check(node.role != "P05" or card in cards, "wrong_specialty")
            if card == "S07" or elapsed is None:
                return reaction(c, node)
            return elapsed.read(c, node)

        return Design(
            engine,
            parent,
            ticket,
            brief,
            read=load,
            trial=elapsed.trial if elapsed else None,
            learning=learning,
        )

    def fence(self, c, search, task):
        check(search.view(c, task, waiting=True) == self.scope, "changed_permission")
        return True


def _positions(v, report):
    ids = {a.行动.简称: i for i, a in v.graph.actions.items()}
    out = {
        (v.graph.version, ids[a.行动.简称]): ch.章号
        for ch in v.proposal.近期行动
        for a in ch.有序行动
    }
    b = v.book.graph
    upper = {a.行动.简称: i for i, a in b.actions.items()}
    for part in v.book.proposal.分卷草案:
        for a in part.关键行动:
            key = b.version, upper[a.行动.简称]
            out[key] = min(part.末章, report.index.due.get(key, part.末章))
    duties = {d.id: d for d in v.duties}
    for ch in v.proposal.近期行动:
        for match in ch.承接:
            d = duties[match.责任号]
            if d.kind == "承接":
                out[b.version, d.action] = ch.章号
    return out


def read(
    search,
    task,
    query,
    *,
    event,
    people=(),
    day=None,
    volume=None,
    needs=(),
    accounts=(),
    scene=None,
):
    """All paths use one planning grant. Keep N09 on the complete narrated prefix."""
    scope = search.db.read(lambda c: search.view(c, task))
    check(scope and scope.role in ("P03", "P07") and scope.allowed is None, "private_scope")
    h = long.for_task(
        search, task, query, day=day, volume=volume, scene=scene, needs=needs, accounts=accounts
    )
    s = scope.snapshot

    def build(c):
        check(search.view(c, task) == scope and h.snapshot == s, "changed_permission")
        v = volumes.results(c, s)
        full = consequences.read(c, search.store, s)
        check(v.book.graph.digest == full.plan.graph.digest, "changed_plan")
        n = impact.read(
            c, search.store, s, h.chain.receipt, chain=h.chain if day is None else None, plan=v
        )
        notes = tuple(
            x for x in scope.notes if x.recorded <= scope.cutoff and x.revision <= s.memory
        )
        report = replace(full, projection=h.chain.projection)
        trace = report.trace(event, people, notes=notes)
        unresolved = {e.event for e in h.chain.projection.unresolved}
        check(event not in unresolved, "unconfirmed_result")
        if unresolved:
            trace = replace(
                trace,
                people={
                    actor: replace(
                        side,
                        knowledge=tuple(k for k in side.knowledge if k.event not in unresolved),
                    )
                    for actor, side in trace.people.items()
                },
            )
        return Review(scope, h, report, trace, n, _positions(v, n), v.book.layout.ends[v.index - 1])

    return search.db.read(build)
