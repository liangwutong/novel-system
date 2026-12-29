"""H06. One optional independent direction at a book or volume opening."""

from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch.structured import submit
from novel.learning.compose import KeepOriginal
from novel.planning import actions, book, volume
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import learning
from .learning import Examples
from .protocol import position_bias

__all__ = ["Alternatives", "Examples"]


class Alternatives:
    def __init__(self, plan, desk, *, terms=None, restricted=(), reversals=()):
        check(
            type(plan) in (book.BookPlan, volume.VolumePlan) and desk.service is plan.service,
            "not_opening",
        )
        self.plan, self.desk = plan, desk
        self.module = book if plan.card == "P01" else volume
        self.terms = terms
        self.restricted = restricted
        self.biased = position_bias(reversals)
        self.key = None

    def history(self, c):
        return (
            book.history(c, self.plan.book)
            if self.module is book
            else volume.ledger.history(c, *self.key)
        )

    def next_task(self):
        return self.plan.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.plan.book,)
            ).fetchone()[0]
        )

    def _opening(self):
        p = self.plan
        turns = p.db.read(self.history)
        source = next(
            (n for n, t in enumerate(turns, 1) if t.scope["mode"] in ("main", "merge")), None
        )
        check(source, "initial_plan_required")
        if self.module is book and book._future_only(turns[source - 1]):
            # D09 owns the diagnostic, its optional reread and the single bounded revision.
            # Stop before the ordinary review, including when reopening a later ballot.
            while len(turns) == source or (
                turns[-1].scope.get("diagnose") and turns[-1].decision["next"] in ("read", "replan")
            ):
                (step,) = p.schedule()
                p.execute(step)
                turns = p.db.read(self.history)
            revised = next((n for n, t in enumerate(turns, 1) if t.scope["mode"] == "replan"), None)
            check(
                revised
                and turns[revised - 2].scope.get("diagnose")
                and turns[revised - 2].scope["source"]
                == turns[revised - 1].scope["source"]
                == source,
                "joint_pending",
            )
            source = revised
        if self.module is volume and volume.local_conditions(turns[source - 1]):
            if len(turns) == source:
                (step,) = p.schedule()
                p.execute(step)
                turns = p.db.read(self.history)
            revised = turns[source]
            check(
                revised.scope.get("restate")
                and revised.scope["source"] == source
                and revised.decision["next"] == "review",
                "joint_pending",
            )
            source += 1
        check(not any(t.scope["mode"] == "replan" for t in turns[source:]), "initial_plan_required")
        original = turns[source - 1]
        check(original.scope["basis"] == self.inputs.basis and original.version, "changed_opening")
        if self.module is book:
            check(original.decision["next"] != "pending", "joint_pending")
        return source, original

    def request(self):
        p = self.plan
        i = self.inputs = p._inputs()
        self.key = p.book, i.parent
        self.source, original = self._opening()
        self.original = original
        g = p.db.read(lambda c: actions.load(c, i.snapshot, original.version))
        self.topic = learning.topic(p, i, g, self.ref(self.source), self.restricted, original.value)
        return learning.release(p, self.desk, self.topic, self.next_task)

    def ref(self, n):
        return (
            RecordRef(self.plan.book, "全书轮", n, 1)
            if self.module is book
            else RecordRef(self.plan.book, "卷方案轮", n, self.inputs.parent)
        )

    def enroll(self, name, tasks, packet, write, edges=()):
        p = self.plan
        req = Request(
            p.book,
            "planning",
            self.inputs.parent,
            f"{name}_{self.inputs.parent}",
            self.inputs.snapshot,
            dict(packet=packet, tasks=[x.id for x in tasks]),
        )

        def attach(c, now):
            graph.add(c, p.book, req.run_id, tasks, edges)
            write(c)
            return Change(
                now,
                (RecordRef(p.book, name, tasks[-1].id, 1),),
                successors=tuple(t.id for t in tasks),
            )

        p.gateway.committer.apply(
            name, req, guard=p.service.guard(p._claim(req.task_id), req), write=attach
        )

    def insert(self, c, step, task, scope, packet):
        data = task, canonical(scope), packet
        if self.module is book:
            c.execute(
                "INSERT INTO book_plan_steps VALUES(?,?,?,?,?,?)",
                (self.plan.book, step, self.inputs.snapshot.memory, *data),
            )
        else:
            c.execute("INSERT INTO volume_steps VALUES(?,?,?,?,?,?)", (*self.key, step, *data))

    def _review(self):
        p = self.plan
        for _ in range(2):
            if p.status() not in ("review", "read"):
                break
            (step,) = p.schedule()
            p.execute(step)

    def _row(self, c):
        return c.execute(
            "SELECT * FROM alternative_rounds WHERE book_id=? AND parent=?", self.key
        ).fetchone()

    def _alternate(self, raw, read):
        p = self.plan
        row = p.db.read(self._row)
        check(
            not row
            or (
                row["origin"] == self.original.ref
                and row["source"] == self.source
                and row["scope"] == self.topic.scope(self.desk.access(self.topic))
            ),
            "changed_opening",
        )
        examples = read(raw)
        check(type(examples) is Examples, "reading_required")
        if row:
            task, version = row["task_id"], row["version"]
        else:
            if not examples.offers:
                return None
            task = self.next_task() + 1
            version = p.db.read(
                lambda c: c.execute(
                    "SELECT max(version)+1 FROM action_candidates WHERE book_id=?", (p.book,)
                ).fetchone()[0]
            )
        turns = p.db.read(self.history)
        step = next(
            (n for n, x in enumerate(turns, 1) if x.scope["mode"] == "alternate"), len(turns) + 1
        )
        try:
            pkg, ledger, sources = learning.package(self, raw, examples, task, version, step)
        except KeepOriginal:
            check(not row, "reading_changed")
            return None
        job = pkg.job
        gw = p.gateway
        packet = gw.prepare_target(job).frozen.fingerprint
        if not row:
            reviewer = task - 1
            snap = self.inputs.snapshot.snapshot_id
            root = self.inputs.parent
            scope = self.topic.scope(self.desk.access(self.topic))
            self.enroll(
                "alternate_open",
                (
                    graph.Task(reviewer, "check", snap, "复核读例", "W01", parent=root),
                    graph.Task(
                        task, "plan", snap, "独立构思", "alternate", parent=root, optional=True
                    ),
                ),
                packet,
                lambda c: c.execute(
                    "INSERT INTO alternative_rounds VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        *self.key,
                        scope,
                        self.source,
                        self.original.ref,
                        reviewer,
                        task,
                        packet,
                        version,
                    ),
                ),
                (graph.Edge(task, reviewer),),
            )
            row = p.db.read(self._row)
        check(row["packet"] == packet, "reading_changed")
        if step <= len(turns):
            check(
                turns[step - 1].version == version and p._lookup(step)["task_id"] == task,
                "wrong_alternate",
            )
        else:
            check(ledger.stage(pkg) == packet, "reading_changed")
            reviewer = row["reviewer"]
            if p.db.read(lambda c: graph.current(c, p.book, reviewer)["state"]) != "done":
                review = gw.approval.prepare(
                    gw,
                    replace(job.request, task_id=reviewer, request_id=f"wa_{reviewer}"),
                    (job,),
                    limits=Block(
                        "限制",
                        "原段只供阅读，保留本书边界。",
                        self.topic.choice.source,
                        scope="private",
                    ),
                    basis=replace(self.topic.choice, slot="私有依据"),
                    profile=self.desk.review_profile,
                )
                review.run(gw, p._claim)
            verdict = p.db.read(
                lambda c: c.execute(
                    "SELECT decision FROM send_reviews WHERE book_id=? AND target_task=? AND packet=?",
                    (p.book, task, packet),
                ).fetchone()
            )
            check(verdict, "missing_review")
            if verdict[0] != "可发送":
                if p.db.read(lambda c: graph.current(c, p.book, task)["state"]) != "done":
                    p.db.write(lambda c: graph.skip(c, p.book, task, "empty"))
                return None
            check(ledger.ready(pkg) == packet, "reading_changed")
            scope = dict(
                mode="alternate",
                basis=self.inputs.basis,
                provider=job.receiver.provider,
                version=version,
            )
            evaluated = None

            def validate(value):
                nonlocal evaluated
                try:
                    evaluated = p.db.read(
                        lambda c: self.module._assess(c, self.inputs, turns, scope, value)
                    )
                    return True
                except ValueError:
                    return False

            def write(c, current, accepted, ref):
                check(
                    evaluated
                    and evaluated[0]["digest"] == book.digest(accepted.value.model_dump()),
                    "unverified_plan",
                )
                self.insert(c, step, task, scope, packet)
                return self.module.ledger.save(
                    c, current, job.request, step, ref, accepted.value, *evaluated
                )

            submit(gw, job, p._claim, expected=packet, check=validate, write=write)
        trace = ledger.trace(packet)
        check(trace.transport == "complete" and not trace.quarantine, "unverified_delivery")
        if step <= len(turns):
            learning.resume(trace, pkg, sources)
        receipts = tuple(ledger.compare(packet, x.comparison) for x in sources)
        check(
            tuple(c for r in receipts for c in r.citations) == pkg.compiled.reading.citations,
            "reading_changed",
        )
        return ledger, packet, step, receipts

    def adopt(self, read, request_id=None):
        p = self.plan
        request_id = request_id or p.level + "1"
        if p._adoption():
            return p.adopt(request_id)
        raw = self.request()
        self._review()
        if not raw:
            check(not p.db.read(self._row), "reading_changed")
        learned = self._alternate(raw, read) if raw else None
        if learned:
            self._review()
        from .decision import approve

        return approve(self, learned, request_id)
