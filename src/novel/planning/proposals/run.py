"""One optional A01 sibling and one P07.compare under an existing D12 parent."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.budget import BudgetError, timeouts
from novel.gateway.budget.rates import FEN
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import chapter
from novel.prompts import RoundKey
from novel.prompts.compile import CompileError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import protocol as p
from . import select
from .material import Boundary, share

__all__ = ["Fork", "Boundary", "Pair"]


@dataclass(frozen=True)
class Pair:
    status: str
    original: p.Direction
    alternative: p.Direction | None


def eligible(gateway, key, profile):
    # A book router has no default account. Read the same binding as dispatch.
    meter, limit = gateway.billing(key, profile)
    if not meter:
        return gateway.config.replay
    if not meter.protected_fen:
        raise BudgetError("missing_creative_reserve")
    balance = meter.ledger.balance(gateway.service.book)
    return balance.held + balance.settled < (limit - meter.protected_fen) * FEN


def _read(c, b, root):
    return c.execute(
        "SELECT * FROM proposal_rounds WHERE book_id=? AND parent=?", (b, root)
    ).fetchone()


def _done(c, b, root, task):
    record = c.execute(
        """SELECT o.response,r.status,t.result_ref,o.result_ref FROM proposal_outputs o
        JOIN tasks t USING(book_id,task_id)
        JOIN dispatch_replies r ON r.book_id=o.book_id AND r.task_id=o.task_id AND r.result_ref=o.result_ref
        WHERE o.book_id=? AND o.parent=? AND o.task_id=? AND t.state='done' AND t.parent=o.parent""",
        (b, root, task),
    ).fetchone()
    check(record and record[1] == "accepted" and record[2] == record[3], "unverified_proposal")
    return record[0], record[2]


class Fork:
    def __init__(self, plan, boundary, *, alternate=None):
        self.plan = plan
        self.other = alternate or plan.gateway
        check(self.other.service is plan.service, "wrong_book")
        self.boundary = boundary
        self.svc = plan.service
        self.b = plan.book
        self.db = plan.db
        self.now = self.svc.runtime.clock.utc_now

    def _inputs(self):
        data = self.plan._inputs()
        row = self.db.read(lambda c: _read(c, self.b, data.parent))
        check(row and row["basis"] == data.basis, "stale_proposal")
        common = share(self.plan, data, row["action"], self.boundary)
        check(row["manifest"] == common.fingerprint, "changed_common")
        return data, common, row

    def _job(self, data, common, card, task, expiry):
        plan = self.plan
        local = common.material(data, card)
        scope = dict(basis=data.basis, manifest=common.fingerprint, mode="compare")
        if card == "P07":
            return replace(
                plan._round(
                    task,
                    scope,
                    data,
                    (),
                    (*chapter.blocks(data, scope, (), task), *local),
                    p.Initial,
                ),
                chapter=data.position.chapter,
            )
        key = RoundKey("A01")
        profile = plan.profiles.get("A01")
        schema = ReplySchema(key, (p.Decline, p.Another), route=self.other.route_for(key, profile))
        req = Request(
            self.b,
            "planning",
            task,
            f"idea{task}",
            data.snapshot,
            dict(manifest=common.fingerprint, deadline=expiry),
            parent=data.parent,
        )
        return Job(
            req,
            schema,
            tuple(local),
            plan.receivers[card],
            "planning",
            "独立提案",
            data.snapshot.last_chapter,
            0,
            chapter=data.position.chapter,
            profile=profile,
            budget=plan.budget,
            optional=True,
            accept_until=datetime.fromisoformat(expiry),
        )

    def schedule(self):
        plan = self.plan
        if plan._adoption():
            return ()
        data = plan._inputs()
        pos = data.position
        root = data.parent

        def read(c):
            started = c.execute(
                "SELECT 1 FROM chapter_plan_steps WHERE book_id=? AND parent=?", (self.b, root)
            ).fetchone()
            return started, _read(c, self.b, root)

        started, row = self.db.read(read)
        if started or pos.rebuild or pos.boundary:
            return ()
        if row is None:
            action = select(pos.volume.graph, data.upstream.values())
            if (
                not action
                or not self.boundary
                # A planner-only premise outside the common facts must stay on D12.
                or data.entrance.keys() - data.valid_facts
                or "A01" not in plan.receivers
                or not eligible(self.other, RoundKey("A01"), plan.profiles.get("A01"))
            ):
                return ()
            common = share(plan, data, action, self.boundary)
            expiry = (self.now() + timedelta(seconds=timeouts(RoundKey("A01")).total)).isoformat()
            start = self.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.b,)
                ).fetchone()[0]
            )
            packets = []
            for card, n, gw in (("P07", start, plan.gateway), ("A01", start + 1, self.other)):
                job = self._job(data, common, card, n, expiry)
                try:
                    packets.append(gw.prepare(job).frozen.fingerprint)
                except CompileError as exc:
                    if str(exc) == "split_required":
                        # A partial shared manifest cannot support a fair comparison.
                        return ()
                    raise
            req = Request(
                self.b,
                "planning",
                root,
                f"构思{root}",
                data.snapshot,
                dict(common=common.fingerprint, packets=packets),
            )

            def attach(c, current):
                check(not any(read(c)), "chapter_started")
                graph.add(
                    c,
                    self.b,
                    "planning",
                    (
                        graph.Task(
                            start,
                            "plan",
                            current.snapshot_id,
                            "比较初拟",
                            "P07.compare",
                            parent=root,
                            chapter=pos.chapter,
                        ),
                        graph.Task(
                            start + 1,
                            "idea",
                            current.snapshot_id,
                            "独立提案",
                            "A01",
                            parent=root,
                            optional=True,
                            chapter=pos.chapter,
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO proposal_rounds VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.b,
                        root,
                        data.basis,
                        action,
                        common.fingerprint,
                        expiry,
                        start,
                        start + 1,
                        *packets,
                    ),
                )
                return Change(
                    current,
                    (RecordRef(self.b, "同题", root, action),),
                    successors=(start, start + 1),
                )

            plan.gateway.committer.apply(
                "fork", req, guard=self.svc.guard(plan._claim(root), req), write=attach
            )
        _, _, row = self._inputs()
        if self.now() >= datetime.fromisoformat(row["deadline"]):
            self._skip(row)
        return self.db.read(
            lambda c: tuple(
                card
                for card, field in (("P07", "original"), ("A01", "alternate"))
                if graph.current(c, self.b, row[field])["state"] != "done"
            )
        )

    def _skip(self, row):
        task = row["alternate"]

        def close(c):
            current = graph.current(c, self.b, task)
            if current["state"] not in ("done", "review"):
                graph.skip(c, self.b, task, "limit")

        self.db.write(close)

    def execute(self, card):
        check(card in ("P07", "A01"), "unknown_role")
        data, common, row = self._inputs()
        alt = card == "A01"
        field = "alternate" if alt else "original"
        task = row[field]
        state = self.db.read(lambda c: graph.current(c, self.b, task)["state"])
        if state == "done":
            return
        # review already owns an on-time dispatch receipt. Restore it even after the deadline.
        if alt and state != "review" and self.now() >= datetime.fromisoformat(row["deadline"]):
            self._skip(row)
            return
        job = self._job(data, common, card, task, row["deadline"])

        def claim(n):
            return self.svc.claim(
                n,
                card,
                LogicalKey(f"{self.b}.task", "planning", "root", card, job.schema.key.mode, n),
            )

        def validate(value):
            try:
                direction = p.expand(value)
                if direction:
                    p.verify(
                        direction,
                        set(common.aliases),
                        common.focus,
                        facts={k for k, n in data.records.items() if n in data.valid_facts},
                    )
                    if not alt:
                        check(
                            common.focus
                            in value.场次与候选材料编号[value.比较项.场序 - 1].候选材料号,
                            "wrong_scene",
                        )
                    check(
                        direction.停点 in self.boundary.stops
                        and direction.视角 in self.boundary.views,
                        "outside_boundary",
                    )
                if not alt:
                    self.db.read(lambda c: chapter.build(c, data, p.core(value), self._version(c)))
                return True
            except ValueError:
                return False

        def write(c, current, accepted, ref):
            c.execute(
                "INSERT INTO proposal_outputs VALUES(?,?,?,?,?)",
                (self.b, data.parent, task, ref, canonical(accepted.value.model_dump())),
            )
            return Change(current, (RecordRef(self.b, "提案", task, 1),))

        try:
            submit(
                self.other if alt else self.plan.gateway,
                job,
                claim,
                expected=row[field + "_packet"],
                check=validate,
                write=write,
            )
        except (DispatchError, BudgetError) as e:
            if not alt or str(e) not in (
                "late_reply",
                "expired",
                "protected",
                "schema_error",
                "budget",
            ):
                raise
            self._skip(row)

    def _version(self, c):
        return c.execute(
            "SELECT coalesce(max(version),0)+1 FROM action_candidates WHERE book_id=?", (self.b,)
        ).fetchone()[0]

    def result(self):
        data, common, row = self._inputs()

        def read(c):
            text, _ = _done(c, self.b, data.parent, row["original"])
            original = p.expand(p.Initial.model_validate_json(text))
            a = graph.current(c, self.b, row["alternate"])
            check(a["state"] == "done", "still_running")
            alt = None
            if a["outcome"] == "value":
                text, _ = _done(c, self.b, data.parent, row["alternate"])
                body = json.loads(text)
                if body["决定"] == "另提一案":
                    alt = p.Another.model_validate(body).比较项
            return Pair("compare" if alt else "review", original, alt)

        return self.db.read(read)

    def run(self):
        pending = self.schedule()
        if len(pending) == 2:
            # Do not wait for an optional network worker beyond its absolute planning deadline.
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                future = pool.submit(copy_context().run, self.execute, "A01")
                self.execute("P07")
                row = self._inputs()[2]
                try:
                    future.result(
                        timeout=max(
                            0,
                            (datetime.fromisoformat(row["deadline"]) - self.now()).total_seconds(),
                        )
                    )
                except TimeoutError:
                    if future.done():
                        future.result()
                    else:
                        self._skip(row)
            finally:
                pool.shutdown(wait=False)
        elif pending:
            self.execute(pending[0])
        else:
            data = self.plan._inputs()
            if not self.db.read(lambda c: _read(c, self.b, data.parent)):
                return None
        return self.result()

    def release(self):
        check(self.result().status == "review", "comparison_pending")
        return self._file_original()

    def _file_original(self):
        plan = self.plan
        data, common, row = self._inputs()
        root = data.parent
        task = row["original"]
        raw, ref = self.db.read(lambda c: _done(c, self.b, root, task))
        payload = p.core(p.Initial.model_validate_json(raw))
        req = Request(
            self.b,
            "planning",
            root,
            f"交章{root}",
            data.snapshot,
            dict(primary=ref, basis=common.fingerprint),
        )
        old = plan.gateway.committer.lookup("file_chapter", req)
        if old:
            return old
        scope = dict(
            mode="main",
            basis=data.basis,
            version=self.db.read(self._version),
            provider=plan.receivers["P07"].provider,
        )
        if data.entrance:
            scope["entrance"] = True
        turns = plan._history(data)
        if turns:
            last = turns[-1]
            check(
                last.decision["next"] == "replan"
                and turns[last.scope["source"] - 1].scope.get("merge"),
                "already_filed",
            )
        step = len(turns) + 1
        decision, g = self.db.read(lambda c: chapter._assess(c, data, turns, scope, payload))
        job = self._job(data, common, "P07", task, row["deadline"])

        def register(c, current):
            check(_done(c, self.b, root, task) == (raw, ref), "changed_original")
            c.execute(
                "INSERT INTO chapter_plan_steps VALUES(?,?,?,?,?,?)",
                (self.b, root, step, task, canonical(scope), row["original_packet"]),
            )
            change = chapter.ledger.save(c, current, job.request, step, ref, payload, decision, g)
            graph.wait(c, self.b, root, "proposal_filed", "chapter_review")
            graph.resume(c, self.b, root, "chapter_review")
            return change

        return plan.gateway.committer.apply(
            "file_chapter", req, guard=self.svc.guard(plan._claim(root), req), write=register
        )
