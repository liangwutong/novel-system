"""H08. Freeze the two book-local decisions before selecting or reading any example."""

import json
from datetime import datetime, timedelta
from functools import reduce
from operator import or_

from pydantic import TypeAdapter

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.budget import BudgetError, timeouts
from novel.gateway.dispatch import DispatchError, Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import chapter
from novel.planning.book.materials import digest
from novel.planning.proposals import protocol as shape
from novel.planning.proposals.run import _done, _read, eligible
from novel.prompts import RoundKey
from novel.prompts.compile import CompileError
from novel.storage.commit import Change
from novel.workflow import graph

from . import protocol
from .protocol import Result as Decision


def ballot(c, key):
    return c.execute("SELECT * FROM chapter_ballots WHERE book_id=? AND parent=?", key).fetchone()


def merged(c, key):
    return c.execute("SELECT * FROM chapter_merges WHERE book_id=? AND parent=?", key).fetchone()


class Compare:
    def __init__(self, fork, *, judge=None, qualify=None, reading=None, read=None):
        self.fork = fork
        self.plan = plan = fork.plan
        self.judge = judge or plan.gateway
        self.db = plan.db
        self.b = plan.book
        self.s = plan.service
        check(self.judge.service is self.s, "wrong_book")
        self.qualify = qualify
        self.reading = reading
        self.read = read

    def _open(self):
        plan = self.plan
        self.inputs = i = plan._inputs()
        self.key = self.b, i.parent
        self.root = i.parent
        self.snap = i.snapshot
        row = self.db.read(lambda c: _read(c, *self.key))
        self.pair = self.common = None
        if row:
            _, self.common, _ = self.fork._inputs()
            self.pair = self.fork.result()

            def check_input(c):
                for card, task in (("P07", row["original"]), ("A01", row["alternate"])):
                    if card == "A01" and graph.current(c, self.b, task)["outcome"] != "value":
                        continue
                    saved, ref = _done(c, *self.key, task)
                    key = RoundKey(card, "compare" if card == "P07" else "main")
                    raw = journal.selected(c, self.b, task, ref, key)
                    check(json.loads(raw) == json.loads(saved), "changed_answer")
                    if card == "P07":
                        base = shape.core(shape.Initial.model_validate_json(saved))
                        chapter.build(c, i, base, self.fork._version(c))
                return base

            self.original = self.db.read(check_input)
            self.ref = RecordRef(self.b, "提案", row["original"], 1)
        else:
            turns = plan._history(i)
            check(
                turns
                and turns[0].scope["mode"] == "main"
                and not i.position.boundary
                and not i.position.rebuild,
                "initial_plan_required",
            )
            self.original = turns[0].value
            self.ref = RecordRef(self.b, "章方案轮", 1, i.parent)
        self.basis = digest(
            [
                i.basis,
                self.original.model_dump(),
                self.common.fingerprint if self.common else None,
                self.pair.alternative.model_dump() if self.pair and self.pair.alternative else None,
            ]
        )

    def next_task(self):
        return self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.b,)
            ).fetchone()[0]
        )

    def add(self, name, tasks, packet, save, edges=()):
        p = self.plan
        req = Request(
            self.b,
            "planning",
            self.root,
            f"{name}_{self.root}",
            self.snap,
            dict(packet=packet, tasks=[x.id for x in tasks]),
        )

        def register(c, current):
            graph.add(c, self.b, "planning", tasks, edges)
            save(c)
            return Change(
                current,
                (RecordRef(self.b, name, tasks[-1].id, 1),),
                successors=tuple(t.id for t in tasks),
            )

        p.gateway.committer.apply(
            name, req, guard=self.s.guard(p._claim(self.root), req), write=register
        )

    def _job(self, task, first, deadline):
        key = RoundKey("A02")
        profile = self.plan.profiles.get("A02")
        req = Request(
            self.b,
            "planning",
            task,
            f"决议{task}",
            self.snap,
            dict(basis=self.basis, first=first, deadline=deadline),
            parent=self.root,
        )
        return Job(
            req,
            ReplySchema(key, protocol.SCHEMA, route=self.judge.route_for(key, profile)),
            tuple(protocol.blocks(self.inputs, self.common, self.pair, first)),
            self.plan.receivers["A02"],
            "planning",
            "匿名择案",
            self.snap.last_chapter,
            0,
            chapter=self.inputs.position.chapter,
            profile=profile,
            optional=True,
            accept_until=datetime.fromisoformat(deadline),
            budget=self.plan.budget,
        )

    def schedule(self):
        self._open()
        row = self.db.read(lambda c: ballot(c, self.key))
        ok = (
            self.pair
            and protocol.prepare(self.inputs, self.common, self.pair, qualify=self.qualify)
            == "compare"
        )
        if not ok:
            check(not row, "eligibility_changed")
            return None
        if row:
            task, seed, deadline = row["task_id"], row["seed"], row["deadline"]
        else:
            if "A02" not in self.plan.receivers or not eligible(
                self.judge, RoundKey("A02"), self.plan.profiles.get("A02")
            ):
                return None
            task = self.next_task()
            seed = self.s.runtime.choices.draw(
                LogicalKey(f"{self.b}.task", "planning", "root", "A02", "main", self.root),
                "permutation",
                2**31,
            )
            deadline = (
                self.fork.now() + timedelta(seconds=timeouts(RoundKey("A02")).total)
            ).isoformat()
        first = int(digest([self.root, seed])[-1], 16) % 2
        job = self._job(task, first, deadline)
        try:
            packet = self.judge.prepare(job).frozen.fingerprint
        except CompileError as exc:
            if not row and str(exc) == "split_required":
                return None
            raise
        if row:
            check(
                (row["basis"], row["packet"], row["first"]) == (self.basis, packet, first),
                "ballot_drift",
            )
        else:
            self.add(
                "ballot",
                (
                    graph.Task(
                        task,
                        "check",
                        self.snap.snapshot_id,
                        "同题择案",
                        "A02",
                        parent=self.root,
                        optional=True,
                        chapter=self.inputs.position.chapter,
                    ),
                ),
                packet,
                lambda c: c.execute(
                    "INSERT INTO chapter_ballots VALUES(?,?,?,?,?,?,?,?,NULL)",
                    (*self.key, self.basis, seed, first, task, deadline, packet),
                ),
            )
        return first

    def decide(self):
        first = self.schedule()
        if first is None:
            return Decision()
        row = self.db.read(lambda c: ballot(c, self.key))
        task = row["task_id"]
        job = self._job(task, first, row["deadline"])

        def assess(value):
            return protocol.decide(self.pair, self.common, first, value)

        def validate(value):
            try:
                assess(value)
                return True
            except ValueError:
                return False

        def store(c, head, accepted, ref):
            check(ballot(c, self.key) == row, "ballot_drift")
            c.execute(
                "UPDATE chapter_ballots SET result_ref=? WHERE book_id=? AND parent=?",
                (ref, *self.key),
            )
            return Change(head, (RecordRef(self.b, "择案", task, 1),))

        def skip(c):
            if graph.current(c, self.b, task)["state"] not in ("done", "review"):
                graph.skip(c, self.b, task, "limit")

        if not row["result_ref"]:
            state = self.db.read(lambda c: graph.current(c, self.b, task)["state"])
            if state == "done":
                return Decision()
            if state != "review" and self.fork.now() >= job.accept_until:
                self.db.write(skip)
                return Decision()
            try:
                submit(
                    self.judge,
                    job,
                    self.plan._claim,
                    expected=row["packet"],
                    check=validate,
                    write=store,
                )
            except (DispatchError, BudgetError) as exc:
                if str(exc) not in ("late_reply", "expired", "protected", "budget", "schema_error"):
                    raise
                self.db.write(skip)
                return Decision()
            row = self.db.read(lambda c: ballot(c, self.key))
        text = self.db.read(
            lambda c: journal.selected(c, self.b, task, row["result_ref"], RoundKey("A02"))
        )
        return assess(TypeAdapter(reduce(or_, protocol.SCHEMA)).validate_json(text))

    def adopt(self, request_id=None):
        from .merge import adopt

        if self.plan._adoption():
            return self.plan.adopt(request_id)
        decision = self.decide()
        check(decision.status != "trial", "trial_required")
        return adopt(self, decision, request_id)
