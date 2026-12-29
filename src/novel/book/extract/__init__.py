"""D02. Freeze I01 jobs before enrollment; resume only outstanding responsibility."""

from dataclasses import replace
from hashlib import sha256
from itertools import product

from novel.book.intake import analysis
from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts.compile import Budget, CompileError
from novel.prompts.compile.model import canonical
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.storage.commit import Change
from novel.workflow import graph

from . import compact
from .materials import boundaries, pack, read, reading
from .protocol import Extract, assess, verify
from .results import results, save

__all__ = ["Extract", "Extraction", "read", "results", "verify"]


class Extraction:
    def __init__(
        self,
        gateway,
        store,
        receiver,
        *,
        budget=None,
        profile=None,
        extended_profile=None,
        worker="I01",
        batch_budget=None,
        guided=False,
        story_context=False,
    ):
        check(type(guided) is bool, "invalid_guidance")
        self.guided = guided
        self.story_context = story_context
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.store = store
        self.receiver = receiver
        self.budget = budget or Budget()
        self.profile = profile
        self.extended_profile = extended_profile
        self.worker = worker
        fixed = self.db.read(lambda c: analysis(c, self.book, profile=profile))
        self.schema = ReplySchema(fixed.key, Extract)
        # Reduce responsibility per request without touching the model or its output ceiling.
        ceiling = self.schema.route.max_output
        if story_context and batch_budget is None:
            # Reserve capacity for reasoning, JSON, citations and dense clauses.
            batch_budget = ceiling * 9 // 16
        self.batch_budget = ceiling if batch_budget is None else batch_budget
        check(type(self.batch_budget) is int and 0 < self.batch_budget <= ceiling, "batch_budget")

    def pending(self):
        return self.db.read(
            lambda c: tuple(
                r[0]
                for r in c.execute(
                    """
             SELECT batch FROM extract_batches LEFT JOIN extract_outputs USING(book_id,batch)
             WHERE book_id=? AND result_ref IS NULL ORDER BY batch""",
                    (self.book,),
                )
            )
        )

    def _claim(self, task):
        key = LogicalKey(
            f"{self.book}.task", "intake", "root", "split" if task == 1 else "I01", "main", task
        )
        return self.service.claim(task, self.worker, key)

    def _job(
        self,
        current,
        rows,
        batch,
        task,
        owned,
        *,
        parent=1,
        original=None,
        extended=False,
        reading=None,
    ):
        manifest, blocks = pack(rows, owned, self.book, guided=self.guided, reading=reading)
        payload = {"batch": batch, "manifest": sha256(manifest.encode()).hexdigest()}
        if parent != 1:
            check(original, "missing_original")
            payload["original"] = original
            rules, *body = blocks
            blocks = (replace(rules, text=rules.text + compact.INSTRUCTIONS), *body)
        request = Request(
            self.book,
            "intake",
            task,
            f"I01_{task}",
            current,
            payload,
            parent=parent,
        )
        if extended:
            check(
                self.extended_profile and self.extended_profile.key == EXTENDED_EXTRACT,
                "missing_extended_profile",
            )
        job = Job(
            request,
            ReplySchema(EXTENDED_EXTRACT, Extract) if extended else self.schema,
            blocks,
            self.receiver,
            "summary",
            "委托",
            0,
            0,
            step=batch,
            budget=self.budget,
            profile=self.extended_profile if extended else self.profile,
        )
        return job, manifest

    def schedule(self):
        if self.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM extract_batches WHERE book_id=?", (self.book,)
            ).fetchone()
        ):
            compact.collect(self)
            return self.pending()
        current = self.gateway.committer.current()
        rows = self.db.read(lambda c: read(c, self.book, self.store))
        start = 1
        plan = []
        layouts = (None,)
        if self.story_context:
            # Try the complete main document against the real compiled budget.
            # Avoid repeatedly compiling a whole oversized manuscript.
            route = self.schema.route
            layouts = (
                ("outline", "local")
                if rows[1].version.paragraphs[-1].end <= route.window - route.max_output
                else ("local",)
            )
        while start <= len(rows):
            batch = len(plan) + 1
            task = batch + 1  # D01 always creates only the intake parent, task 1.
            cuts = boundaries(rows, start, self.batch_budget, dense=self.story_context)
            if not cuts and self.batch_budget < self.schema.route.max_output:
                # A soft batch size must never split an outline item. Try just that item
                # under the actual output limit, still checking the compiled packet.
                eligible = boundaries(rows, start, self.schema.route.max_output)
                if eligible:
                    cuts = [min(eligible)]
            for layout, end in product(layouts, cuts):
                job, manifest = self._job(
                    current, rows, batch, task, range(start, end + 1), reading=layout
                )
                try:
                    frozen = self.gateway.prepare(job).frozen
                except CompileError as error:
                    if str(error) != "split_required":
                        raise
                    continue
                plan.append((self.book, batch, task, start, end, manifest, frozen.fingerprint))
                start = end + 1
                break
            else:
                raise CompileError("split_required")

        def enroll(c, head):
            tasks = tuple(
                graph.Task(
                    t,
                    "extract",
                    head.snapshot_id,
                    f"段{a}至{z}",
                    "I01",
                    parent=1,
                    depends=("commission", "instruction"),
                )
                for _, _, t, a, z, _, _ in plan
            )
            graph.add(c, self.book, "intake", tasks)
            c.executemany("INSERT INTO extract_batches VALUES(?,?,?,?,?,?,?)", plan)
            return Change(
                head,
                (RecordRef(self.book, "委托批次", 1, 1),),
                successors=tuple(t.id for t in tasks),
            )

        req = Request(
            self.book,
            "intake",
            1,
            "分批",
            current,
            {"plan": sha256(canonical(plan).encode()).hexdigest()},
        )
        lease = self._claim(1)
        self.gateway.committer.apply(
            "extract_schedule", req, guard=self.service.guard(lease, req), write=enroll
        )
        return self.pending()

    def _batch(self, batch):
        check(type(batch) is int and batch > 0, "unknown_batch")
        row = self.db.read(
            lambda c: c.execute(
                """SELECT b.*,o.result_ref,t.parent,t.revision,
                CASE WHEN t.revision=3 THEN json_extract(t.scope,'$.original')
                    ELSE a.input_sha256 END AS original FROM extract_batches b
                JOIN tasks t USING(book_id,task_id)
                LEFT JOIN task_calls a ON a.book_id=t.book_id AND a.task_id=t.parent AND a.attempt=1
                LEFT JOIN extract_outputs o USING(book_id,batch,task_id)
                WHERE b.book_id=? AND b.batch=?""",
                (self.book, batch),
            ).fetchone()
        )
        check(row is not None, "unknown_batch")
        return row

    def _restore(self, row):
        rows = self.db.read(lambda c: read(c, self.book, self.store))
        owned = range(row["first_no"], row["last_no"] + 1)
        job, manifest = self._job(
            self.gateway.committer.current(),
            rows,
            row["batch"],
            row["task_id"],
            owned,
            parent=row["parent"],
            original=row["original"],
            extended=row["revision"] == 3,
            reading=reading(row["manifest"]),
        )
        check(manifest == row["manifest"], "changed_materials")
        return job, rows, owned

    def reanalyze(self, batch):
        return compact.enroll(self, self._batch(batch))

    def extend(self, batch):
        return compact.extend(self, batch)

    def can_reassess(self, batch):
        """A spent, normal provider reply failed T03. Never reconstruct its discarded content."""
        return self.db.read(
            lambda c: bool(
                c.execute(
                    """SELECT 1 FROM extract_batches b JOIN tasks t USING(book_id,task_id)
            JOIN task_calls a USING(book_id,task_id)
            JOIN dispatch_replies r ON r.book_id=a.book_id AND r.task_id=a.task_id
                AND r.attempt=a.attempt AND r.result_ref=a.result_ref
            WHERE b.book_id=? AND b.batch=? AND t.revision=3 AND a.attempt=1
            AND a.state='complete' AND a.input_sha256=b.packet AND r.status='schema_error'
            AND json_extract(r.metadata,'$.status')='ok' AND json_extract(r.metadata,'$.finish_reason')='stop'
            AND json_extract(r.metadata,'$.usage') IS NOT NULL
            AND NOT EXISTS(
                SELECT 1 FROM task_calls n LEFT JOIN dispatch_replies d USING(book_id,task_id,attempt)
                WHERE n.book_id=a.book_id AND n.task_id=a.task_id AND n.attempt>1
                AND (n.attempt<>2 OR coalesce(d.status,'')<>'accepted'))""",
                    (self.book, batch),
                ).fetchone()
            )
        )

    def execute(self, batch: int, *, reread_length=False, reread_extract=False):
        """Return the selected result reference. Reopening a completed batch never resends."""
        row = self._batch(batch)
        if row["result_ref"]:
            if row["parent"] != 1:
                compact.collect(self)
            return row["result_ref"]
        check(row["parent"] == 1 or not reread_length, "reread_exhausted")
        job, rows, owned = self._restore(row)

        diagnostic = None

        def valid(value):
            nonlocal diagnostic
            evidence, diagnostic = assess(value, rows, owned)
            return evidence is not None

        def write(c, current, accepted, ref):
            return save(
                c,
                current,
                job.request,
                batch,
                accepted.value,
                ref,
                verify(accepted.value, rows, owned),
            )

        try:
            self._submit(
                job,
                row["packet"],
                valid,
                write,
                reread_length=reread_length,
                reread_extract=reread_extract,
            )
        except DispatchError as error:
            if diagnostic and error.diagnostic == "semantic_rejection":
                error.diagnostic = diagnostic
            raise
        if row["parent"] != 1:
            compact.collect(self)
        return self._batch(batch)["result_ref"]

    def _submit(self, job, expected, valid, write, *, reread_length=False, reread_extract=False):
        submit(
            self.gateway,
            job,
            self._claim,
            expected=expected,
            check=valid,
            write=write,
            reread_length=reread_length,
            reread_resolution=reread_extract,
        )
