"""K01. Read a locked non-final volume and authorize only a P03 planning successor."""

from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check, number
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import decision_profile
from novel.planning.replan import lookup
from novel.prompts.compile import CompileError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger, materials, protocol


def _next(c, book):
    return c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)).fetchone()[0]


class Handoff:
    def __init__(self, gateway, store, receiver, snapshot, *, profiles=None, limit=None, look=()):
        self.gateway, self.store, self.receiver = gateway, store, receiver
        self.service = gateway.service
        self.db, self.book = self.service.db, self.service.book
        self.snapshot = snapshot
        self.profiles = profiles or {}
        self.look = look
        self.limit = limit
        if limit is not None:
            number(limit, 1)
        check(
            self.book == snapshot.book_id
            and receiver.role == "F02"
            and (not look or len(look) == 2 and all(type(s) is str and s.strip() for s in look)),
            "wrong_handoff_scope",
        )

    def _read(self, c):
        return ledger.state(c, self.store, self.snapshot)

    def _job(self, turn, n):
        key = turn.key
        s = self.snapshot
        profile = self.profiles.get(key)
        if turn.step:
            blocks = materials.blocks(turn.unit)
            model = protocol.Answer
            tools = ()
        else:
            blocks, tools, model = lookup.build(turn.unit)
            profile = decision_profile(profile, tools)
        request = Request(
            self.book, "planning", n, f"读卷{n}", s, dict(scope=turn.scope, step=turn.step)
        )
        return Job(
            request,
            ReplySchema(key, model, route=self.gateway.route_for(key, profile)),
            blocks,
            replace(self.receiver, role=key.card),
            "planning",
            "卷末交接",
            s.last_chapter,
            0,
            chapter=s.last_chapter,
            step=turn.step or 1,
            tools=tools,
            profile=profile,
        )

    def _start(self, doc):
        ends = []
        start = doc.first
        while start <= doc.last:
            end = min(doc.last, start + (self.limit or len(doc.frames)) - 1)
            while True:
                unit = materials.part(doc, start, end)
                trial = self._job(ledger.Turn(len(ends) + 1, unit, "0" * 64), 2**62)
                try:
                    self.gateway.prepare(trial)
                    break
                except CompileError as err:
                    if str(err) != "split_required" or start == end:
                        raise
                    end = (start + end) // 2
            ends.append(end)
            start = end + 1
        look = self.look if len(ends) > 1 else ()

        def freeze(c):
            check(graph.head(c, self.book) == self.snapshot, "stale_handoff")
            c.execute(
                "INSERT INTO handoff_ranges VALUES(?,?,?,?,?) ON CONFLICT(book_id,root) DO NOTHING",
                (
                    self.book,
                    doc.root,
                    doc.volume,
                    doc.basis(ends, look),
                    canonical(dict(ends=ends, look=look)),
                ),
            )

        self.db.write(freeze)

    def schedule(self):
        state = self.db.read(self._read)
        if not state.ends:
            self._start(state.doc)
            state = self.db.read(self._read)
        pending = [x for x in state.pending if not x.task]
        if pending:
            n = self.db.read(lambda c: _next(c, self.book))
            packets = [
                (t, n + i, self.gateway.prepare(self._job(t, n + i)).frozen.fingerprint)
                for i, t in enumerate(pending)
            ]

            def reserve(c):
                live = self._read(c)
                if live.pending != state.pending:
                    return
                tasks = tuple(
                    graph.Task(
                        k,
                        "check",
                        self.snapshot.snapshot_id,
                        "卷末核读",
                        t.key.card + "." + t.key.mode,
                        chapter=self.snapshot.last_chapter,
                    )
                    for t, k, _ in packets
                )
                graph.add(c, self.book, "planning", tasks)
                c.executemany(
                    "INSERT INTO handoff_turns VALUES(?,?,?,?,?,?,NULL)",
                    [(self.book, state.doc.root, t.step, t.scope, k, pin) for t, k, pin in packets],
                )

            self.db.write(reserve)
            state = self.db.read(self._read)
        return tuple(x.step for x in state.pending)

    def unit(self, step):
        return self.db.read(self._read).turn(step).unit

    def job(self, step):
        turn = self.db.read(self._read).turn(step)
        check(turn.task and not turn.selected, "inactive_handoff_turn")
        return self._job(turn, turn.task)

    def _claim(self, n, scope, key):
        logical = LogicalKey(f"{self.book}.task", "planning", "root", key, "main", n)
        return self.service.claim(n, scope, logical)

    def execute(self, step):
        state = self.db.read(self._read)
        turn = state.turn(step)
        if turn.selected:
            return turn.result
        check(turn.task, "missing_handoff_task")
        job = self._job(turn, turn.task)

        def valid(answer):
            try:
                turn.validate(answer)
                return True
            except ValueError:
                return False

        def save(c, current, accepted, ref):
            active = self._read(c).turn(step)
            check(active == turn, "changed_handoff_turn")
            stamp = turn.stamp(ref, accepted.value)
            c.execute(
                "UPDATE handoff_turns SET selected=? WHERE book_id=? AND task_id=?",
                (stamp, self.book, turn.task),
            )
            return Change(current, (RecordRef(self.book, "卷末核读", turn.task, step),))

        submit(
            self.gateway,
            job,
            lambda n: self._claim(n, "卷末核读", turn.key.card),
            expected=turn.packet,
            check=valid,
            write=save,
        )
        return self.db.read(self._read).turn(step).result

    def result(self):
        last = self.db.read(self._read).final
        check(last is not None, "missing_handoff_group")
        return last

    def adopt(self):
        state = self.db.read(self._read)
        req = ledger.request(state)
        b = self.book
        root = state.doc.root
        commit = self.gateway.committer
        saved = commit.lookup("handoff", req)
        if saved:
            return saved

        def save(c, head):
            check(self._read(c) == state, "changed_handoff")
            graph.report(c, b, root, req.fingerprint)
            graph.approve(c, b, root)
            tasks = c.execute(
                "SELECT task_id FROM handoff_turns WHERE book_id=? AND root=?", (b, root)
            )
            graph.seal(c, b, (root, *(r[0] for r in tasks)))
            n = _next(c, b)
            graph.add(
                c,
                b,
                "planning",
                (
                    graph.Task(
                        n,
                        "plan",
                        head.snapshot_id,
                        f"第{state.doc.volume + 1}卷",
                        "P03",
                        chapter=head.last_chapter + 1,
                    ),
                ),
            )
            return Change(
                head, (RecordRef(b, "卷末交接", state.doc.volume, head.memory),), successors=(n,)
            )

        lease = self._claim(root, f"第{state.doc.volume}卷末交接", "F02")
        return commit.apply("handoff", req, guard=self.service.guard(lease, req), write=save)
