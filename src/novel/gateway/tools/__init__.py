"""T06. Issue a bounded decision child, then let its original parent collect evidence."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import Domain, MaterialError, RecordRef
from novel.core.material.model import digest
from novel.core.rights import Window
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import sources
from novel.workflow import graph
from novel.workflow.lease import Lease

from .ledger import Turn, budget, stop
from .protocol import (
    READ,
    Finding,
    Inquiry,
    Passage,
    Proceed,
    Question,
    Read,
    Return,
    decision_profile,
    require,
)

__all__ = ["Broker", "Inquiry", "InquiryResult", "Passage", "Finding", "Turn", "budget"]


def parent_request(q, pins):
    return replace(
        q.request,
        task_id=q.request.parent,
        parent=None,
        payload={"child": q.request.fingerprint, "context": q.context(pins)},
    )


def _read(c, reader, q, row, cache):
    item = Question.model_validate_json(row["question"])
    i, start, end = q.bounds(item)
    require(row["bounds"] == canonical([i, start, end]), "range_changed")
    passage = q.materials[i]
    source = passage.focus.source
    if source not in cache:
        cache[source] = sources.load(c, reader, source, branch=q.request.branch)
    version = cache[source]
    version.verify(passage.focus)
    bounds = passage.limit
    require(end <= len(version.paragraphs), "outside_source")
    lines = [p for p in version.paragraphs[start - 1 : end] if p.end > p.start]
    if not lines:
        return None
    first, last = lines[0], lines[-1]
    left = bounds.start if first.number == bounds.first else 0
    right = bounds.end if last.number == bounds.last else last.end - last.start
    return version.excerpt(first.number, left, last.number, right)


def _coverage(citation):
    if citation is None:
        return None
    metadata = asdict(citation)
    del metadata["quote"]
    return canonical(metadata)


def _fully_read(materials, findings):
    """Each authorized window needs a verified continuous quote of the same edition."""
    remaining = set(materials)
    for finding in findings:
        cite = finding.citation
        if finding.status != "ok" or cite is None:
            return False
        first, last = cite.spans[0], cite.spans[-1]
        read = Window(first.paragraph, first.start, last.paragraph, last.end)
        remaining = {
            p
            for p in remaining
            if p.focus.source != cite.source
            or p.focus.original_sha256 != cite.original_sha256
            or p.focus.text_sha256 != cite.text_sha256
            or not read.covers(p.limit)
        }
    return not remaining


@dataclass(frozen=True, slots=True)
class InquiryResult:
    action: str
    lease: Lease | None
    findings: tuple[Finding, ...] = ()


class Broker:
    def __init__(self, service, reader, access):
        self.service = service
        self.reader = reader
        self.access = access
        self.commit = Committer(service.db, service.runtime)

    def _pins(self, q):
        pins = []
        for p in q.materials:
            source = p.focus.source
            source.check_scope(self.service.book, branch=q.request.branch)
            if q.host == "I03":
                require(source.domain is Domain.COMMISSION, "commission_only")
            require(
                source.domain is Domain.FINAL
                or (
                    source.domain is Domain.COMMISSION
                    and source.revision == q.request.expected.commission
                ),
                "source_scope",
            )
            try:
                pin = self.access(q, p)
                digest(pin)
            except Exception:
                raise PermissionError("read_permission") from None
            pins.append(pin)
        return tuple(pins)

    def confirm(self, q, pins):
        if self._pins(q) != pins:
            raise PermissionError("permission_changed")

    def _guard(self, lease, q, pins):
        live = self.service.guard(lease, parent_request(q, pins))

        def guard(c):
            self.confirm(q, pins)
            return live(c)

        return guard

    def open(self, q: Inquiry, lease, *, final=False) -> Turn | None:
        """Suspend an executing parent. A child may ask only for implemented actions."""
        req = q.request
        key = RoundKey("B03", q.host)
        spec = load_registry().rounds.get(key)
        require(
            spec is not None
            and q.receiver.role == "B03"
            and spec.route.provider == q.receiver.provider
            and req.book_id == self.service.book
            and req.parent
            and q.goal.slot == "任务"
            and type(q.materials) is tuple
            and type(q.allowed) is tuple,
            "wrong_host",
        )
        if READ not in spec.actions or READ not in q.allowed or not q.materials:
            return None
        pins = self._pins(q)
        context = q.context(pins)
        book = req.book_id
        db = self.service.db

        def state(c):
            row = graph.current(c, book, req.parent)
            require(
                row["run_id"] == req.run_id and row["snapshot_id"] == req.expected.snapshot_id,
                "wrong_parent",
            )
            for p in q.materials:
                source = p.focus.source
                if source.domain is Domain.FINAL:
                    require(
                        c.execute(
                            """SELECT 1 FROM chapters WHERE book_id=? AND local_id=? AND revision=?
                            AND chapter_no<=?""",
                            (book, source.local_id, source.revision, req.expected.last_chapter),
                        ).fetchone(),
                        "unlocked_source",
                    )
            return budget(c, book, req.parent, READ)[1]

        db.read(state)

        def attach(c, current):
            left = state(c)
            if not left and not final:
                stop(c, req, "tool_limit")
                return Change(current, (RecordRef(book, "额度用尽", req.parent, 1),))
            require(
                not c.execute(
                    """SELECT 1 FROM tool_rounds r JOIN tool_evidence e USING(book_id,task_id)
                WHERE r.book_id=? AND r.parent=? AND e.status='pending'""",
                    (book, req.parent),
                ).fetchone(),
                "resolve_pending",
            )
            graph.add(
                c,
                book,
                req.run_id,
                (
                    graph.Task(
                        req.task_id, "check", current.snapshot_id, context, "B03", parent=req.parent
                    ),
                ),
            )
            return Change(
                current,
                (RecordRef(book, "取证项", req.task_id, 0 if final else left),),
                successors=(req.task_id,),
            )

        if lease is None:
            saved = self.commit.lookup("tool_open", parent_request(q, pins))
            require(saved and saved.successors == (req.task_id,), "wrong_turn")
        else:
            saved = self.commit.apply(
                "tool_open",
                parent_request(q, pins),
                guard=self._guard(lease, q, pins),
                write=attach,
            )
        if not saved.successors:
            return None
        # The receipt freezes the original tool set in both directions.
        final = saved.outputs[0].revision == 0
        history, prior = self._history(q, context, int(saved.receipt_id))
        self.confirm(q, pins)
        blocks = [q.goal]
        for n, p in enumerate(q.materials, 1):
            label = f"M{n} 第{p.anchor}段，偏移范围 {p.limit.first - p.anchor} 至 {p.limit.last - p.anchor}"
            blocks.extend(
                (
                    Block("可见依据", label, RecordRef(book, "可读范围", req.task_id, n)),
                    Block("可见依据", p.focus.quote, p.focus),
                )
            )
        blocks.extend(Block("可见依据", item.quote, item) for item in prior)
        summary = {
            "既有回执": history,
            "剩余轮数": 0 if final else saved.outputs[0].revision,
            "本轮最多题数": 0 if final else 3,
        }
        blocks.append(
            Block("回执和余额", canonical(summary), RecordRef(book, "取证余额", req.task_id, 1))
        )
        schema = ReplySchema(key, (Proceed, Return) if final else (Proceed, Return, Read))
        job = Job(
            req,
            schema,
            tuple(blocks),
            q.receiver,
            q.purpose,
            q.viewpoint,
            q.cutoff,
            q.moment,
            tools=() if final else (READ,),
        )
        return Turn(job, q, pins, self)

    def _history(self, q, context, before):
        # U05 receipt order, not task numbering or wall time, fixes the original prompt.
        def collect(c):
            rows = c.execute(
                """SELECT e.* FROM tool_evidence e
                JOIN tool_rounds r USING(book_id,task_id)
                JOIN receipts s USING(book_id,task_id)
                WHERE e.book_id=? AND r.context_hash=? AND s.operation='dispatch'
                  AND s.receipt_id<? AND e.reuse_task IS NULL
                ORDER BY s.receipt_id,e.position""",
                (q.request.book_id, context, before),
            )
            history, quotes, cache = [], [], {}
            for row in rows:
                status = row["status"]
                require(status != "pending", "resolve_pending")
                history.append([json.loads(row["question"]), status, row["gap"]])
                if status == "ok":
                    citation = _read(c, self.reader, q, row, cache)
                    require(citation and _coverage(citation) == row["coverage"], "stale_citation")
                    quotes.append(citation)
            return history, quotes

        return self.service.db.read(collect)

    def _submitted(self, q, pins):
        saved = self.commit.lookup("tool_open", parent_request(q, pins))
        require(saved and saved.successors == (q.request.task_id,), "wrong_turn")
        return int(saved.receipt_id)

    def _decision(self, c, q, pins, action):
        r = q.request
        stamp = c.execute(
            "SELECT * FROM tool_rounds WHERE book_id=? AND task_id=?", (r.book_id, r.task_id)
        ).fetchone()
        require(
            stamp
            and stamp["parent"] == r.parent
            and stamp["context_hash"] == q.context(pins)
            and stamp["action"] == action
            and graph.current(c, r.book_id, r.task_id)["state"] == "done",
            "unconfirmed_decision",
        )

    def inquire(
        self, q: Inquiry, lease, gateway, claim, *, profile=None, final=False
    ) -> InquiryResult:
        """Run or recover one B03, returning the new parent owner, never the old lease."""
        from novel.gateway.dispatch.structured import submit

        req = q.request
        require(
            gateway.service is self.service
            and q.host in ("I03", "I04")
            and q.purpose == "summary"
            and q.materials
            and READ in q.allowed,
            "wrong_inquiry",
        )

        def decision(c):
            row = c.execute(
                """SELECT action FROM tool_rounds WHERE book_id=? AND task_id=?""",
                (req.book_id, req.task_id),
            ).fetchone()
            if row:
                self._decision(c, q, pins, row[0])
                return row[0]

        pins = self._pins(q)
        ticket = self.commit.lookup("tool_open", parent_request(q, pins))
        if ticket and not ticket.successors:
            return InquiryResult("额度不足", None)
        action = self.service.db.read(decision) if ticket else None
        if not action:
            owner = None if ticket else lease
            turn = self.open(q, owner, final=True) if final else self.open(q, owner)
            if turn is None:
                return InquiryResult("额度不足", None)
            job = replace(turn.job, profile=decision_profile(profile, turn.job.tools))
            expected = gateway.prepare(job).frozen.fingerprint
            self.confirm(q, pins)
            submit(gateway, job, claim, expected=expected, check=turn.check, write=turn.write)
            action = self.service.db.read(decision)
        if action == "退回":
            return InquiryResult(action, None)
        require(action in ("继续", READ), "missing_decision")
        self.confirm(q, pins)
        owner = claim(req.parent)
        if action == "继续":
            return InquiryResult(action, owner)
        findings = self.resolve(q, owner)
        if any(
            f.status in ("unavailable", "timeout") or (q.hard and f.status == "empty")
            for f in findings
        ):
            owner = None
        return InquiryResult(action, owner, findings)

    def gather(self, q: Inquiry, gateway, claim, *, profile=None):
        """Only a confirmed proceed releases the original parent and its reread citations."""
        base = q.request
        keys = (base.request_id, base.request_id + "_2", base.request_id + "_3")

        def resume(c):
            return c.execute(
                """SELECT r.request_id,s.task_id FROM receipts r LEFT JOIN successors s
                USING(book_id,receipt_id) WHERE r.book_id=? AND r.operation='tool_open'
                AND r.request_id IN (?,?,?) ORDER BY r.receipt_id DESC LIMIT 1""",
                (base.book_id, *keys),
            ).fetchone()

        previous = self.service.db.read(resume)
        if previous:
            require(previous["task_id"] is not None, "read_blocked")
            position = keys.index(previous["request_id"])
            task = previous["task_id"]
            owner = None
        else:
            position = 0
            task = base.task_id
            owner = claim(base.parent)
        fully_read = False
        for index in range(position, len(keys)):
            current = replace(q, request=replace(base, task_id=task, request_id=keys[index]))
            final = (
                fully_read
                or index == 2
                or (
                    index > 0
                    and not self.service.db.read(
                        lambda c: budget(c, base.book_id, base.parent, READ)[1]
                    )
                )
            )
            result = self.inquire(current, owner, gateway, claim, profile=profile, final=final)
            require(result.lease is not None, "read_blocked")
            owner = result.lease
            if result.action == "继续":
                pins = self._pins(current)
                before = self._submitted(current, pins)
                _, quotes = self._history(current, current.context(pins), before)
                self.confirm(current, pins)
                return owner, tuple(quotes)
            # Archived decision tapes retain their original second-turn tool schema.
            fully_read = not archived() and _fully_read(current.materials, result.findings)
            task = self.service.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (base.book_id,)
                ).fetchone()[0]
            )
        raise ValueError("read_blocked")

    def resolve(self, q: Inquiry, lease) -> tuple[Finding, ...]:
        """Run approved reads under the reclaimed parent, outside the book write lock."""
        req = q.request
        pins = self._pins(q)
        self._submitted(q, pins)
        guard = self._guard(lease, q, pins)

        def collect(c):
            require(guard(c), "lost_parent")
            self._decision(c, q, pins, READ)
            rows = c.execute(
                "SELECT * FROM tool_evidence WHERE book_id=? AND task_id=? ORDER BY position",
                (req.book_id, req.task_id),
            ).fetchall()
            require(rows, "no_read")
            results = []
            cache = {}
            for row in rows:
                status = row["status"]
                citation = None
                if status in ("pending", "ok"):
                    try:
                        citation = _read(c, self.reader, q, row, cache)
                        status = "ok" if citation else "empty"
                    except TimeoutError:
                        status = "timeout"
                    except (OSError, MaterialError):
                        status = "unavailable"
                if row["status"] == "ok":
                    require(row["coverage"] == _coverage(citation), "stale_citation")
                gap = {
                    "empty": "范围无原句",
                    "timeout": "读取超时",
                    "unavailable": "原件不可核",
                }.get(status)
                results.append(
                    Finding(row["position"], status, citation, gap, row["reuse_task"] is not None)
                )
            return tuple(results)

        findings = self.service.db.read(collect)

        def save(c, current):
            for f in findings:
                c.execute(
                    """UPDATE tool_evidence SET status=?,coverage=?,gap=?
                    WHERE book_id=? AND task_id=? AND position=? AND status='pending'""",
                    (f.status, _coverage(f.citation), f.gap, req.book_id, req.task_id, f.ordinal),
                )
            if any(
                f.status in ("timeout", "unavailable") or q.hard and f.status == "empty"
                for f in findings
            ):
                stop(c, req, "missing_evidence")
            return Change(current, (RecordRef(req.book_id, "取证回执", req.task_id, 1),))

        self.commit.apply("tool_read", parent_request(q, pins), guard=guard, write=save)
        self.confirm(q, pins)
        return findings

    def formal(self, q, lease, job, slot):
        """Always rebuild the host job, never append a tool exchange to model history."""
        r = job.request
        require(
            r.book_id == q.request.book_id
            and r.task_id == q.request.parent
            and r.expected == q.request.expected
            and r.run_id == q.request.run_id
            and r.branch == q.request.branch
            and job.schema.key.card == q.host.split(".")[0]
            and job.receiver == replace(q.receiver, role=job.schema.key.card)
            and job.purpose == q.purpose
            and (job.cutoff, job.moment, job.viewpoint) == (q.cutoff, q.moment, q.viewpoint)
            and all(b.slot not in ("操作", "回执和余额") for b in job.blocks),
            "wrong_consumer",
        )
        pins = self._pins(q)
        before = self._submitted(q, pins)
        guard = self._guard(lease, q, pins)

        def verify(c):
            require(guard(c), "lost_parent")
            self._decision(c, q, pins, "继续")

        self.service.db.read(verify)
        _, quotes = self._history(q, q.context(pins), before)
        self.confirm(q, pins)
        extra = tuple(Block(slot, item.quote, item) for item in quotes)
        return replace(job, blocks=job.blocks + extra, tools=())
