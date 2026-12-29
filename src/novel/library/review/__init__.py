"""C07. One external edition, one independent joint reading, at most one evidence expansion."""

from novel.core.material import Domain, RecordRef, Request
from novel.core.material.model import identifier
from novel.core.rights import Action, Selection
from novel.core.rights.policy import digest, fingerprint, require
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, External
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import Decision, Issue, Outcome, Supplement, bounds, check_more, outcome, proof

__all__ = ["Decision", "Issue", "Outcome", "Review", "Supplement"]


def _blocks(req, issue, local, ranges):
    def position(i, revision, w):
        return dict(材料号=i, 版=revision, 首段=w.first, 末段=w.last)

    def block(slot, value):
        return Block(slot, value, RecordRef(req.book_id, slot, req.task_id, 1), "private")

    v = issue.variant
    labels = dict(
        疑点号=issue.number,
        类型=issue.case.kind,
        本书=[position(i, q.source.revision, bounds(q)) for i, q in enumerate(local, 1)],
        原作=[position(i, v.external[0].source.revision, w) for i, w in enumerate(ranges, 1)],
        对应次序=v.pairs,
        人物对应=v.roles,
        待辨拆并=v.changes,
        待辨条件数=len(v.rare),
    )
    return (
        block(
            "疑点",
            canonical(labels)
            + "。双方材料先本书后原作，按各侧顺序编号。依实际段号逐字引句，重句附能唯一定位的扩引，否则扩引留空。"
            "补证的缺口列一侧、同侧锚点材料号及缺失段号范围。仅报新缺段，其他情形缺口留空。",
        ),
        *(
            Block(
                "双方材料",
                q.quote,
                q,
                "draft" if q.source.domain is Domain.CANDIDATE else "visible",
            )
            for q in local
        ),
        block("事件前后", issue.context),
        block("独立构想", canonical(dict(委托=issue.commission, 本书独立依据=issue.independent))),
        block(
            "修改边界",
            canonical(dict(可改依赖顺序=issue.editable, 已锁=issue.locked))
            + "。影响只填以上编号。需改且不牵涉锁定处时填受影响的最早可改编号并选公开保留事项，"
            "否则最早可改填空串，公开保留填空表。缺证时在未明处写待核，不编造引句。",
        ),
    )


class Review:
    def __init__(self, gateway, reader, use, grant, *, profiles=None, local_reader=None):
        require(
            reader is gateway.authority.reader
            and use.mode is Action.COMPARE
            and use.purpose == "review"
            and use.receiver
            and use.receiver.role == "L07",
            "joint_scope",
        )
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.reader = reader
        self.local_reader = reader if local_reader is None else local_reader
        self.use = use
        self.grant = grant
        self.profiles = profiles or {}

    def _originals(self, issue):
        v = issue.variant
        require(
            v in issue.case.variants
            and issue.case.local
            and v.external
            and v.ref.version == self.grant.catalog
            and v.ref.mode == "compare",
            "review_edition",
        )
        originals = {}
        for r in v.readings:
            require(
                r.use.mode is Action.COMPARE
                and not r.use.receiver
                and r.use.purpose == v.ref.purpose,
                "local_reading",
            )
            current = self.local_reader.recheck(r, r.fingerprint, r.use)
            for cite, sel in zip(current.citations, current.selections, strict=True):
                require(
                    sel.grant.catalog == v.ref.version
                    and sel.grant.fingerprint == v.ref.stamp
                    and v.ref.bounds.covers(sel.bounds),
                    "review_origin",
                )
                originals[cite] = sel.bounds
        require(all(q in originals for q in v.external), "unbound_quote")
        return tuple(originals[q] for q in v.external)

    def _register(self, req, packet, issue, extra):
        from .rights import bind

        stamps = (issue.variant.ref.stamp, self.grant.fingerprint)

        def register(c):
            require(graph.head(c, self.book) == req.expected, "changed_book")
            version = issue.variant.ref.version
            ids = (self.book, issue.number, version, issue.candidate, int(extra))
            row = c.execute(
                """SELECT task_id,packet FROM originality_reviews WHERE
                (book_id,issue,version,candidate,supplement)=(?,?,?,?,?)""",
                ids,
            ).fetchone()
            if row:
                require(tuple(row) == (req.task_id, packet), "changed_review")
                bind(c, self.book, req.task_id, stamps, existing=True)
                return graph.current(c, self.book, req.task_id)["state"] == "done"
            if extra:
                require(
                    not c.execute(
                        """SELECT 1 FROM originality_reviews
                    WHERE (book_id,issue,version)=(?,?,?) AND supplement=1""",
                        ids[:3],
                    ).fetchone(),
                    "supplement_spent",
                )
            graph.create(c, self.book, req.run_id, req.expected.snapshot_id)
            task = graph.Task(req.task_id, "check", req.expected.snapshot_id, packet, "L07")
            graph.add(c, self.book, req.run_id, (task,))
            c.execute(
                "INSERT INTO originality_reviews VALUES(?,?,?,?,?,?,?)", (*ids, req.task_id, packet)
            )
            bind(c, self.book, req.task_id, stamps)
            return False

        return self.db.write(register)

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", "L07", "source", "review", "main", task)
        return self.service.claim(task, "合读", key)

    def _send(self, job, packet, issue, extra, check):
        req = job.request

        def write(c, head, accepted, ref):
            return Change(head, (RecordRef(self.book, "合读", req.task_id, 1),))

        if not self._register(req, packet.frozen.fingerprint, issue, extra):
            submit(
                self.gateway,
                job,
                self._claim,
                expected=packet.frozen.fingerprint,
                check=check,
                write=write,
            )
        selected = self.db.read(lambda c: graph.current(c, self.book, req.task_id))
        call = self.service.latest(req.task_id)
        require(selected["state"] == "done" and call and call.state == "complete", "not_reviewed")
        saved = journal.load(self.db, call)
        require(
            saved
            and saved.status == "accepted"
            and saved.key == job.schema.key
            and saved.result_ref == selected["result_ref"],
            "invalid_review_reply",
        )
        accepted = job.schema.receive(packet.compiled, saved.result.reply, check=check)
        require(isinstance(accepted, Accepted), "invalid_review_reply")
        return accepted.value

    def _ask(self, issue, more=None):
        extra = more is not None
        ranges = self._originals(issue)
        local = issue.case.local
        if extra:
            ranges += more.external
            local += more.local
        sections = tuple(Selection(self.grant, w) for w in ranges)
        branch = next((q.source.branch for q in local if q.source.branch), None)
        pin = fingerprint([issue.number, issue.variant.ref.version, issue.candidate, extra])
        head = self.gateway.committer.current()
        task = (1 << 59) + int(pin[:14], 16)
        req = Request(
            self.book,
            "L07_" + pin,
            task,
            "review_" + pin,
            head,
            dict(
                issue=issue.number,
                candidate=issue.candidate,
                version=issue.variant.ref.version,
                group=issue.case.group,
                basis=fingerprint([issue.variant.ref.key, issue.variant.rare]),
                origin=[r.fingerprint for r in issue.variant.readings],
            ),
            branch=branch,
        )
        key = RoundKey("L07", issue.mode)
        profile = self.profiles.get(key)
        schema = ReplySchema(key, Decision, route=self.gateway.route_for(key, profile))
        job = Job(
            req,
            schema,
            _blocks(req, issue, local, ranges),
            self.use.receiver,
            "review",
            "独立合读",
            head.last_chapter,
            0,
            step=2 if extra else 1,
            external=External(self.reader, self.use, sections),
            profile=profile,
        )
        packet = self.gateway.prepare(job)
        external = packet.compiled.reading.citations
        require(external[: len(issue.variant.external)] == issue.variant.external, "source_changed")

        def check(d):
            evidence = proof(issue, local, external, d)
            if extra and d.结论 != "补证":
                return any(
                    n > (len(issue.case.local) if side == "本书" else len(issue.variant.external))
                    for side, n, _ in evidence
                )
            return bool(evidence)

        decision = self._send(job, packet, issue, extra, check)
        self._originals(issue)
        return outcome(issue, decision, local, external, extra, task)

    def run(self, issue: Issue, *, supplement: Supplement | None = None) -> Outcome:
        identifier(issue.number)
        digest(issue.candidate)
        require(
            issue.mode in ("plan", "main", "book")
            and issue.context.strip()
            and issue.independent.strip()
            and issue.commission.strip(),
            "review_scope",
        )
        if all(q.source.domain is Domain.FINAL for q in issue.case.local):
            require(issue.locked, "locked_scope")
        targets = issue.editable + issue.locked
        require(targets and len(set(targets)) == len(targets), "review_targets")
        for name in targets:
            identifier(name)
        prior = self._ask(issue)
        if supplement is None:
            if prior.status == "pending":
                used = self.db.read(
                    lambda c: c.execute(
                        """SELECT 1 FROM originality_reviews
                    WHERE (book_id,issue,version,candidate)=(?,?,?,?) AND supplement=1""",
                        (self.book, issue.number, prior.version, issue.candidate),
                    ).fetchone()
                )
                require(not used, "resume_supplement")
            return prior
        check_more(issue, prior.decision, supplement)
        return self._ask(issue, supplement)
