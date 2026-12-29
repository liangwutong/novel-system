"""E01. Schedule one bounded V01 read at a time and complete only the provisional chapter."""

import json

from novel.core.material import RecordRef, Request, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Budget, CompileError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .evidence import Located, verify
from .ledger import Aggregate, aggregate, completed, history, results, save, scene_result
from .materials import assemble, inputs, load_candidate, remaining, shorten
from .protocol import Extract

__all__ = ["Extraction", "Extract", "Aggregate", "Located", "verify", "results", "scene_result"]


class Extraction:
    mode = "main"

    def __init__(
        self, gateway, store, receiver, snapshot, parent, *, budget=None, profile=None, segment=None
    ):
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.snapshot = snapshot
        self.parent = parent
        self.receiver = receiver
        self.store = store
        self.budget = budget or Budget()
        self.profile = profile
        self.segment = segment
        check(segment is None or segment.parent == parent, "wrong_scene_parent")
        key = RoundKey("V01", "scene" if segment else self.mode)
        check(self.book == snapshot.book_id and receiver.role == "V01", "wrong_reader")
        self.schema = ReplySchema(key, Extract, route=gateway.route_for(key, profile))

    def _claim(self, task):
        return self.service.claim(
            task,
            "extract",
            LogicalKey(f"{self.book}.task", "planning", "root", "V01", self.schema.key.mode, task),
        )

    def _load(self, c, snapshot):
        return load_candidate(c, self.store, snapshot, self.parent, self.segment)

    def _state(self, c):
        source = inputs(
            c, self.store, self.snapshot, self._load(c, self.snapshot), segment=self.segment
        )
        return source, *history(c, source[0])

    def _job(self, source, previous, batch, first, owned, task, *, merge=None, recheck=None):
        obj, viewpoint, moment, _ = source
        blocks, manifest = assemble(
            source,
            previous,
            batch,
            first,
            owned,
            segment=self.segment,
            merge=merge,
        )
        if merge:
            manifest["recheck"] = list(recheck)
        request = Request(
            self.book,
            "planning",
            task,
            f"提取{task}",
            self.snapshot,
            dict(manifest=fingerprint(manifest), batch=batch, first=first),
            parent=obj.extract_task,
            branch=obj.branch,
        )
        job = Job(
            request,
            self.schema,
            blocks,
            self.receiver,
            "summary",
            viewpoint,
            self.snapshot.last_chapter,
            moment,
            chapter=obj.chapter,
            scene=merge.first if merge else self.segment.first if self.segment else 1,
            step=batch,
            profile=self.profile,
            budget=self.budget,
        )
        return job, manifest

    def schedule(self):
        source, covered, turns, pins, pending = self.db.read(self._state)
        obj = source[0]
        if pending:
            return (pending["batch"],)
        ranges = remaining(obj, covered)
        if not ranges:
            self._finish(obj)
            return ()
        batch = len(turns) + 1
        first = len(covered) + 1

        def prepare(task, spans):
            return self._job(source, turns[-1] if turns else None, batch, first, spans, task)

        return self._queue(obj, batch, first, pins, ranges, prepare)

    def _queue(self, obj, batch, first, pins, ranges, prepare):
        task = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
            ).fetchone()[0]
        )
        while True:
            job, manifest = prepare(task, ranges)
            try:
                packet = self.gateway.prepare(job).frozen.fingerprint
                break
            except CompileError as error:
                if str(error) != "split_required":
                    raise
                ranges = shorten(obj, ranges)

        root = obj.extract_task

        def enqueue(c, current):
            if self.segment:
                from novel.writing.scenes import ledger

                ledger.current(c, current, self.segment)
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "check",
                        current.snapshot_id,
                        f"提取第{batch}批",
                        "V01" if self.schema.key.mode == "main" else f"V01.{self.schema.key.mode}",
                        parent=root,
                        chapter=obj.chapter,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO candidate_extract_batches VALUES(?,?,?,?,?,?,?)",
                (self.book, obj.writer, batch, task, first, canonical(manifest), packet),
            )
            return Change(current, (RecordRef(self.book, "候选批", task, 1),), successors=(task,))

        req = Request(
            self.book,
            "planning",
            root,
            f"候选派{root}_{batch}",
            self.snapshot,
            dict(packet=packet, previous=pins),
            branch=obj.branch,
        )
        self.gateway.committer.apply(
            "candidate_extract_schedule",
            req,
            guard=self.service.guard(self._claim(root), req),
            write=enqueue,
        )
        return (batch,)

    def _prepare(self, batch):
        source, covered, turns, _, row = self.db.read(self._state)
        check(row and row["batch"] == batch, "no_extract_batch")
        data = json.loads(row["manifest"])
        owned = tuple(Span(*x) for x in data["owned"])
        remaining(source[0], covered + owned)
        job, manifest = self._job(
            source, turns[-1] if turns else None, batch, row["first_no"], owned, row["task_id"]
        )
        check(manifest == data, "changed_input")
        return job, row, source[0], owned

    def job(self, batch):
        return self._prepare(batch)[0]

    def execute(self, batch):
        check(type(batch) is int and batch > 0, "unknown_batch")

        def prior(c):
            candidate = self._load(c, self.snapshot)
            row = c.execute(
                """SELECT o.result_ref FROM candidate_extract_outputs o JOIN tasks t USING(book_id,task_id)
                WHERE o.book_id=? AND o.writer=? AND o.batch=? AND t.parent=?""",
                (self.book, candidate.writer, batch, candidate.extract_task),
            ).fetchone()
            if row:
                self._check_history(c, candidate)
                return row[0]

        result = self.db.read(prior)
        if result:
            return result
        job, row, candidate, owned = self._prepare(batch)

        def valid(value):
            try:
                verify(value, candidate, batch, row["first_no"], owned)
            except ValueError:
                return False
            return True

        def write(c, current, accepted, ref):
            live = self._load(c, current)
            check(live.version.text == candidate.version.text, "changed_candidate")
            checked = verify(accepted.value, live, batch, row["first_no"], owned)
            save(c, job.request, batch, candidate.writer, ref, accepted.value, checked, live)
            return Change(current, (RecordRef(self.book, "变化批", job.request.task_id, 1),))

        submit(self.gateway, job, self._claim, expected=row["packet"], check=valid, write=write)
        return self.db.read(prior)

    def _check_history(self, c, candidate):
        history(c, candidate)

    def _aggregate(self, c, obj):
        return aggregate(c, self.snapshot, obj)

    def _finish(self, obj):
        req, out = self.db.read(lambda c: self._aggregate(c, obj))
        if self.gateway.committer.lookup("candidate_extract", req):
            return

        def complete(c, current):
            live = self._load(c, current)
            check(live.version.text == obj.version.text, "changed_candidate")
            graph.report(c, self.book, obj.extract_task, out.digest)
            graph.approve(c, self.book, obj.extract_task)
            return Change(current, (RecordRef(self.book, "候选变化", obj.writer, obj.revision),))

        self.gateway.committer.apply(
            "candidate_extract",
            req,
            guard=self.service.guard(self._claim(obj.extract_task), req),
            write=complete,
        )

    def result(self):
        obj = self.db.read(lambda c: self._load(c, self.snapshot))
        self._finish(obj)
        return self.db.read(lambda c: completed(c, self.snapshot, self._load(c, self.snapshot)))
