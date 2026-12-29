"""G07. The approved anonymous packet is immutable throughout lookup and reading."""

import json
from dataclasses import asdict, replace
from hashlib import sha256

from novel.core.rights import Selection, authorize
from novel.core.rights.policy import fingerprint, positive, require
from novel.library.rank import independent_process
from novel.library.retrieve.model import approved, decode

from .binding import from_library
from .ledger import Interrupted, Ledger
from .windows import (
    Admission,
    Chapter,
    Edition,
    Interval,
    Page,
    Pin,
    Ref,
    Report,
    catalog_rows,
    first_read,
    normalize,
)

__all__ = [
    "Admission",
    "Chapter",
    "Edition",
    "Interrupted",
    "Interval",
    "Page",
    "Reads",
    "Ref",
    "Report",
    "from_library",
]


class Reads:
    def __init__(self, db, raw, *, access, search, resolve, retrieval=None):
        self.question, anonymous, token = decode(raw)
        self.raw, self.identity = raw, sha256(raw).hexdigest()
        self.access, self.search, self.resolve = access, search, resolve
        self.admission = access(self.identity)
        require(type(self.admission) is Admission, "unapproved_question")
        self.permit = self.admission.access
        approved(self.permit, anonymous, token)
        require(
            db.identity.subject == self.permit.use.subject
            and db.identity.book_id == "learning_" + anonymous,
            "learning_scope",
        )
        positive(self.admission.queries)
        positive(self.admission.reads)
        quote = json.loads(raw)["预算"]
        scope = asdict(self.admission)
        if retrieval is not None:
            scope["retrieval"] = retrieval
        self.ledger = Ledger(
            db,
            anonymous,
            self.identity,
            fingerprint(scope),
            min(2, quote["查询"], self.admission.queries),
            min(3, quote["选读"], self.admission.reads),
        )

    def takeover(self, confirm):
        """Supervisor only. Confirm the successor's execution lease in the write transaction."""
        self._check()
        self.ledger.takeover(confirm)

    def _check(self):
        require(self.access(self.identity) == self.admission, "changed_admission")

    def _edition(self, ref, stamp, batch):
        require(type(ref) is Ref and ref.request == self.identity, "foreign_candidate")
        positive(ref.number)
        scope = [
            s.selection
            for s in self.permit.sources
            if s.selection.grant.catalog == ref.version and s.selection.grant.fingerprint == stamp
        ]
        require(scope, "outside_selection")
        e = self.resolve(self.identity, ref.version, stamp)
        require(
            type(e) is Edition and e.catalog.fingerprint == ref.version and e.batch == batch,
            "edition_changed",
        )
        grant = scope[0].grant
        for selection in scope:
            authorize(grant, self.permit.use_for(grant), selection.bounds, e.reader.now())
        e.reader.authority.require_active((grant,))
        return e, grant, tuple(s.bounds for s in scope)

    def _open(self, pin, windows=None):
        e, grant, allowed = self._edition(pin.ref, pin.stamp, pin.batch)
        directory = catalog_rows(e.catalog.lines, allowed)
        opened = normalize(e.catalog, allowed, windows or pin.opened)
        reading = e.reader.prepare(
            self.permit.use_for(grant), tuple(Selection(grant, w) for w in opened)
        )
        if windows is None and pin.receipt:
            require(pin.receipt == reading.fingerprint, "changed_reading")
        gaps = pin.gaps
        if any(c.gap_before for c in directory) and "目录缺段或缺章" not in gaps:
            gaps = (*gaps, "目录缺段或缺章")
        return Page(
            pin.ref, pin.group, pin.hit, pin.target, opened, pin.intervals, gaps, directory, reading
        )

    def _state(self, state=None):
        self._check()
        state = state or self.ledger.load()
        known = {}
        for receipt in state.saved.values():
            for pin in receipt.pages:
                require(pin.ref.request == self.identity, "foreign_candidate")
                # Withdrawal of an already touched source invalidates the old decision.
                self._edition(pin.ref, pin.stamp, pin.batch)
                prev = known.get(pin.ref)
                known[pin.ref] = (
                    pin if not prev else replace(prev, opened=prev.opened + pin.opened, receipt="")
                )
        return state, known

    def _report(self, state, pages):
        for receipt in state.saved.values():
            for pin in receipt.pages:
                self._edition(pin.ref, pin.stamp, pin.batch)
        self._check()
        return Report(tuple(pages), state.queries, state.expansions, state.stopped)

    def _run(self, state, key, kind, make, excluded=()):
        if key in state.saved:
            omitted = {n for receipt in state.saved.values() for n in receipt.excluded}
            pages = [
                self._open(pin) for pin in state.saved[key].pages if pin.ref.number not in omitted
            ]
            return self._report(state, pages)
        require(
            not state.stopped and (state.expansions if kind == "expand" else state.queries),
            "read_limit",
        )
        require((kind == "initial") == (not state.saved), "missing_initial")
        owner = self.ledger.reserve(state, key, kind)
        try:
            pins = make()
            pages = [self._open(pin) for pin in pins]
            self._check()
            final = []
            for pin, page in zip(pins, pages, strict=True):
                self._edition(pin.ref, pin.stamp, pin.batch)
                final.append(replace(pin, opened=page.opened, receipt=page.reading.fingerprint))
            state = self.ledger.finish(key, owner, tuple(final), excluded)
        except BaseException as exc:
            self.ledger.interrupt(key, owner)
            if isinstance(exc, (OSError, RuntimeError)) or str(exc) == "library_unavailable":
                raise Interrupted("learning_unavailable") from None
            raise
        return self._report(state, pages)

    def find(self, rephrase="", excluded=()):
        state, known = self._state()
        require(type(rephrase) is str and type(excluded) is tuple, "invalid_requery")
        expression = " ".join(rephrase.split())
        require(not excluded or expression, "invalid_requery")
        if expression:
            q = self.question
            approved_terms = (q.眼前写法, q.关系与处境, q.需读范围.起, q.需读范围.止)
            require(
                all(any(word in field for field in approved_terms) for word in expression.split()),
                "unapproved_terms",
            )
            require(
                all(type(r) is Ref and type(r.number) is int and r in known for r in excluded),
                "foreign_candidate",
            )
        omitted = tuple(sorted(set(excluded), key=lambda r: r.number))
        kind = "requery" if expression else "initial"
        key = fingerprint([self.identity, kind, expression, [r.number for r in omitted]])

        def run():
            avoid = tuple((r.version, known[r].target) for r in omitted)
            result = self.search(self.raw, expression, avoid)
            require(result.identity == self.identity and len(result.selected) <= 3, "wrong_request")
            pins = []
            seen = {(p.ref.version, p.target) for p in known.values()}
            remaining = [p for ref, p in known.items() if ref not in omitted]
            for c in result.selected:
                group = fingerprint([self.identity, c.group])
                if c.key in seen or len(remaining) >= 3:
                    continue
                if any(
                    p.group == group and not independent_process(c, p.ref.version, p)
                    for p in remaining
                ):
                    continue
                seen.add(c.key)
                ref = Ref(self.identity, len(known) + len(pins) + 1, c.version)
                e, _, allowed = self._edition(ref, c.stamp, c.batch)
                require(
                    any(a.covers(c.hit) and a.covers(c.target) for a in allowed),
                    "outside_selection",
                )
                opened, intervals = first_read(
                    c, self.question.需读范围.粒度, catalog_rows(e.catalog.lines, allowed)
                )
                pins.append(
                    Pin(
                        ref,
                        c.stamp,
                        c.batch,
                        group,
                        c.hit,
                        c.target,
                        opened,
                        intervals,
                        c.gaps,
                        "",
                        c.process
                        if c.complete and self.question.需读范围.粒度 in ("跨卷过程", "完整过程")
                        else None,
                    )
                )
                remaining.append(pins[-1])
            return tuple(pins)

        return self._run(state, key, kind, run, tuple(r.number for r in omitted))

    def _read(self, ref, windows, missing):
        state, known = self._state()
        require(
            type(ref) is Ref
            and type(ref.number) is int
            and ref in known
            and not any(ref.number in receipt.excluded for receipt in state.saved.values()),
            "foreign_candidate",
        )
        require(type(windows) is tuple and windows, "empty_range")
        pin = known[ref]
        e, _, allowed = self._edition(ref, pin.stamp, pin.batch)
        actual = normalize(e.catalog, allowed, windows)
        opened = normalize(e.catalog, allowed, pin.opened)
        if all(any(s.covers(w) for s in opened) for w in actual):
            return self._report(state, [self._open(pin, actual)])
        require(missing, "outside_opened")
        key = fingerprint(
            [self.identity, "expand", ref.number, [asdict(w) for w in actual], missing]
        )
        return self._run(state, key, "expand", lambda: (replace(pin, opened=actual, receipt=""),))

    def page(self, ref, windows):
        return self._read(ref, windows, "")

    def expand(self, ref, windows, missing):
        require(type(missing) is str and missing.strip(), "missing_reason")
        return self._read(ref, windows, " ".join(missing.split()))

    def history(self):
        """Successful operations only. Rebuild the exact scope before each L05 decision."""
        self._check()
        return tuple(self._view(frame) for frame in self.ledger.history())

    def current(self):
        return self._view(None)

    def _view(self, frame):
        state, known = self._state(frame)
        if state.pending:
            raise Interrupted("read_pending")
        omitted = {n for receipt in state.saved.values() for n in receipt.excluded}
        return self._report(
            state, [self._open(p) for p in known.values() if p.ref.number not in omitted]
        )
