"""A graph decision is signed separately from adoption of its proposed work."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import Domain, RecordRef, Request
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted, ReplySchema
from novel.gateway.tools import budget
from novel.gateway.tools.protocol import Read, Return, decision_profile, fingerprint, require
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.storage.sqlite.sources import load
from novel.workflow import graph

from .items import lineage, reusable
from .protocol import ASK, LOOK, READ, Ask, Direct, Divide, Need, Reuse, catalog, options


@dataclass(frozen=True, slots=True)
class Turn:
    request: Request
    packet: str
    left: int
    choices: list
    answer: object

    @property
    def task(self):
        return self.request.task_id


class Session:
    def __init__(self, owner, parent, ticket, brief, lease):
        self.owner = owner
        self.gateway = owner.gateway
        self.service = self.gateway.service
        self.committer = self.gateway.committer
        self.search = owner.inquiry.search
        self.db = self.service.db
        self.book = self.service.book
        self.parent, self.ticket, self.brief, self.lease = parent, ticket, brief, lease
        self.evidence = {f"M{i}": q for i, q in enumerate(brief.materials, 1)}

        def read(c):
            row = graph.current(c, self.book, parent)
            self.view = self.search.view(c, parent, waiting=True)
            require(
                self.view
                and self.view.role in {"P01", "P03", "P07", "P05"}
                and row["kind"] != "idea",
                "unapproved_host",
            )
            self.run_id = row["run_id"]
            self.depth, self.chapter = row["depth"], row["chapter"]
            self.ancestors = lineage(c, self)
            self.live(c)

        self.db.read(read)
        self.basis = fingerprint([asdict(replace(self.view, task=0)), asdict(brief), self.chapter])
        self.context = fingerprint([self.basis, parent, self.run_id])

    def live(self, c):
        v = self.search.view(c, self.parent, waiting=True)
        require(v and v == self.view, "changed_scope")
        lineage(c, self)
        for hit in self.brief.topic.known if self.brief.topic else ():
            require(self.search.reopen(c, v, hit.position) == hit.citation, "changed_source")
        for q in self.brief.evidence:
            require(
                q.source.domain == Domain.COMMISSION and q.source.revision == v.snapshot.commission,
                "wrong_commission",
            )
            load(c, self.search.store, q.source).verify(q)
        return True

    def number(self, key):
        token = fingerprint([self.book, self.parent, self.ticket, key])
        return (3 << 59) + int(token[:14], 16)

    def _claim(self, task):
        return self.service.claim(
            task, "专项受理", LogicalKey(f"{self.book}.task", "专项", "登记", "split", "main", task)
        )

    def _job(self, req, key, slots, lookups, choices, request):
        b = self.brief
        v = self.view
        host = key.card == "B03"
        enabled = set()
        if b.topic and lookups and v.cutoff:
            enabled.add(LOOK)
            if b.topic.known:
                enabled.add(READ)
        if b.editable and slots:
            enabled.add(ASK)
        registry = load_registry()
        tools = tuple(a for a in registry.rounds[key].actions if a in enabled)
        if host and not tools:
            return None
        ref = RecordRef(self.book, "专项请求", req.task_id, 1)

        def block(slot, info):
            return Block(slot, canonical(info), ref)

        goal = dict(问题=b.question, 决定=b.decision, 核验=b.acceptance, 允许修改=b.editable)
        label = "可见依据" if host else "依据"
        limits = dict(可查轮数=lookups, 剩余层数=2 - self.depth, 剩余节点=slots, 拆分预留合并=1)
        if host:
            blocks = [block("任务", goal), block("回执和余额", limits)]
            models = options(tools)
        else:
            goal["请求"] = request.model_dump()
            limits.update(可学习=b.learning, 可查证=bool(b.topic))
            blocks = [
                block("父问题", goal),
                block(
                    "设计",
                    dict(
                        本书初拟=b.independent,
                        已有成果={f"R{i}": r[2] for i, r in enumerate(choices, 1)},
                    ),
                ),
                block("专项目录", catalog()),
                block("余量", limits),
            ]
            models = (Reuse, Need, Direct, Divide)
        blocks.append(
            block(
                label,
                dict(
                    任务=b.decision,
                    已读材料=[k for k in self.evidence if host or k in request.前提],
                ),
            )
        )
        for name, q in self.evidence.items():
            if host or name in request.前提:
                blocks.extend(
                    (
                        block(
                            label,
                            dict(
                                材料编号=name, 首段=q.spans[0].paragraph, 末段=q.spans[-1].paragraph
                            ),
                        ),
                        Block(label, q.quote, q),
                    )
                )
        profile = decision_profile(self.owner.profiles.get(key), tools)
        route = self.gateway.route_for(key, profile)
        receiver = replace(self.owner.inquiry.receiver, role=key.card, provider=route.provider)
        return Job(
            req,
            ReplySchema(key, models, route=route),
            tuple(blocks),
            receiver,
            "planning",
            v.address or "规划视角",
            v.cutoff,
            v.day or 0,
            chapter=self.chapter or 0,
            tools=tools,
            profile=profile,
            optional=True,
        )

    def decide(self, request=None):
        key = RoundKey("B03", self.view.role) if request is None else RoundKey("P04")
        ids = (self.book, self.parent, self.ticket, key.card)
        task = self.number(key.card)

        def limits(c):
            row = c.execute(
                "SELECT * FROM split_turns WHERE book_id=? AND parent=? AND ticket=? AND card=?",
                ids,
            ).fetchone()
            if row:
                require(
                    row["context_hash"] == self.context and row["task_id"] == task,
                    "changed_request",
                )
                return row, row["slots"], row["lookups"], json.loads(row["reusable"])
            return (
                None,
                budget(c, self.book, self.parent, ASK)[1],
                budget(c, self.book, self.parent, LOOK)[1],
                reusable(c, self, request) if request else [],
            )

        old, slots, lookups, choices = self.db.read(limits)
        req = Request(
            self.book,
            self.run_id,
            task,
            "split_" + str(task),
            self.view.snapshot,
            {"decision": self.context, "card": key.card},
            parent=self.parent,
        )
        job = self._job(req, key, slots, lookups, choices, request)
        if not job:
            return None
        packet = self.gateway.prepare(job)
        stamp = packet.frozen.fingerprint
        if old is None:
            parent_req = replace(req, task_id=self.parent, parent=None, payload={"packet": stamp})

            def attach(c, head):
                self.live(c)
                require(limits(c) == (None, slots, lookups, choices), "changed_budget")
                graph.add(
                    c,
                    self.book,
                    self.run_id,
                    (
                        graph.Task(
                            task, "check", head.snapshot_id, stamp, key.card, parent=self.parent
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO split_turns VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (*ids, task, self.context, stamp, slots, lookups, canonical(choices)),
                )
                return Change(head, (RecordRef(self.book, "受理项", task, 1),), successors=(task,))

            lease = self.lease or self._claim(self.parent)
            self.committer.apply(
                "split_open", parent_req, guard=self.service.guard(lease, parent_req), write=attach
            )
            self.lease = None
        else:
            require(stamp == old["packet"], "changed_packet")

        def check(value):
            if isinstance(value, Ask):
                return set(value.前提) <= {"任务", *self.evidence} and set(value.可改范围) <= set(
                    self.brief.editable
                )
            if isinstance(value, Read):
                known = self.brief.topic.known
                return len(value.条目) == 1 and any(
                    value.条目[0].材料编号 == f"M{i}" for i in range(1, len(known) + 1)
                )
            if isinstance(value, Return):
                for e in value.依据:
                    q = self.evidence.get(e.材料编号)
                    if (
                        not q
                        or q.spans[0].paragraph != e.段号
                        or not q.quote.find(e.引句) == q.quote.rfind(e.引句) >= 0
                    ):
                        return False
            return True

        def write(c, head, accepted, ref):
            self.live(c)
            return Change(head, (RecordRef(self.book, "受理决定", task, 1),))

        def current(c):
            self.live(c)
            return graph.current(c, self.book, task)

        if self.db.read(current)["state"] != "done":
            submit(self.gateway, job, self._claim, expected=stamp, check=check, write=write)
        saved = journal.load(self.db, self.service.latest(task))
        require(
            saved
            and saved.status == "accepted"
            and saved.key == key
            and saved.result_ref == self.db.read(current)["result_ref"],
            "missing_decision",
        )
        response = job.schema.receive(packet.compiled, saved.result.reply, check=check)
        require(isinstance(response, Accepted), "invalid_decision")
        return Turn(req, stamp, slots, choices, response.value)
