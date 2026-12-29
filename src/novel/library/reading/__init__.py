"""G10. Approval belongs to L05. Coverage only comes from a successful L06 batch."""

from dataclasses import asdict, dataclass, field, replace

from novel.core.material import RecordRef, Request
from novel.core.rights import Action, Grant, Reader, Selection, Use, Window
from novel.core.rights import Reading as Original
from novel.core.rights.policy import fingerprint, positive, require
from novel.gateway.dispatch import Job, journal
from novel.gateway.schema import ReplySchema
from novel.library.prefix import Comparison, compare
from novel.library.read.windows import normalize
from novel.library.selection import Part
from novel.library.selection.delivery import events, send
from novel.library.selection.review import bounds, ranges
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget, CompileError, External
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from .pages import Source, following, opened, page, sections
from .protocol import Batch, Check, Merge, proofs

__all__ = ["Reading", "Outcome", "events"]


@dataclass(frozen=True, slots=True)
class Outcome:
    part: Part
    status: str
    covered: tuple[Window, ...]
    reading: Original | None = field(repr=False)
    comparison: Comparison | None = field(default=None, repr=False)

    @property
    def complete(self):
        return self.status == "可用" and self.covered == self.part.windows


def _resume(position):
    return f"{position[0]}:{position[1]}" if position else "结束"


def _outgrown(service, task):
    """Only a confirmed truncated call warrants a smaller replacement task."""
    call = service.latest(task)
    if not call or call.state != "fragment":
        return False
    saved = journal.load(service.db, call)
    require(saved and saved.status == "truncated" and saved.key.card == "L06", "unresolved_reading")

    def close(c):
        row = graph.current(c, service.book, task)
        if row["state"] != "done":
            graph.skip(c, service.book, task, "limit")
        else:
            require(row["outcome"] == "limit", "wrong_fragment")

    service.db.write(close)
    return True


class Reading:
    def __init__(
        self, gateway, selector, receiver, display, *, budget=None, net=64000, profile=None
    ):
        positive(net)
        require(gateway.service.db is selector.db and receiver.role == "L06", "reading_scope")
        self.gateway = gateway
        self.selector = selector
        self.use = Use(selector.reader.subject, selector.book, "summary", Action.DISPLAY, receiver)
        self.reader = gateway.authority.reader
        require(
            type(self.reader) is Reader and self.reader.project == selector.book, "reading_scope"
        )
        self.display = display
        self.net = net
        self.budget = budget or Budget()
        self.profile = profile

    def protocol(self, mode, model):
        key = RoundKey("L06", mode)
        profile = self.profile
        if isinstance(profile, tuple):
            matched = [p for p in profile if p.key == key]
            require(len(matched) == 1, "reading_profile")
            profile = matched[0]
        route = self.gateway.route_for(key, profile)
        return ReplySchema(key, model, route=route), profile

    def _source(self, part, report, historical):
        entry = next(p for p in report.pages if p.ref == part.ref)
        reads = self.selector.reads
        grant = self.display(reads.identity, part.ref)
        require(type(grant) is Grant and grant.catalog == part.ref.version, "reading_permission")
        prior = entry.reading.selections[0].grant
        allowed = tuple(
            s.selection.bounds for s in reads.permit.sources if s.selection.grant == prior
        )
        edition = reads.resolve(reads.identity, part.ref.version, prior.fingerprint)
        require(edition.catalog.fingerprint == part.ref.version, "reading_edition")
        comparison = None
        if part.stop:
            comparison = compare(
                self, part.ref, part.windows, part.stop, edition.catalog, grant, historical
            )
        original = self.reader.prepare(self.use, tuple(Selection(grant, w) for w in part.windows))
        return Source(part, edition.catalog, allowed, grant, original, entry.gaps), comparison

    def run(self, *, focus=None):
        results = []

        def revisit(selected, report, allow, historical):
            results.clear()
            for part in selected.parts:
                if not part.long:
                    results.append(Outcome(part, "可用", part.windows, part.reading))
                    continue
                src, comparison = self._source(part, report, historical)
                flow = _Read(self, src, focus, historical)
                outcome, extra = flow.read()
                current = self.display(selected.identity, part.ref)
                require(current == src.grant, "reading_permission")
                if allow and extra:
                    return part.ref, extra
                if part.stop and not comparison and outcome.status == "可用":
                    outcome = replace(outcome, status="局部")
                results.append(replace(outcome, comparison=comparison))
            if not historical:
                require(self.selector.reads.current() == report, "selection_changed")
            return None

        self.selector.run(revisit=revisit)
        for result in results:
            original = result.reading
            if original:
                reader = self.reader if result.part.long else self.selector.reader
                reader.recheck(original, original.fingerprint, original.use)
        return tuple(results)


MERGE_NOTE = "标记实际未读项。处理只填可用、局部、撤例、补读。有未读处不得填可用。仅补读时列目录内新增补读范围，其余交空列表。非可用须写遗漏影响。"


class _Read:
    def __init__(self, owner, source, focus, historical):
        self.owner = owner
        self.source = source
        self.focus = focus
        self.historical = historical
        self.gateway = owner.gateway
        self.selector = owner.selector
        self.head = self.gateway.committer.current()
        self.ref = source.part.ref
        self.group_limited = False
        self.config = {
            mode: owner.protocol(mode, model)
            for mode, model in (("batch", Batch), ("merge", Merge))
        }

    def _count(self, text):
        cb = self.owner.budget.counter
        size = cb(self.config["batch"][0].route, text) if cb else len(text.encode())
        positive(size)
        return size

    def _request(self, mode, check, rows):
        schema, profile = self.config[mode]
        source = self.source
        book = self.selector.book
        question = self.selector.reads.question.model_dump(exclude={"决定"})
        intro = (
            ("分批" if mode == "batch" else "汇合")
            + f"。候选号{self.ref.number}。段号从1起，码点从0起含起不含止。"
            + canonical(question)
        )
        if not self.focus and source.part.question:
            intro += "本次点读问题为" + source.part.question
        rows = (("问题", intro), *rows)
        ident = fingerprint(
            [
                mode,
                asdict(self.ref),
                rows,
                self.focus,
                [bounds(w) for w in check.opened],
                asdict(self.owner.use),
                source.grant.fingerprint,
            ]
        )
        task = (1 << 60) + int(ident[:15], 16)
        req = Request(book, "L05", task, "page_" + ident, self.head, {"reading": ident})
        blocks = tuple(
            Block(name, text, RecordRef(book, "连读", task, i), "anonymous")
            for i, (name, text) in enumerate(rows, 1)
        )
        external = External(
            self.owner.reader,
            self.owner.use,
            tuple(Selection(source.grant, w) for w in check.opened),
        )
        job = Job(
            req,
            schema,
            blocks,
            self.owner.use.receiver,
            "summary",
            "原作连读",
            0,
            0,
            chapter=self.ref.number,
            scene=int(ident[:12], 16) + 1,
            focus=self.focus,
            external=external,
            budget=self.owner.budget,
            profile=profile,
            optional=True,
        )
        require(
            self.owner.display(self.ref.request, self.ref) == source.grant, "reading_permission"
        )
        packet = self.gateway.prepare(job)
        if _outgrown(self.gateway.service, task):
            raise CompileError("split_required")
        return send(self.gateway, job, check, historical=self.historical, packet=packet)

    def _batches(self):
        previous = ()
        prior = ()
        batches = []
        source = self.source
        for window, text, later in sections(source):
            cursor = (window.first, window.start)
            seam = None
            while cursor:
                limit = self.owner.net
                while True:
                    body = page(text, cursor, limit, self._count)
                    after = following(text, body)
                    resume = _resume(after or later)
                    sent = (seam, body) if seam else (body,)
                    check = Check(source, sent, prior=prior, next_at=resume)
                    rows = (
                        (
                            "已读范围",
                            canonical(
                                dict(
                                    此前=[bounds(w) for w in prior],
                                    接缝=bounds(seam) if seam else None,
                                    本批责任=bounds(body),
                                    卷章=(
                                        source.catalog.lines[body.first - 1].volume,
                                        source.catalog.lines[body.first - 1].chapter,
                                    ),
                                    核定接续位置=resume,
                                    目录缺口=source.gaps,
                                )
                            ),
                        ),
                        (
                            "未解处",
                            "前批未决"
                            + canonical(previous)
                            + "。本批责任须完整，接缝可供回读。改释时复查段填此前的依据段号，其余留空。",
                        ),
                    )
                    try:
                        answer = self._request("batch", check, rows)
                        break
                    except CompileError as err:
                        if str(err) != "split_required" or limit <= 1:
                            raise
                        limit //= 2
                batches.append((body, answer))
                previous = answer.未解或跳过处
                prior = normalize(
                    source.catalog, source.part.windows, prior + ranges(answer.已读范围)
                )
                seam = opened(text, body)
                cursor = after
        return prior, batches

    def _disputed(self, batches, windows):
        numbers = set()
        for _, batch in batches:
            for claim in batch.仍可成立的解释:
                if claim.复查段:
                    numbers.update(claim.复查段)
                    numbers.update(p.段号 for p in claim.依据)
        return [
            Window(
                n,
                w.start if w.first == n else 0,
                n,
                w.end if n == w.last else self.source.catalog.lines[n - 1].length,
            )
            for w in windows
            for n in sorted(numbers)
            if w.first <= n <= w.last
        ]

    def _merge(self, batches, windows, *, group=False, earlier=()):
        notes = []
        required = self._disputed(batches, windows)
        missing = []
        for _, batch in batches:
            missing.extend(batch.未解或跳过处)
            for claim in batch.仍可成立的解释:
                if not earlier or claim.复查段:
                    notes.append(
                        (claim.判断, [bounds(p.window()) for p in claim.依据], claim.复查段)
                    )
        check = Check(self.source, windows, required=required)
        rows = (
            ("目录", canonical(dict(本轮复开=[bounds(w) for w in windows], 缺口=self.source.gaps))),
            ("已读范围", canonical([bounds(w) for w, _ in batches])),
            ("前后依据", canonical(dict(初读=notes, 分卷汇总=earlier))),
            (
                "未解处",
                ("分组核对。" if group else "最终核对。") + MERGE_NOTE + canonical(missing),
            ),
        )
        return self._request("merge", check, rows)

    def _combine(self, batches):
        try:
            return self._merge(batches, self.source.part.windows)
        except CompileError as err:
            if str(err) != "split_required":
                raise
        groups = []
        for body, batch in batches:
            volume = self.source.catalog.lines[body.first - 1].volume
            if not groups or groups[-1][0] != volume:
                groups.append((volume, []))
            groups[-1][1].append((body, batch))
        summaries = []
        reopen = self._disputed(batches, self.source.part.windows)
        for _, group in groups:
            halted = self._groups(group, summaries, reopen)
            if halted:
                return halted
        windows = normalize(self.source.catalog, self.source.part.windows, tuple(reopen))
        final = self._merge(batches, windows, earlier=summaries)
        self.group_limited = any(s[0] == "局部" for s in summaries)
        return final

    def _groups(self, group, summaries, reopen):
        windows = normalize(
            self.source.catalog, self.source.part.windows, tuple(w for w, _ in group)
        )
        try:
            answer = self._merge(group, windows, group=True)
        except CompileError as err:
            if str(err) != "split_required" or len(group) < 2:
                raise
            mid = len(group) // 2
            return self._groups(group[:mid], summaries, reopen) or self._groups(
                group[mid:], summaries, reopen
            )
        if answer.处理 in ("补读", "撤例"):
            return answer
        refs = [p.window() for p in proofs(answer)]
        summaries.append((answer.处理, answer.遗漏影响, [bounds(w) for w in refs]))
        reopen.extend(refs)

    def read(self):
        covered, batches = self._batches()
        answer = self._combine(batches)
        status = answer.处理
        extra = ()
        part = self.source.part
        if status == "补读":
            extra = normalize(self.source.catalog, self.source.allowed, ranges(answer.补读范围))
            status = "撤例"
        if status == "可用" and (
            covered != part.windows or len(covered) > 1 or self.source.gaps or self.group_limited
        ):
            status = "局部"
        result = self.source.original if status == "可用" else None
        if status == "局部":
            result = self.owner.reader.prepare(
                self.owner.use,
                tuple(Selection(self.source.grant, w) for w in ranges(answer.重读范围)),
            )
        return Outcome(part, status, covered, result), extra
