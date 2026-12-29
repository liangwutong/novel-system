"""I02. Join candidate claims under the commission parent without promoting any entity."""

from dataclasses import astuple
from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Budget, CompileError
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from . import subdivision
from .materials import OUTLINE_LAYOUT, components, pack, read
from .protocol import Condition, Proposal, assess, sole_mention, verify
from .results import Resolved, conditions, results, save

__all__ = [
    "Resolution",
    "Proposal",
    "verify",
    "Condition",
    "Resolved",
    "conditions",
    "results",
    "submit_resolution",
]


THINKING_PER_CLAIM = 4096
OUTLINE_PER_CLAIM = 2400
LAYOUT = 6


def _preferred_cut(groups, candidates, start, end, limit):
    """Keep a small run of independent facts about one occurrence together when it fits."""

    def location(index):
        ids = groups[index]
        return sole_mention(candidates[ids[0]]) if len(ids) == 1 else None

    if end == len(groups) or not (key := location(end)):
        return end
    left = end
    while left > start and location(left - 1) == key:
        left -= 1
    if left in (start, end):
        return end
    right = end + 1
    while right < len(groups) and right - left <= limit and location(right) == key:
        right += 1
    return left if right - left <= limit else end


class Resolution:
    def __init__(self, gateway, store, receiver, *, budget=None, profile=None, worker="I02"):
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.store = store
        self.receiver = receiver
        self.profile = profile
        self.worker = worker
        self.layout = 1 if archived() else LAYOUT
        self.budget = budget or Budget()
        key = RoundKey("I02")
        self.schema = ReplySchema(key, Proposal, route=gateway.route_for(key, profile))

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", "intake", "root", "I02", "main", task)
        return self.service.claim(task, self.worker, key)

    def _job(self, current, inputs, part, task, ids, *, parent=1, revision=None):
        req = Request(
            self.book,
            "intake",
            task,
            f"I02_{task}",
            current,
            {"part": part, "aliases": ids, "sources": inputs.sources},
            parent=parent,
        )
        return Job(
            req,
            self.schema,
            pack(self.book, inputs, ids, revision=revision or self.layout),
            self.receiver,
            "summary",
            "委托",
            0,
            0,
            step=part,
            budget=self.budget,
            profile=self.profile,
        )

    def pending(self):
        return self.db.read(
            lambda c: tuple(
                r[0]
                for r in c.execute(
                    """
        SELECT b.part FROM resolve_batches b JOIN tasks t USING(book_id,task_id) LEFT JOIN resolve_outputs USING(book_id,part,task_id)
        WHERE b.book_id=? AND resolve_outputs.result_ref IS NULL AND NOT EXISTS (
            SELECT 1 FROM tasks x WHERE x.book_id=b.book_id AND x.parent=b.task_id AND x.kind='resolve'
        ) ORDER BY t.revision DESC,b.part""",
                    (self.book,),
                )
            )
        )

    def _batches(self, head, inputs, allowed, *, offset=0, parent=1, revision=None, isolate=False):
        base = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id) FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )
        groups = [g for g in components(inputs.candidates) if allowed.intersection(g)]
        check({n for g in groups for n in g} == allowed, "split_linked_group")
        if isolate:
            # Never split a constraint or explicit identity bridge. Keep predicates
            # from one literal occurrence together where the location is certain.
            separate = {}
            for group in groups:
                site = sole_mention(inputs.candidates[group[0]]) if len(group) == 1 else None
                separate.setdefault(site or group[0], []).extend(group)
            groups = list(separate.values())
        route = self.schema.route
        hard = route.max_output // 400
        # Thinking and visible JSON share the output window. Reserve more per claim
        # when packing independent components, never cut an identity or relation chain.
        thinking = route.provider == "deepseek" and route.reasoning != "off" and not archived()
        target = route.max_output // THINKING_PER_CLAIM if thinking else hard
        outline = revision == OUTLINE_LAYOUT
        # Keep headroom for reasoning and the quoted evidence within the 12k Flash response.
        short_target = min(5, route.max_output // OUTLINE_PER_CLAIM)
        plan = []
        cursor = 0
        while cursor < len(groups):
            part = offset + len(plan) + 1
            task = base + len(plan) + 1
            end = cursor
            count = 0
            whole = outline and inputs.whole(groups[cursor])
            goal = short_target if whole else target
            limit = len(groups[cursor]) if isolate else min(hard, max(goal, len(groups[cursor])))
            while end < len(groups) and count + len(groups[end]) <= limit:
                if outline and inputs.whole(groups[end]) != whole:
                    break
                count += len(groups[end])
                end += 1
            if (revision or self.layout) >= 3:
                end = _preferred_cut(groups, inputs.candidates, cursor, end, limit)
            while end > cursor:
                ids = tuple(sorted(i for group in groups[cursor:end] for i in group))
                job = self._job(head, inputs, part, task, ids, parent=parent, revision=revision)
                try:
                    packet = self.gateway.prepare(job).frozen.fingerprint
                except CompileError as e:
                    if str(e) != "split_required":
                        raise
                    end -= 1
                    continue
                plan.append((part, task, packet, ids))
                cursor = end
                break
            else:
                raise CompileError("split_required")

        return plan

    def _enroll(self, c, current, plan, parent, *, revision=None):
        tasks = tuple(
            graph.Task(
                task,
                "resolve",
                current.snapshot_id,
                f"归并{part}",
                "I02",
                parent=parent,
                revision=revision or self.layout,
                depends=("commission", "instruction"),
            )
            for part, task, _, _ in plan
        )
        graph.add(c, self.book, "intake", tasks)
        c.executemany(
            "INSERT INTO resolve_batches VALUES(?,?,?,?)",
            ((self.book, part, task, packet) for part, task, packet, _ in plan),
        )
        return tuple(t.id for t in tasks)

    def subdivide(self, part, *, recompose=False):
        return subdivision.subdivide(self, part, recompose=recompose)

    def schedule(self):
        if self.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM resolve_batches WHERE book_id=?", (self.book,)
            ).fetchone()
        ):
            subdivision.collect(self)
            return self.pending()
        head = self.gateway.committer.current()
        inputs = self.db.read(lambda c: read(c, self.book, self.store))
        if not inputs.candidates:
            return ()
        revision = OUTLINE_LAYOUT if self.layout == LAYOUT and inputs.outlines else self.layout
        try:
            plan = self._batches(head, inputs, set(inputs.candidates), revision=revision)
        except CompileError as exc:
            if revision != OUTLINE_LAYOUT or str(exc) != "split_required":
                raise
            # A whole indivisible group did not fit. Freeze local context before dispatch.
            revision = self.layout
            plan = self._batches(head, inputs, set(inputs.candidates), revision=revision)

        def enroll(c, current):
            tasks = self._enroll(c, current, plan, 1, revision=revision)
            for part, _, _, ids in plan:
                c.executemany(
                    "INSERT INTO resolve_candidates VALUES(?,?,?,?,?)",
                    (
                        (
                            self.book,
                            n,
                            part,
                            inputs.candidates[n].batch,
                            inputs.candidates[n].local_no,
                        )
                        for n in ids
                    ),
                )
            c.executemany(
                "INSERT INTO resolve_mentions VALUES(?,?,?,?,?,?,?)",
                ((self.book, *astuple(m)) for m in inputs.mentions),
            )
            return Change(
                current,
                (RecordRef(self.book, "归并批次", 1, 1),),
                successors=tasks,
            )

        req = Request(
            self.book,
            "intake",
            1,
            "归并分批",
            head,
            {"plan": sha256(canonical(plan).encode()).hexdigest()},
        )
        lease = self._claim(1)
        self.gateway.committer.apply(
            "resolve_schedule", req, guard=self.service.guard(lease, req), write=enroll
        )
        return self.pending()

    def _load(self, part):
        def fetch(c):
            row = c.execute(
                "SELECT task_id,packet,parent,revision FROM resolve_batches JOIN tasks USING(book_id,task_id) WHERE book_id=? AND part=?",
                (self.book, part),
            ).fetchone()
            check(row is not None, "unknown_part")
            ids = tuple(
                n
                for (n,) in c.execute(
                    "SELECT candidate FROM resolve_candidates WHERE book_id=? AND part=? ORDER BY candidate",
                    (self.book, part),
                )
            )
            return row, ids, read(c, self.book, self.store)

        row, ids, inputs = self.db.read(fetch)
        check(ids, "subdivided_batch")
        job = self._job(
            self.gateway.committer.current(),
            inputs,
            part,
            row["task_id"],
            ids,
            parent=row["parent"],
            revision=row["revision"],
        )
        return job, row["packet"], inputs

    def execute(self, part, *, reread_length=False, reread_resolution=False):
        check(type(part) is int and part > 0, "unknown_part")

        def receipt(c):
            return c.execute(
                "SELECT result_ref FROM resolve_outputs WHERE book_id=? AND part=?",
                (self.book, part),
            ).fetchone()

        row = self.db.read(receipt)
        if row:
            return row[0]
        job, expected, inputs = self._load(part)
        candidates = {n: inputs.candidates[n] for n in job.request.payload["aliases"]}

        def write(c, current, accepted, ref):
            return save(
                c,
                current,
                job.request,
                part,
                accepted.value,
                ref,
                verify(accepted.value, candidates),
            )

        submit_resolution(
            self.gateway,
            job,
            self._claim,
            candidates,
            expected=expected,
            write=write,
            reread_length=reread_length,
            reread_resolution=reread_resolution,
        )
        return self.db.read(receipt)[0]


def submit_resolution(
    gateway,
    job,
    claim,
    candidates,
    *,
    expected,
    write,
    reread_length=False,
    reread_resolution=False,
):
    """Use the same evidence checks for initial batches and corrected claims."""
    reason = None

    def valid(value):
        nonlocal reason
        result = assess(value, candidates)
        reason = result if isinstance(result, str) else None
        return reason is None

    try:
        submit(
            gateway,
            job,
            claim,
            expected=expected,
            check=valid,
            write=write,
            reread_length=reread_length,
            reread_resolution=reread_resolution,
        )
    except DispatchError as error:
        if reason and error.diagnostic == "semantic_rejection":
            error.diagnostic = "resolution_" + reason
        raise
