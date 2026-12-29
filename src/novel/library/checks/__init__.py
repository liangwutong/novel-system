"""Compare authorized receipt sources and indexed neighbours before a plan, lock or delivery."""

from dataclasses import asdict, replace
from itertools import chain

from novel.core.rights import Action, RightsError, Selection, Use, Window
from novel.core.rights.policy import fingerprint, require
from novel.gateway.budget import BudgetError
from novel.library import alignment
from novel.library.alignment import Gap
from novel.library.fingerprint import Hit, compare
from novel.library.review import Issue
from novel.library.review.protocol import bounds
from novel.storage.commit import Conflict
from novel.workflow.graph import GraphError
from novel.workflow.lease import Lost

from .model import Checked, Request, Result, Source
from .revocation import Withdrawal, revoke

__all__ = ["Checked", "Checks", "Request", "Result", "Source", "Withdrawal", "revoke"]


def _identity(key, sources, background):
    return fingerprint([key, [s.key() for s in sources], background])


def _full(doc):
    rows = [p for p in doc.paragraphs if p.end > p.start]
    require(rows, "empty_material")
    return Window(rows[0].number, 0, rows[-1].number, rows[-1].end - rows[-1].start)


def _use(source):
    g = source.selection.grant
    return Use(g.subject, g.project, g.purpose, Action.COMPARE)


def _proof(library, use, selection):
    g = selection.grant
    proof = library.resolve(g.catalog, g.name, g.revision, use, selection.bounds)
    require(proof.selection == selection, "changed_permit")
    return proof.edition


def _mandatory(req, sources):
    # A historical display or unknown send tells us where to look, not who may read now.
    for r in req.receipts:
        require(r.use.project == req.local.text.source.owner_id, "receipt_scope")
        for selection, cite in zip(r.selections, r.citations, strict=True):
            ref = selection.grant.catalog
            target = next(
                (
                    s
                    for s in sources
                    if s.ref.version == ref and s.selection.bounds.covers(selection.bounds)
                ),
                None,
            )
            if not target:
                yield Gap("external", "missing_receipt", version=ref)
                continue
            if any(cite in r.citations for r in target.readings):
                continue  # The scan already rechecks this exact original.
            cut = Selection(target.selection.grant, selection.bounds)
            yield target, cut, cite


def _inside(outer, inner):
    spans = {(q.source, p.paragraph): (p.start, p.end) for q in outer for p in q.spans}
    return all(
        (q.source, p.paragraph) in spans
        and spans[q.source, p.paragraph][0] <= p.start
        and p.end <= spans[q.source, p.paragraph][1]
        for q in inner
        for p in q.spans
    )


def _cases(report):
    # If an action already includes the two wording ranges, review them together.
    # Keep separate editions, non-contained snippets, disclosure and each side of a seam.
    cases = tuple(
        dict.fromkeys(
            chain(report.cases, (leg for seam in report.seams for leg in (seam.first, seam.second)))
        )
    )
    words = ("wording", "name", "dialogue")
    targets = [replace(c, variants=(v,)) for c in cases if c.kind not in words for v in c.variants]
    result = []
    for c in cases:
        if c.kind not in words:
            continue
        remaining = []
        for v in c.variants:
            for i, event in enumerate(targets):
                if (
                    event.group == c.group
                    and _inside(event.local, c.local)
                    and any(
                        w.ref == v.ref and _inside(w.external, v.external) for w in event.variants
                    )
                ):
                    if c.kind not in event.kind.split("+"):
                        targets[i] = replace(event, kind=event.kind + "+" + c.kind)
                    break
            else:
                remaining.append(v)
        if remaining:
            result.append(replace(c, variants=tuple(remaining)))
    grouped = {}
    for c in targets + result:
        grouped.setdefault((c.kind, c.group, c.local), []).extend(c.variants)
    return tuple(alignment.Case(*key, tuple(values)) for key, values in grouped.items())


def _issue(req, case, v, n):
    number = fingerprint([req.mode, req.scope, case.group, case.kind, n])
    return Issue(
        number,
        req.candidate,
        case,
        v,
        req.context,
        req.independent,
        req.commission,
        req.editable,
        req.locked,
        req.mode,
    )


class Checks:
    def __init__(self, library, index, *, review=None):
        self.library = library
        self.index = index
        self.review = review
        # A one-request recovery window. No cached text, vectors or permissions.
        self._key = None
        self._background = None
        self._completed = {}

    def _resolve(self, req, s):
        use = _use(s)
        require(
            use.project == req.local.text.source.owner_id
            and s.ref.encoder == self.index.encoder.version
            and s.ref.lexicon == self.index.lexicon.version
            and s.ref.mode == "compare",
            "check_scope",
        )
        edition = _proof(self.library, use, s.selection)
        require(
            edition == s.prepared.edition
            and s.ref.version == s.prepared.version
            and s.ref.stamp == s.selection.grant.fingerprint
            and s.ref.bounds.covers(s.selection.bounds),
            "changed_edition",
        )
        return use

    def _scan(self, req, s, request_key):
        use = self._resolve(req, s)
        for r in s.readings:
            require(
                all(
                    sel.grant == s.selection.grant and s.selection.bounds.covers(sel.bounds)
                    for sel in r.selections
                ),
                "outside_selection",
            )
            self.library.recheck(r, r.fingerprint, use)
        key = (request_key, s.key())
        if key in self._completed:
            checked, positions = self._completed[key]
            hits = []
            for kind, size, locations, w in positions:
                local = tuple(
                    (req.previous if previous else req.local).cite(spans)
                    for previous, spans in locations
                )
                reading = self.library.prepare(use, (Selection(s.selection.grant, w),))
                hits.append(Hit(kind, size, local, reading))
            return checked, hits
        anchors = set()
        known = {step.evidence for step in s.steps}
        for channel in (self.index.keyword, self.index.semantic):
            for match in channel(use, s.selection, s.ref, req.query, kind="event"):
                require(match.citation in known, "event_window_missing")
                anchors.add(match.number)
        hits = compare(
            req.local,
            s.prepared,
            self.library,
            use,
            s.selection,
            previous=req.previous,
            names=req.names,
            common=req.common,
        )
        checked = Checked(
            s.ref.version,
            s.prepared.edition.batch,
            s.ref.stamp,
            s.ref.build,
            _full(req.local),
            s.selection.bounds,
            _full(req.previous) if req.previous else None,
            tuple(sorted(anchors)),
            tuple(r.fingerprint for r in s.readings),
        )
        positions = tuple(
            (
                h.kind,
                h.size,
                tuple((q.source != req.local.text.source, q.spans) for q in h.local),
                h.reading.selections[0].bounds,
            )
            for h in hits
        )
        self._completed[key] = (checked, positions)
        return checked, hits

    def _review(self, req, cases, supplemental):
        pending = []
        outcomes = []
        permits = []
        counters = {}
        for case in cases:
            for v in case.variants:
                key = (case.group, case.kind, v.ref.version)
                counters[key] = counters.get(key, 0) + 1
                issue = _issue(req, case, v, counters[key])
                if self.review is None:
                    pending.append(issue.number)
                    continue
                extra = supplemental.get((issue.number, v.ref.version))
                windows = tuple(map(bounds, v.external)) + (extra.external if extra else ())
                try:
                    worker = self.review(issue, windows)
                    answer = worker.run(issue, supplement=extra)
                except (
                    RightsError,
                    PermissionError,
                    TimeoutError,
                    ConnectionError,
                    Lost,
                    GraphError,
                    Conflict,
                    BudgetError,
                ):
                    pending.append(issue.number)
                    continue
                if answer.status in ("pending", "blocked"):
                    pending.append(issue.number)
                outcomes.append(answer)
                permits.extend((worker.use, Selection(worker.grant, w)) for w in windows)
        return tuple(outcomes), tuple(pending), tuple(permits)

    def check(
        self, request: Request, sources: tuple[Source, ...], *, background, supplemental=None
    ) -> Result:
        key = request.key()
        self._background = background_key = fingerprint(asdict(background))
        if key != self._key:
            self._completed.clear()
            self._key = key
        checked = []
        selected = []
        wording = []
        gaps = list(request.gaps)
        if not request.steps:
            gaps.append(Gap("local", "missing_events"))
        for entry in _mandatory(request, sources):
            if isinstance(entry, Gap):
                gaps.append(entry)
                continue
            s, cut, cite = entry
            try:
                require(
                    self.library.prepare(_use(s), (cut,)).citations == (cite,), "changed_receipt"
                )
            except (RightsError, TimeoutError, ConnectionError):
                gaps.append(Gap("external", "unverified_receipt", version=s.ref.version))
        for source in sources:
            try:
                evidence, hits = self._scan(request, source, key)
            except (RightsError, TimeoutError, ConnectionError):
                self._completed.pop((key, source.key()), None)
                gaps.append(Gap("external", "unverified_source", version=source.ref.version))
                continue
            checked.append(evidence)
            wording.extend(hits)
            selected.append(
                alignment.Source(
                    source.ref,
                    source.prepared.edition.group,
                    source.steps,
                    source.readings,
                    source.joined,
                )
            )
        report = alignment.align(
            request.steps,
            tuple(selected),
            encoder=self.index.encoder.version,
            genre=request.genre,
            background=background,
            wording=tuple(wording),
            gaps=tuple(gaps),
        )
        cases = _cases(report)
        outcomes, pending, permits = self._review(request, cases, supplemental or {})
        result = Result(
            request.candidate,
            request.scope,
            request.mode,
            _identity(key, sources, background_key),
            tuple(checked),
            cases,
            report.clues,
            report.seams,
            outcomes,
            pending,
            report.gaps,
            permits,
        )
        if result.passed and not self.confirm(result, request, sources, background=background):
            return replace(result, gaps=(Gap("external", "changed_permission"),))
        return result

    def confirm(self, result, request, sources, *, background=None):
        return result.passed and self.current(result, request, sources, background=background)

    def current(self, result, request, sources, *, background=None):
        """Recheck complete evidence and live grants. A negative decision stays negative."""
        bg = self._background if background is None else fingerprint(asdict(background))
        if (
            not result.checked
            or result.pending
            or result.gaps
            or result.key != _identity(request.key(), sources, bg)
        ):
            return False
        try:
            for source in sources:
                self._resolve(request, source)
            for use, sel in result.permits:
                _proof(self.library, use, sel)
        except (RightsError, TimeoutError, ConnectionError):
            return False
        return True
