"""J06. One trial per uncommitted chapter root. Reading a permit reopens its evidence."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import MaterialError, RecordRef
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import DispatchError, journal
from novel.gateway.dispatch.structured import submit
from novel.planning import actions, chapter, expand
from novel.planning.chapter import questions
from novel.planning.proposals.run import eligible
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import protocol
from .feasibility import project, verify


@dataclass(frozen=True, repr=False)
class Permit:
    branch: str
    alias: str
    proposal: chapter.Proposal
    graph: actions.Graph
    review: chapter.Review
    questions: tuple
    approval: str
    stop_scene: int


@dataclass(frozen=True, repr=False)
class Outcome:
    status: str
    frozen: bool
    stop: str
    branches: tuple[Permit, ...] = ()
    reason: str | None = None


class Trials:
    def __init__(self, compare, *, stop=None):
        self.stop = stop
        self.flow = compare
        self.p = compare.plan
        self.db = compare.db

    def _row(self, c):
        return c.execute(
            "SELECT * FROM trial_rounds WHERE book_id=? AND parent=?", self.flow.key
        ).fetchone()

    def _task(self, n, acceptance):
        i = self.flow.inputs
        return graph.Task(
            n,
            "plan",
            i.snapshot.snapshot_id,
            "分支试写",
            acceptance,
            parent=i.parent,
            chapter=i.position.chapter,
            optional=True,
        )

    def _exit(self, row, reason, *, task=None):
        # Only skip an optional task with no usable answer. A lost transport is not a refusal.
        f = self.flow

        def stop(c):
            check(graph.head(c, f.b) == f.snap and self._row(c) == row, "trial_changed")
            if task is not None:
                child = graph.current(c, f.b, task)
                budget = reason == "trial_budget"
                check(
                    child["state"] == "ready"
                    if budget
                    else child["state"] == "blocked" and child["reason"] == "schema_error",
                    "unconfirmed_failure",
                )
                graph.skip(c, f.b, task, "limit" if budget else "empty")
            state = "blocked" if row["status"] == "original" else "original"
            c.execute(
                "UPDATE trial_rounds SET status=?,reason=? WHERE book_id=? AND parent=?",
                (state, reason, *f.key),
            )

        self.db.write(stop)

    def _invalid(self, row, task, reason, job):
        # Recover the narrow window between a persistent rejection and the optional close.
        child = self.db.read(lambda c: graph.current(c, self.flow.b, task))
        if (
            child["state"] == "ready"
            and not self.p.service.latest(task)
            and not eligible(self.p.gateway, job.schema.key, job.profile)
        ):
            self._exit(row, "trial_budget", task=task)
            return True
        if child["state"] == "blocked" and child["reason"] == "schema_error":
            self._exit(row, reason, task=task)
            return True
        return False

    def expand(self):
        f = self.flow
        vote = f.decide()
        i = f.inputs
        check(
            not i.position.boundary
            and not i.position.rebuild
            and ((f.pair and vote.status == "trial") or (not f.pair and i.position.chapter == 1)),
            "trial_unavailable",
        )
        if not f.pair:
            # A02 checks the base while reopening the fork. An ordinary opening
            # comes directly from pending chapter history, before adoption.
            self.db.read(lambda c: chapter.build(c, i, f.original, f.fork._version(c)))
        row = self.db.read(self._row)
        restoring = row is not None
        if not row:
            turns = self.p._history(i)
            check(
                (
                    not turns
                    if f.pair
                    else len(turns) == 1 and turns[0].decision["next"] == "review"
                ),
                "trial_started_late",
            )
        task = row["task_id"] if row else f.next_task()
        runner = protocol.expand_job(f, vote, task, stop=self.stop)
        self.common = runner.common
        self.basis = fingerprint([f.basis, asdict(vote)])
        job = runner.job()
        packet = self.p.gateway.prepare(job).frozen.fingerprint
        if not row:
            f.add(
                "trial_open",
                (self._task(task, "P07.trial"),),
                packet,
                lambda c: c.execute(
                    """INSERT INTO trial_rounds(book_id,parent,task_id,basis,scope,packet,status)
                VALUES(?,?,?,?,?,?,'opening')""",
                    (*f.key, task, self.basis, self.common.scope, packet),
                ),
            )
            row = self.db.read(self._row)
        check(
            (row["basis"], row["scope"], row["packet"]) == (self.basis, self.common.scope, packet),
            "trial_changed",
        )
        if row["status"] in ("original", "blocked"):
            return None
        if self._invalid(row, task, "invalid_expansion", job):
            return None
        try:
            result = runner.execute()
        except DispatchError as error:
            if str(error) != "schema_error":
                raise
            self._exit(row, "invalid_expansion", task=task)
            return None
        if restoring:
            # Check today's inheritance rules against the selected reply, not just its cached projection.
            def replay(c):
                ref = graph.current(c, f.b, task)["result_ref"]
                raw = journal.selected(c, f.b, task, ref, job.schema.key)
                return expand.expand(self.common, json.loads(raw))

            check(self.db.read(replay) == result, "changed_trial")
        if isinstance(result, expand.Blocked):
            self._exit(row, "trial_blocked")
            return None
        check(
            result.scope == self.common.scope
            and result.revision == 2
            and result.base == f.original,
            "wrong_base",
        )
        return result

    def _branches(self, c):
        return c.execute(
            "SELECT * FROM trial_branches WHERE book_id=? AND parent=? ORDER BY version",
            self.flow.key,
        ).fetchall()

    def _inspect(self, row, pair):
        f = self.flow
        previous = self.db.read(self._branches)
        version = previous[0]["version"] if previous else self.db.read(f.fork._version)
        trial = chapter.materials.trial(f.inputs)
        check(trial.status == "可行", "original_pending")
        drafts = self.db.read(
            lambda c: tuple(
                project(
                    c, f.inputs, pair, x, version + k, row["task_id"], trial, stop=self.common.stop
                )
                for k, x in enumerate(pair.branches)
            )
        )
        check(not f.pair or drafts[0].proposal != drafts[1].proposal, "same_alternatives")
        evidence = tuple(
            verify(self.p, d, s) for d, s in zip(drafts, previous or (None, None), strict=True)
        )
        task = row["reviewer"] or f.next_task()
        job = protocol.review_job(f, task, drafts)
        packet = self.p.gateway.prepare(job).frozen.fingerprint

        def store(c):
            check(self._row(c) == row, "trial_changed")
            for d, e in zip(drafts, evidence, strict=True):
                e.fence(c, self.p, d)
                actions.save(c, d.graph)
                req = replace(self.common.request, branch=d.branch)
                questions.register(c, req, d.proposal, d.graph.version, d.origins)
                c.execute(
                    "INSERT INTO trial_branches VALUES(?,?,?,?,?,?,?,?)",
                    (
                        *f.key,
                        d.branch,
                        d.alias,
                        d.graph.version,
                        d.digest,
                        canonical(e.proof),
                        e.entry,
                    ),
                )
            c.execute(
                "UPDATE trial_rounds SET reviewer=?,review_packet=?,status='checking' WHERE book_id=? AND parent=?",
                (task, packet, *f.key),
            )

        if not row["reviewer"]:
            f.add("trial_check", (self._task(task, "P02.pair"),), packet, store)
            row = self.db.read(self._row)
        check(row["review_packet"] == packet, "trial_review_changed")
        return row, job, drafts, evidence

    def _check(self, c, row, drafts, evidence, answers=None):
        f = self.flow
        check(graph.head(c, f.b) == f.snap and self._row(c) == row, "trial_changed")
        members = []
        for saved, d, e in zip(self._branches(c), drafts, evidence, strict=True):
            check(
                saved["digest"] == d.digest
                and saved["alias"] == d.alias
                and saved["branch"] == d.branch
                and saved["version"] == d.graph.version
                and saved["witness"] == canonical(e.proof)
                and saved["evidence"] == e.entry,
                "trial_evidence_changed",
            )
            check(
                actions.load(c, f.snap, d.graph.version).digest == d.graph.digest,
                "trial_graph_changed",
            )
            e.fence(c, self.p, d)
            qs = questions.read(c, f.b, d.graph.version)
            items = answers[d.alias][2] if answers else None
            questions.verify(qs, d.proposal, items)
            if answers:
                review = answers[d.alias][1]
                stamp = fingerprint(
                    [
                        row["basis"],
                        row["review_packet"],
                        d.branch,
                        d.digest,
                        review.model_dump(),
                        e.entry,
                        saved["witness"],
                    ]
                )
                last = protocol.stop_scene(d.proposal.场次与候选材料编号, self.common.stop)
                members.append(
                    Permit(d.branch, d.alias, d.proposal, d.graph, review, qs, stamp, last)
                )
        return tuple(members)

    def _status(self, row):
        return Outcome(row["status"], bool(self.flow.pair), self.common.stop, reason=row["reason"])

    def review(self):
        pair = self.expand()
        row = self.db.read(self._row)
        if not pair:
            return self._status(row)
        f = self.flow
        try:
            row, job, drafts, evidence = self._inspect(row, pair)
        except MaterialError as error:
            if row["status"] != "opening" or str(error) not in (
                "same_alternatives",
                "unequal_disclosure",
                "missing_scene_proof",
                "wrong_scene_proof",
                "private_overlap",
                "missing_action_evidence",
                "unclear_responsibility",
                "joint_infeasible",
                "comparison_unconfirmed",
            ):
                raise
            self._exit(row, str(error))
            return self._status(self.db.read(self._row))

        def validated(value):
            try:
                protocol.assess(drafts, value)
                return True
            except ValueError:
                return False

        def save(c, current, accepted, ref):
            self._check(c, row, drafts, evidence)
            answers = protocol.assess(drafts, accepted.value)
            for d in drafts:
                items = answers[d.alias][2]
                questions.decide(
                    c, f.b, d.graph.version, {n: item.model_dump() for n, item in items.items()}
                )
            ok = all(x[0] == "comparison" for x in answers.values())
            c.execute(
                "UPDATE trial_rounds SET status=?, reason=? WHERE book_id=? AND parent=?",
                ("ready" if ok else "original", None if ok else "not_approved", *f.key),
            )
            return Change(current, (RecordRef(f.b, "分案核验", row["reviewer"], 2),))

        if row["status"] == "checking":
            if self._invalid(row, row["reviewer"], "invalid_review", job):
                return self._status(self.db.read(self._row))
            self.db.read(lambda c: self._check(c, row, drafts, evidence))
            try:
                submit(
                    self.p.gateway,
                    job,
                    self.p._claim,
                    expected=row["review_packet"],
                    check=validated,
                    write=save,
                )
            except DispatchError as error:
                if str(error) != "schema_error":
                    raise
                self._exit(row, "invalid_review", task=row["reviewer"])
            row = self.db.read(self._row)
        if row["status"] != "ready":
            return self._status(row)

        def restore(c):
            task = row["reviewer"]
            check(graph.current(c, f.b, task)["state"] == "done", "trial_review_incomplete")
            raw = journal.selected(
                c, f.b, task, graph.current(c, f.b, task)["result_ref"], protocol.KEY
            )
            answers = protocol.assess(drafts, protocol.Pair.model_validate_json(raw))
            check(all(x[0] == "comparison" for x in answers.values()), "trial_not_approved")
            return self._check(c, row, drafts, evidence, answers)

        return replace(self._status(row), branches=self.db.read(restore))

    def fallback(self):
        """Recheck only the original through D12. No expanded branch is adopted."""
        f, p = self.flow, self.p
        if p._adoption():
            return p.adopt()
        check(self.review().status == "original", "no_trial_fallback")
        if f.pair:
            f.fork._file_original()
        while steps := p.schedule():
            check(p.job(steps[0]).schema.key.card == "P02", "original_required")
            p.execute(steps[0])
        if p.status() != "comparison":
            self._exit(self.db.read(self._row), "original_unapproved")
            raise MaterialError("original_unapproved")
        return p.adopt()
