"""G09. One anonymous question per workspace. Gather operations never issue final selections."""

from dataclasses import asdict, replace

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Action, Reader, Selection, Use, authorize
from novel.core.rights.policy import fingerprint, require
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import decision_profile
from novel.prompts import RoundKey
from novel.storage.commit import Change
from novel.workflow import graph

from .delivery import send
from .protocol import Chosen, Empty, Expand, Search, Stop
from .review import Frame, Part, Result, bounds, ranges

__all__ = ["Selector", "Result", "Part"]


class Selector:
    def __init__(self, gateway, reads, receiver, display, *, contrast=None, profile=None):
        self.gateway = gateway
        self.service = gateway.service
        self.book = self.service.book
        self.db = self.service.db
        self.reader = gateway.authority.reader
        self.reads = reads
        require(
            self.db is reads.ledger.db
            and type(self.reader) is Reader
            and self.reader.project == self.book
            and receiver.role == "L05",
            "learning_scope",
        )
        self.use = Use(self.reader.subject, self.book, "summary", Action.DISPLAY, receiver)
        self.display = display
        self.contrast = contrast
        self.profile = profile

    def _dual(self):
        return self.contrast is not None and self.contrast(self.reads.identity) is True

    def initialize(self):
        """Bind the approved anonymous request before any book-scoped capability probe."""
        self.reads.current()
        return self._start(self._dual())

    def _start(self, dual):
        pin = fingerprint(["L05", self.reads.identity, asdict(self.use), dual])
        book = self.book
        origin = Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0)
        head = Versions(book, pin, 0, 0, 0, 0, 1, 1, 1)
        root = Request(book, "L05", 1, "source", origin, {"input": pin})

        def accept(c, _):
            graph.create(c, book, "L05", pin)
            return Change(head, (RecordRef(book, "匿名问题", 1, 1),))

        receipt = self.gateway.committer.accept(root, reserved_book=book, write=accept)
        require(receipt.actual == head == self.gateway.committer.current(), "changed_question")
        return replace(root, expected=head)

    def _job(self, req, frame, select, excluded, missing, revised):
        key = RoundKey("L05", "select" if select else "gather")
        report = frame.report
        available = {}
        if not select and not report.stopped:
            if report.queries and not frame.follow:
                available["查范例"] = Search
            if report.expansions and report.pages:
                available["扩读原作"] = Expand
        tools = tuple(available)
        profile = self.profile
        if isinstance(profile, tuple):
            profile = decision_profile(tuple(p for p in profile if p.key == key), tools)
        models = (Chosen, Empty) if select else (Stop, *available.values()) if tools else Stop
        schema = ReplySchema(
            key,
            models,
            selector="结论" if select else "决定",
            route=self.gateway.route_for(key, profile),
        )
        blocks = frame.blocks(self.book, req.task_id, select, excluded, missing, revised)
        return Job(
            req,
            schema,
            blocks,
            self.use.receiver,
            "summary",
            "选例",
            0,
            0,
            step=req.task_id - 1,
            tools=tools,
            external=frame.external,
            profile=profile,
        )

    def _result(self, frame, answer, historical):
        parts = []
        for choice, windows in frame.choose(answer):
            page = frame.pages[choice.候选号]
            short = (
                frame.q.需读范围.粒度 in ("对话", "场景")
                and not page.gaps
                and len(windows) == 1
                and not choice.stop
                and windows[0].covers(page.target)
                and any(w.covers(windows[0]) for w in page.opened)
            )
            reading = None
            if short:
                grant = frame.grants[choice.候选号]
                reading = self.reader.prepare(self.use, (Selection(grant, windows[0]),))
            parts.append(
                Part(
                    page.ref,
                    windows,
                    tuple(choice.避用处),
                    choice.点读问题,
                    choice.stop,
                    choice.停读理由,
                    reading,
                )
            )
        require(
            (historical or frame.report == self.reads.current()) and frame.dual == self._dual(),
            "selection_changed",
        )
        for n, page in frame.pages.items():
            require(
                self.display(self.reads.identity, page.ref) == frame.grants[n], "display_changed"
            )
        if frame.external:
            self.reader.authority.require_active(tuple(frame.grants.values()))
            now = self.reader.now()
            for item in frame.external.selections:
                authorize(item.grant, self.use, item.bounds, now)
        return Result(self.reads.identity, tuple(parts), answer.取舍理由, tuple(answer.缺口))

    def run(self, *, revisit=None):
        dual = self._dual()
        root = self._start(dual)
        reads = self.reads
        reads.find()
        history = reads.history()
        report = history[0]
        excluded = []
        missing = revised = ""
        task = 2
        index = 0
        follow = None
        while True:
            historical = index + 1 < len(history)
            frame = Frame(reads, report, self.reader, self.use, self.display, dual)
            frame.follow = follow
            req = replace(root, task_id=task, request_id=f"gather_{task}")
            job = self._job(req, frame, False, excluded, missing, revised)
            answer = send(self.gateway, job, frame, historical=historical)
            if isinstance(answer, Stop):
                require(
                    (historical and revisit) or (not historical and report == reads.current()),
                    "selection_changed",
                )
                req = replace(root, task_id=task + 1, request_id=f"select_{task + 1}")
                job = self._job(req, frame, True, excluded, missing, revised)
                value = send(self.gateway, job, frame, historical=historical)
                result = self._result(frame, value, historical)
                requested = (
                    revisit(
                        result,
                        report,
                        not follow and not report.stopped and report.expansions > 0,
                        historical,
                    )
                    if revisit
                    else None
                )
                if not requested:
                    require(not historical, "selection_changed")
                    return result
                ref, windows = requested
                require(
                    not follow
                    and ref in {part.ref for part in result.parts}
                    and report.expansions
                    and not report.stopped,
                    "unapproved_refill",
                )
                missing = f"汇合请核候选号{ref.number}缺段{[bounds(w) for w in windows]}，只准扩读这些段或结束。"
                task += 2
                follow = requested
                continue
            if isinstance(answer, Search):
                revised = answer.新问法
                excluded = answer.排除项
                missing = "改问后重核"
                if not historical:
                    reads.find(answer.新问法, tuple(frame.pages[n].ref for n in excluded))
            else:
                missing = answer.所缺
                if not historical:
                    reads.expand(frame.pages[answer.候选号].ref, ranges(answer.范围), missing)
            index += 1
            follow = None
            after = history[index] if historical else reads.current()
            require(
                (after.queries, after.expansions)
                == (
                    report.queries - int(isinstance(answer, Search)),
                    report.expansions - int(isinstance(answer, Expand)),
                ),
                "changed_read_budget",
            )
            report = after
            task += 1
