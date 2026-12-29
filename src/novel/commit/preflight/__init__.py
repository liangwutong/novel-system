"""Admission for a single chapter lock. This service never publishes text or consumes permits."""

from dataclasses import dataclass, field, replace

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.planning import bounds, chapter, joint
from novel.planning.book.materials import specification
from novel.planning.book.protocol import project
from novel.planning.joint import bridge
from novel.verify import review, titles
from novel.verify.ending import Verdict
from novel.verify.review.ledger import Chain
from novel.workflow import graph

from . import constraints, events, writing
from .volume import verify as verify_volume


@dataclass(frozen=True)
class Result:
    status: str
    request: Request | None = None
    conflict: bounds.Conflict | None = None
    reasons: tuple = ()
    limits: tuple = ()


@dataclass(frozen=True, repr=False)
class State:
    plan: chapter.Adopted
    review: review.Report
    title: titles.Approved
    volume: titles.Approved
    terminal: Verdict | None
    writers: tuple[str, ...]
    problem: bounds.Problem
    evidence: dict[tuple[int, int], tuple[int, ...]]
    terms: joint.Terms | None = None
    scene_days: tuple[tuple[int, int], ...] = ()
    time_start: int | None = field(default=None, kw_only=True)
    scene_views: tuple[tuple[int, int, str, str], ...] = ()
    local_evidence: dict[tuple[int, int], tuple[int, ...]] = field(default_factory=dict)

    pointed: tuple = ()
    active_aliases: dict = field(default_factory=dict)
    dispatches: dict[int, int] = field(default_factory=dict)

    @property
    def graph(self):
        return self.plan.position.volume.book.graph

    @property
    def candidate(self):
        return self.review.aggregate.candidate

    @property
    def size(self):
        return len(self.graph.actions)


def _restore(c, book, key):
    row = c.execute(
        "SELECT * FROM chapter_preflights WHERE book_id=? AND request_id=?", (book, key)
    ).fetchone()
    if not row:
        return None
    req = Request.from_bytes(row["request"])
    check(
        req.book_id == book
        and req.request_id == key
        and req.task_id == row["task_id"]
        and req.expected.snapshot_id == row["snapshot_id"]
        and req.fingerprint == row["fingerprint"]
        and req.expected.last_chapter + 1 == row["chapter"]
        and req.payload.get("writer") == row["writer"],
        "changed_preflight",
    )
    return req


def _history(c, s, plan):
    return locked_prefix(c, s, plan.position.volume.book, plan.start_receipt)


def locked_prefix(c, s, book, parent_receipt):
    """The last lock has the complete prefix. Bind it to the actual receipt, never to a draft."""
    if not s.last_chapter:
        check(parent_receipt == book.graph.memory.receipt, "wrong_opening_receipt")
        return (), ()
    row = c.execute(
        """SELECT r.receipt_id,r.request_id,r.input_sha256
        FROM chapters ch JOIN receipts r USING(book_id,receipt_id)
        WHERE ch.book_id=? AND ch.chapter_no=? AND r.operation='lock'""",
        (s.book_id, s.last_chapter),
    ).fetchone()
    check(row and str(row["receipt_id"]) == parent_receipt, "wrong_parent")
    req = _restore(c, s.book_id, row["request_id"])
    check(
        req
        and req.fingerprint == row["input_sha256"]
        and req.expected.last_chapter + 1 == s.last_chapter,
        "changed_parent",
    )
    proof = req.payload["proof"]
    check(
        proof["counter"] == "正文1" and proof["plan"] == book.graph.version, "history_needs_recheck"
    )
    return proof["words"][: s.last_chapter], proof["actual"]


class Preflight:
    def __init__(self, release, comparison, report, title, *, terminal=None, terms=None):
        self.release, self.comparison, self.report = release, comparison, report
        self.title, self.terminal = title, terminal
        self.terms = terms
        self.db, self.store, self.service = release.db, release.store, release.service
        self.snapshot, self.book = release.snapshot, release.book
        check(
            comparison.db is self.db
            and comparison.snapshot == self.snapshot
            and comparison.parent == report.candidate.parent
            and (
                not terminal
                or (
                    terminal.comparison is comparison
                    and terminal.report is report
                    and terminal.title == title
                )
            ),
            "wrong_preflight_scope",
        )

    def _refresh(self):
        check(self.report.passed and self.comparison.confirm(self.report), "stale_comparison")

    def _read(self, c):
        s, b, r = self.snapshot, self.book, self.report
        check(graph.head(c, b) == s and self.comparison.fence(c, r), "stale_comparison")
        plan = chapter.results(c, s)
        check(
            plan.task == r.candidate.parent
            and not c.execute(
                "SELECT 1 FROM chapter_rebuilds WHERE book_id=? AND original=?",
                (b, plan.position.task),
            ).fetchone(),
            "stale_chapter_plan",
        )
        chain = Chain(c, self.store, s, plan.task)
        item = chain.result()
        draft = item.aggregate.candidate
        check(
            item.passed and draft == r.candidate and item.aggregate.digest == r.extract,
            "ordinary_not_passed",
        )
        volume = plan.position.volume
        heading = self.title
        check(
            titles.confirm(c, s, heading)
            and heading.kind == "chapter"
            and heading.number == draft.chapter
            and heading.candidate == draft.version.text.sha256,
            "wrong_title",
        )
        vols = [
            v for v in titles.directory(c, b) if v.kind == "volume" and v.number == volume.index
        ]
        check(
            len(vols) == 1 and titles.ledger.published_volume(c, s, vols[0], volume),
            "wrong_volume_title",
        )
        check(bool(plan.permit) == bool(self.terminal), "wrong_terminal_scope")
        verdict = self.terminal.fence(c) if self.terminal else None
        groups = ()
        if "segments" in draft.manifest:
            from novel.verify import coverage

            groups = coverage.groups(c, self.store, s, draft)
        writers = writing.verify(c, self.release, draft, groups=groups)
        locked, previous = _history(c, s, plan)
        support, local, pointed, active = {}, {}, [], {}
        dispatches = {}
        actual = previous + events.observed(
            c,
            s,
            plan,
            chain,
            verdict,
            evidence=support,
            local_evidence=local,
            pointed=pointed,
            active=active,
            dispatches=dispatches,
        )
        verify_volume(c, s, plan, chain, actual, support, local)
        book = volume.book
        # The effective extraction covers every paragraph. Only proof-backed arrivals
        # consume a slot. Unfulfilled preparatory steps remain in the unwritten suffix.
        landed = dict(actual)
        absent = tuple(i for i in book.graph.actions if i not in landed)
        spec = specification(
            c.execute(
                "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (b,)
            ).fetchone()
        )
        p = project(
            book.proposal,
            book.graph,
            spec,
            prepare=True,
            actual=actual,
            absent=absent,
            locked=locked,
            snapshot=s,
            scope="锁章",
            last_receipt=plan.start_receipt,
            candidate=draft.text,
        )
        check(
            p.layout == book.layout
            and p.candidate == draft.chars
            and p.candidate_sha256 == draft.version.text.sha256,
            "changed_measurement",
        )
        state = State(
            plan,
            item,
            heading,
            vols[0],
            verdict,
            writers,
            p,
            support,
            local_evidence=local,
            pointed=tuple(sorted(pointed)),
            active_aliases=active,
            dispatches=dispatches,
        )
        terms = bridge.read("E08", book.graph, p, state, self.terms)
        bridge.continuity(c, "E08", b, plan.graph.version, terms)
        # Use the same verified, post-repair paragraph ranges as V02. Never
        # carry one scene's viewpoint across an assembled scene boundary.
        scenes = plan.proposal.场次与候选材料编号
        views = []
        for g in groups:
            keys = {x.视角 for x in scenes[g.unit.first - 1 : g.unit.last]}
            if len(keys) == 1:
                views.append((g.first, g.last, keys.pop(), g.viewpoint))
        if not groups and len({x.视角 for x in scenes}) == 1:
            views.append(
                (
                    1,
                    len(draft.version.paragraphs),
                    scenes[0].视角,
                    draft.manifest["calls"][0]["viewpoint"],
                )
            )
        return replace(
            state,
            terms=terms,
            scene_days=tuple((g.last, g.moment) for g in groups),
            time_start=max(
                (g.first for g in groups if scenes[g.unit.first - 1].time_cut),
                default=1 if scenes[0].time_cut else None,
            ),
            scene_views=tuple(views),
        )

    def _request(self, state, n, key, proof):
        d, t, r = state.candidate, state.terminal, self.report
        constraints.verify(state.problem, state.size, proof, graph=state.graph, terms=state.terms)
        data = dict(
            parent_receipt=state.problem.last_receipt,
            plan=state.plan.receipt,
            final=(d.chapter, 1, d.version.text.sha256),
            writer=d.writer,
            revision=d.revision,
            candidate=fingerprint(d.manifest),
            writers=state.writers,
            changes=state.review.aggregate.digest,
            review=(state.review.receipt, state.review.digest),
            overlap=r.digest,
            sources=tuple((x.version, x.batch, x.build, x.stamp) for x in r.external.checked),
            title=state.title.digest,
            volume=state.volume.digest,
            terminal=dict(receipt=t.receipt, digest=t.digest, permit=t.permit) if t else None,
            proof=proof,
        )
        if state.evidence or state.local_evidence:
            data["result_proof"] = fingerprint(
                [sorted(state.evidence.items()), sorted(state.local_evidence.items())]
            )
        if state.pointed:
            data["pointed"] = state.pointed
        if state.dispatches:
            data["dispatches"] = sorted(state.dispatches.items())
        if state.scene_days:
            data["scene_days"] = state.scene_days
        if state.time_start is not None:
            data["time_start"] = state.time_start
        return Request(self.book, "planning", n, key, self.snapshot, data, branch=d.branch)

    def prepare(self, request_id):
        self._refresh()
        state = self.db.read(self._read)
        result = constraints.decide(state.problem, state.size, graph=state.graph, terms=state.terms)
        if not result.proof:
            return Result(
                result.status,
                conflict=result.conflict,
                reasons=result.reasons,
                limits=state.problem.length_rules,
            )
        b, s = self.book, self.snapshot

        def save(c):
            old = _restore(c, b, request_id)
            n = (
                old.task_id
                if old
                else c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[
                    0
                ]
            )
            req = self._request(state, n, request_id, result.proof)
            if old:
                check(old == req, "changed_preflight")
                self.fence(c, req)
                return old
            check(
                self._request(self._read(c), n, request_id, result.proof) == req,
                "changed_preflight",
            )
            d = state.candidate
            graph.add(
                c,
                b,
                "planning",
                (graph.Task(n, "check", s.snapshot_id, "锁章预检", "lock", chapter=d.chapter),),
            )
            c.execute(
                """INSERT INTO chapter_preflights(book_id,request_id,task_id,chapter,writer,snapshot_id,fingerprint,request)
                         VALUES(?,?,?,?,?,?,?,?)""",
                (
                    b,
                    request_id,
                    n,
                    d.chapter,
                    d.writer,
                    s.snapshot_id,
                    req.fingerprint,
                    req.to_bytes(),
                ),
            )
            return req

        return Result("可行", self.db.write(save))

    def restore(self, request_id):
        """Lookup only. An already published request must survive advancement of the book head."""
        req = self.db.read(lambda c: _restore(c, self.book, request_id))
        check(req, "unknown_preflight")
        return req

    def confirm(self, req):
        self._refresh()
        return self.db.read(lambda c: self.fence(c, req))

    def fence(self, c, req):
        saved = _restore(c, self.book, req.request_id)
        check(saved and saved.fingerprint == req.fingerprint, "changed_preflight")
        task = graph.current(c, self.book, req.task_id)
        check(
            task["acceptance"] == "lock"
            and task["state"] in ("ready", "running")
            and task["chapter"] == self.snapshot.last_chapter + 1
            and graph.valid(c, task),
            "stale_preflight",
        )
        live = self._read(c)
        check(
            self._request(live, req.task_id, req.request_id, req.payload.get("proof")) == req,
            "changed_preflight",
        )
        return live
