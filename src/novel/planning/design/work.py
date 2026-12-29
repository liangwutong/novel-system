"""Frozen work is subordinate to the admitted P04 split. No second scheduler."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import RecordRef, Request
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted
from novel.gateway.tools.protocol import fingerprint, require
from novel.learning.receipts import _stops
from novel.memory.search import _key
from novel.planning.split import load
from novel.planning.split.items import subset
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import protocol


def current(c, book, task):
    return c.execute(
        "SELECT * FROM design_work WHERE book_id=? AND node=? AND retired IS NULL", (book, task)
    ).fetchone()


def state(c, owner, node):
    s = owner.s
    row = graph.current(c, s.book, node.task)
    require(row["parent"] == s.parent and load(c, s.book, node.task) == node, "wrong_parent")
    v = s.view
    if node.role in ("W02", "P05"):
        v = s.search.authority(c, row)
        require(
            v and v.task == node.task and v.role == node.role and subset(v, s.view), "changed_view"
        )
        if node.role == "W02":
            require(replace(v, role=s.view.role, task=s.parent) == s.view, "changed_view")
        elif row["state"] not in ("done", "blocked"):
            for hit in s.brief.topic.known if s.brief.topic else ():
                if hit.citation in (s.evidence.get(k) for k in node.data["输入"]):
                    require(s.search.reopen(c, v, hit.position) == hit.citation, "changed_input")
    material = owner.read(c, node) if owner.read else protocol.State(s.basis)
    require(
        material.version.strip() and all(f.source in node.data["输入"] for f in material.facts),
        "missing_basis",
    )
    return replace(material, version=fingerprint([material.version, asdict(v)]))


def saved(c, owner, node, *, check=True):
    s = owner.s
    row = current(c, s.book, node.task)
    t = graph.current(c, s.book, node.task)
    require(t["state"] == "done" and row and row["digest"], "missing_result")
    body = json.loads(row["result"])
    require(
        fingerprint([node.task, row["generation"], row["inputs"], body]) == row["digest"]
        and (t["result_ref"] == row["digest"] if not body["empty"] else t["outcome"] == "empty"),
        "changed_result",
    )
    if check:
        require(body["state"] == fingerprint(asdict(state(c, owner, node))), "expired_design")
        if body["trial"]:
            model = protocol.Combined if node.role == "P06" else protocol.Proposal
            trial = owner.trial and owner.trial(node, model.model_validate(body["value"]))
            require(trial and trial.seal() == body["trial"], "expired_route")
        if body["reading"]:
            packet = body["reading"]
            require(
                c.execute(
                    """SELECT 1 FROM design_calls d JOIN learning_uses u USING(book_id,task_id,packet)
                JOIN send_reviews r ON r.book_id=d.book_id AND r.target_task=d.task_id AND r.packet=d.packet
                WHERE d.book_id=? AND d.node=? AND d.generation=? AND d.step='merge' AND d.packet=?
                AND r.decision='可发送' AND NOT r.revoked""",
                    (s.book, node.task, row["generation"], packet),
                ).fetchone()
                and all(kind == "index" for _, kind in _stops(c, s.book, packet)),
                "expired_example",
            )
        for local, pin in body["pins"]:
            prereq = owner.nodes[local]
            require(saved(c, owner, prereq)["digest"] == pin, "expired_design")
    return dict(
        body,
        generation=row["generation"],
        digest=row["digest"],
        role=node.role,
        optional=node.data["是否可跳过"],
    )


@dataclass
class Work:
    owner: object
    node: object
    generation: int
    state: protocol.State
    results: dict
    inputs: str
    reading: str | None = None

    @property
    def session(self):
        return self.owner.s

    @property
    def data(self):
        return self.node.data

    @property
    def evidence(self):
        return {k: self.session.evidence[k] for k in self.data["输入"] if k != "任务"}

    @classmethod
    def begin(cls, c, owner, node):
        s = owner.s
        s.live(c)
        status = graph.current(c, s.book, node.task)
        old = current(c, s.book, node.task)
        require(
            status["state"] in ("ready", "running")
            or (status["state"] == "waiting" and old and not status["reason"]),
            "not_ready",
        )
        material = state(c, owner, node)
        prior = {n: saved(c, owner, owner.nodes[n]) for n in node.data["前置序号"]}
        stamp = fingerprint(
            [s.context, node.data, asdict(material), [(i, a["digest"]) for i, a in prior.items()]]
        )
        if old:
            require(not old["digest"] and old["inputs"] == stamp, "changed_design")
            n = old["generation"]
        else:
            n = c.execute(
                "SELECT COALESCE(MAX(generation),0)+1 FROM design_work WHERE book_id=? AND node=?",
                (s.book, node.task),
            ).fetchone()[0]
            c.execute(
                "INSERT INTO design_work(book_id,node,generation,inputs) VALUES(?,?,?,?)",
                (s.book, node.task, n, stamp),
            )
        return cls(owner, node, n, material, prior, stamp)

    def live(self, c):
        s = self.session
        s.live(c)
        row = current(c, s.book, self.node.task)
        require(
            row
            and not row["result"]
            and row["generation"] == self.generation
            and row["inputs"] == self.inputs
            and state(c, self.owner, self.node) == self.state,
            "changed_design",
        )
        for i, old in self.results.items():
            require(
                saved(c, self.owner, self.owner.nodes[i])["digest"] == old["digest"],
                "changed_prerequisite",
            )
        return True

    def lookup(self, question, condition):
        s = self.session
        v = s.db.read(lambda c: s.search.view(c, self.node.task, waiting=True))
        require(v and subset(v, s.view), "changed_view")
        # Rebind only original hits already reopened in this node's visible scope.
        known = []
        for hit in s.brief.topic.known:
            if hit.citation in self.evidence.values():
                require(hit.scope == _key(s.view, hit), "changed_hit")
                known.append(replace(hit, scope=_key(v, hit)))
        topic = replace(s.brief.topic, question=question, condition=condition, known=tuple(known))
        return s.owner.inquiry.run(self.node.task, "proof_" + str(self.generation), (topic,))

    def request(self, step, *, own=False):
        s = self.session
        token = fingerprint([s.book, self.node.task, self.generation, step])
        task = self.node.task if own else (4 << 59) + int(token[:14], 16)
        return Request(
            s.book,
            s.run_id,
            task,
            "design_" + token,
            s.view.snapshot,
            dict(inputs=self.inputs, generation=self.generation, stage=step),
            parent=None if own else self.node.task,
        )

    def call(self, job, *, dispatch=None):
        s = self.session
        req = job.request
        task = req.task_id
        step = req.payload["stage"]
        packet = s.gateway.prepare(job)
        stamp = packet.frozen.fingerprint
        ids = (s.book, self.node.task, self.generation, step)

        def previous(c):
            self.live(c)
            return c.execute(
                "SELECT task_id,packet FROM design_calls WHERE book_id=? AND node=? AND generation=? AND step=?",
                ids,
            ).fetchone()

        old = s.db.read(previous)
        if not old:
            parent = replace(req, task_id=self.node.task, parent=None, payload={"packet": stamp})

            def attach(c, head):
                self.live(c)
                graph.add(
                    c,
                    s.book,
                    s.run_id,
                    (
                        graph.Task(
                            task,
                            "check",
                            head.snapshot_id,
                            stamp,
                            job.schema.key.card,
                            parent=self.node.task,
                            optional=step == "merge",
                        ),
                    ),
                )
                c.execute("INSERT INTO design_calls VALUES(?,?,?,?,?,?)", (*ids, task, stamp))
                return Change(head, (RecordRef(s.book, "专项轮", task, 1),), successors=(task,))

            lease = s._claim(self.node.task)
            s.committer.apply(
                "design_open", parent, guard=s.service.guard(lease, parent), write=attach
            )
        else:
            require(tuple(old) == (task, stamp), "changed_packet")

        def check(value):
            return protocol.check(self, value)

        def write(c, head, accepted, ref):
            self.live(c)
            return Change(head, (RecordRef(s.book, "专项答复", task, 1),))

        def read(c):
            self.live(c)
            return graph.current(c, s.book, task)

        if s.db.read(read)["state"] != "done":
            if dispatch:
                dispatch(job, stamp, check, write)
            else:
                submit(s.gateway, job, s._claim, expected=stamp, check=check, write=write)
        if step == "merge" and s.db.read(read)["outcome"] == "empty":
            return None
        reply = journal.load(s.db, s.service.latest(task))
        require(
            reply
            and reply.status == "accepted"
            and reply.key == job.schema.key
            and reply.result_ref == s.db.read(read)["result_ref"],
            "missing_response",
        )
        accepted = job.schema.receive(packet.compiled, reply.result.reply, check=check)
        require(isinstance(accepted, Accepted), "changed_answer")
        if step == "merge":
            self.reading = stamp
        return accepted.value

    def finish(self, value, used=(), *, blocked=None, trial=None, missing=()):
        s = self.session
        task = self.node.task
        body = dict(
            state=fingerprint(asdict(self.state)),
            pins=[(i, self.results[i]["digest"]) for i in used],
            value=value,
            empty=value is None,
            trial=trial,
            reading=self.reading,
            missing=missing,
            readings=list(
                dict.fromkeys(
                    [
                        *(packet for i in used for packet in self.results[i]["readings"]),
                        *([self.reading] if self.reading else []),
                    ]
                )
            ),
        )
        stamp = fingerprint([task, self.generation, self.inputs, body])
        req = self.request("finish", own=True)
        req = replace(req, payload={"result": stamp, "hold": blocked})

        def persist(c):
            c.execute(
                "UPDATE design_work SET result=?,digest=? WHERE book_id=? AND node=? AND generation=?",
                (canonical(body), stamp, s.book, task, self.generation),
            )

        if blocked == "inquiry_missing":
            # H02 already blocked the host. Preserve its gap without taking a new lease.
            def hold(c):
                self.live(c)
                row = graph.current(c, s.book, task)
                require(row["state"] == "blocked" and row["reason"] == blocked, "wrong_hold")
                persist(c)

            return s.db.write(hold)

        def write(c, head):
            self.live(c)
            if blocked:
                graph.block(c, s.book, task, blocked, "review_evidence")
            else:
                if value is None:
                    graph.skip(c, s.book, task, "empty")
                else:
                    graph.report(c, s.book, task, stamp)
                    graph.approve(c, s.book, task)
            persist(c)
            return Change(
                head,
                (
                    RecordRef(
                        s.book, "专项结果" if not blocked else "专项缺项", task, self.generation
                    ),
                ),
            )

        lease = s._claim(task)
        return s.committer.apply(
            "design_finish", req, guard=s.service.guard(lease, req), write=write
        )
