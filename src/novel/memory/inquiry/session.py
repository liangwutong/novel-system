"""One W02 decision, one transaction with T06, one bounded H01 receipt."""

import json
from dataclasses import asdict, replace

from novel.core.material import MaterialError, RecordRef, Request, Status
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted
from novel.gateway.tools import budget
from novel.gateway.tools.protocol import fingerprint, require
from novel.memory.search import Hit
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import LOOK, Expand, More, Readback, build, materials, verify


def address(hit):
    return [hit.position, hit.citation.sha256, hit.scope, hit.first, hit.last]


def reopen(search, c, view, entry):
    p, stamp, scope, first, last = entry
    pos = tuple(p)
    cit = search.reopen(c, view, pos)
    require(cit.sha256 == stamp, "stale_evidence")
    return Hit(pos, cit, (), 0.0, scope, first, last)


class Session:
    def __init__(self, owner, parent, ticket, topics, lease):
        self.owner = owner
        self.service = owner.gateway.service
        self.db = owner.db
        self.book = self.service.book
        self.search = owner.search
        self.parent = parent
        self.ticket = ticket
        self.lease = lease

        def read(c):
            task = graph.current(c, self.book, parent)
            return task["run_id"], self.search.view(c, parent, waiting=True)

        self.run, self.view = self.db.read(read)
        require(self.view is not None, "outside_scope")
        self.context = fingerprint(
            [asdict(self.view), [asdict(t) for t in topics], asdict(owner.receiver)]
        )
        self.hits = {t.number: list(t.known) for t in topics}
        self.history = []
        self.readings = []
        self.check()

    def check(self):
        def validate(c):
            require(self.search.view(c, self.parent, waiting=True) == self.view, "changed_view")
            for group in self.hits.values():
                for h in group:
                    require(
                        reopen(self.search, c, self.view, address(h)).citation == h.citation,
                        "changed_evidence",
                    )

        self.db.read(validate)

    def check_target(self, job):
        v = self.view
        require(
            v.role in {"P08", "W03", "W04"}
            and v.allowed
            and v.viewpoint is not None
            and v.address
            and v.address.strip()
            and job.viewpoint == v.address
            and v.day is not None
            and job.moment == v.day
            and job.request.expected == v.snapshot
            and job.cutoff == v.cutoff
            and job.chapter
            and self.db.read(
                lambda c: (
                    self.search.view(c, self.parent) == v
                    and graph.current(c, self.book, self.parent)["chapter"] == job.chapter
                )
            ),
            "wrong_handoff",
        )
        self.check()

    def claim(self, task):
        key = LogicalKey(f"{self.book}.task", "W02", "evidence", "inquiry", "main", task)
        return self.service.claim(task, "查证", key)

    def decide(self, topics, *, cover=False):
        step = len(self.history) + 1
        ids = (self.book, self.parent, self.ticket, step)
        token = fingerprint(ids)
        task = (2 << 59) + int(token[:14], 16)

        def read(c):
            row = c.execute(
                "SELECT * FROM inquiry_steps WHERE book_id=? AND parent=? AND ticket=? AND step=?",
                ids,
            ).fetchone()
            if row:
                require(row["context_hash"] == self.context, "changed_questions")
                return row, row["remaining"]
            return None, 0 if cover else budget(c, self.book, self.parent, LOOK)[1]

        old, left = self.db.read(read)
        req = Request(
            self.book,
            self.run,
            task,
            "W02_" + token,
            self.view.snapshot,
            {"context": self.context, "step": step},
            parent=self.parent,
        )
        job = build(req, step, self.view, topics, self.hits, self.history, left, self.owner)
        gateway = self.owner.gateway
        packet = gateway.prepare(job)
        stamp = packet.frozen.fingerprint
        parent_req = replace(req, task_id=self.parent, parent=None)
        if old is None:
            if step == 1:
                for t in topics.values():
                    for h in t.known:
                        require(
                            self.search.expand(self.parent, h, 0, 0) == h.citation,
                            "changed_evidence",
                        )

            def attach(c, current):
                require(
                    self.search.view(c, self.parent) == self.view and read(c) == (None, left),
                    "stale_budget",
                )
                graph.add(
                    c,
                    self.book,
                    self.run,
                    (
                        graph.Task(
                            task, "check", current.snapshot_id, stamp, "W02", parent=self.parent
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO inquiry_steps VALUES(?,?,?,?,?,?,?,?,NULL)",
                    (*ids, self.context, task, left, stamp),
                )
                return Change(current, (RecordRef(self.book, "审题", task, 1),), successors=(task,))

            live = self.service.guard(self.lease or self.claim(self.parent), parent_req)
            gateway.committer.apply("inquiry_open", parent_req, guard=live, write=attach)
            self.lease = None
        else:
            require(old["task_id"] == task and old["fingerprint"] == stamp, "changed_packet")

        def check(batch):
            return verify(batch, topics, self.hits, job.tools)

        def write(c, current, accepted, ref):
            require(self.search.view(c, self.parent, waiting=True) == self.view, "changed_view")
            value = accepted.value
            pool, remaining = budget(c, self.book, self.parent, LOOK)
            rows = []
            for i, r in enumerate(self.fresh(value).values(), 1):
                item = r.请求.model_dump()
                target = asdict(topics[r.题号].query)
                question = canonical(dict(题号=r.题号, 请求=item))
                pin = fingerprint([self.context, question, target])
                rows.append((self.book, task, i, pin, question, canonical(target), self.context))
            charge = int(bool(rows and remaining))
            c.execute(
                "INSERT INTO tool_rounds VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.book,
                    task,
                    self.parent,
                    pool,
                    value.操作,
                    charge,
                    remaining - charge,
                    self.context,
                    ref,
                ),
            )
            if charge:
                c.executemany(
                    "INSERT INTO tool_evidence VALUES(?,?,?,?,?,?,?,NULL,NULL,'pending',NULL,NULL)",
                    rows,
                )
            return Change(current, (RecordRef(self.book, "查证决定", task, 1),))

        if not old or self.db.read(lambda c: graph.current(c, self.book, task)["state"]) != "done":
            self.check()
            submit(gateway, job, self.claim, expected=stamp, check=check, write=write)
        call = self.service.latest(task)
        saved = journal.load(self.db, call)
        row = self.db.read(
            lambda c: c.execute(
                "SELECT * FROM tool_rounds WHERE book_id=? AND task_id=?", (self.book, task)
            ).fetchone()
        )
        require(
            saved
            and saved.status == "accepted"
            and saved.key == job.schema.key
            and row
            and row["result_ref"] == saved.result_ref
            and row["context_hash"] == self.context,
            "unverified_decision",
        )
        result = job.schema.receive(packet.compiled, saved.result.reply, check=check)
        require(isinstance(result, Accepted), "unverified_decision")
        return (
            result.value,
            parent_req,
            task,
            self.fresh(result.value) if row["charged"] else {},
            old["readings"] if old else None,
        )

    def fresh(self, batch):
        def clue(n, args):
            return n, args.get("新线索", "").strip() if args["操作"] == LOOK else (
                args["材料编号"],
                args["起段偏移"],
                args["止段偏移"],
            )

        known = {clue(q["题号"], q["请求"]) for h in self.history for q in h["请求"]}
        return {
            r.题号: r
            for r in batch.条目
            if isinstance(r, More) and clue(r.题号, r.请求.model_dump()) not in known
        }

    def _query(self, question, row):
        args = row.请求
        if isinstance(args, Expand):
            hit = materials(question.number, self.hits)[args.材料编号]
            text = self.search.expand(self.parent, hit, args.起段偏移, args.止段偏移)
            return [
                self.db.read(
                    lambda c, s=s: replace(
                        hit,
                        position=(hit.position[0], s.paragraph),
                        citation=self.search.reopen(c, self.view, (hit.position[0], s.paragraph)),
                    )
                )
                for s in text.spans
            ]
        words = (question.query.text, args.对象, args.问题, args.已有线索, args.新线索)
        q = replace(question.query, text=" ".join(dict.fromkeys(words)))
        result = self.search.ask(self.parent, q)
        if result.status == Status.TIMEOUT:
            raise TimeoutError("retry_lookup")
        require(result.status in (Status.OK, Status.EMPTY), result.reason or "unavailable_evidence")
        return result.hits

    def resolve(self, req, task, stored, items, topics, *, cover=False):
        key = "cover" if cover else "read"
        if cover:
            stored = self.db.read(
                lambda c: c.execute(
                    "SELECT readings FROM inquiry_steps WHERE book_id=? AND task_id=?",
                    (self.book, task),
                ).fetchone()[0]
            )
        received = json.loads(stored) if stored else {}
        if key not in received:
            positions = {}
            for n, item in items.items():
                topic = topics[n]
                if cover:
                    try:
                        hits = [
                            h
                            for span in topic.coverage
                            for h in self.search.cover(self.parent, *span)
                        ]
                    except MaterialError as err:
                        if str(err) not in {"missing_coverage", "outside_scope"}:
                            raise
                        hits = None
                else:
                    hits = self._query(topic, item)
                positions[n] = None if hits is None else [address(h) for h in hits]
            received[key] = positions

            def write(c, current):
                require(
                    c.execute(
                        "UPDATE inquiry_steps SET readings=? WHERE book_id=? AND task_id=? AND readings IS ?",
                        (canonical(received), self.book, task, stored),
                    ).rowcount
                    == 1,
                    "duplicate_read",
                )
                if not cover:
                    for pos, values in enumerate(positions.values(), 1):
                        state = "ok" if values else "empty"
                        c.execute(
                            """UPDATE tool_evidence SET status=?,coverage=?,gap=?
                            WHERE book_id=? AND task_id=? AND position=? AND status='pending'""",
                            (
                                state,
                                canonical(values) if values else None,
                                None if values else "未找到",
                                self.book,
                                task,
                                pos,
                            ),
                        )
                return Change(current, (RecordRef(self.book, "取证回执", task, 1),))

            self.owner.gateway.committer.apply(
                "inquiry_cover" if cover else "inquiry_read",
                req,
                guard=lambda c: self.search.view(c, self.parent) == self.view,
                write=write,
            )
        positions = {int(n): v for n, v in received[key].items()}
        require(positions.keys() == items.keys(), "wrong_readings")
        report = {}
        pending = {}
        history = []
        for n, item in items.items():
            values = positions[n]
            if not cover:
                history.append(dict(题号=n, 请求=item.请求.model_dump()))
            if values is None:
                self.readings.append(Readback(n, task, "范围全查", (), "partial", 0))
                report[n] = "范围不完整"
                continue
            new = self.db.read(
                lambda c, v=values: [reopen(self.search, c, self.view, x) for x in v]
            )
            old = self.hits[n]
            added = [h for h in new if h.citation not in {x.citation for x in old}]
            old.extend(dict.fromkeys(added))
            places = tuple(h.position for h in new)
            self.readings.append(
                Readback(
                    n,
                    task,
                    "范围全查" if cover else item.请求.操作,
                    places,
                    "ok" if new else "empty",
                    len(added),
                )
            )
            report[n] = dict(命中=places, 新增=len(added)) if new else "未找到"
            if cover or added or not new and not self.history:
                pending[n] = topics[n]
        self.history.append(dict(类型="范围全查" if cover else "补查", 请求=history, 结果=report))
        return pending
