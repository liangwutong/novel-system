"""E11. Review the locked edition with live sources. Never reopen an old chapter verdict."""

import json
from collections import defaultdict
from dataclasses import dataclass, replace
from types import SimpleNamespace

from novel.core.material.model import check
from novel.core.rights import Window
from novel.core.rights.policy import fingerprint
from novel.library.alignment import Background
from novel.library.checks import Request, Source
from novel.library.review import Decision
from novel.prompts.compile.model import canonical
from novel.verify.overlap import Overlap
from novel.verify.overlap.external import _steps, gap_list, supplements
from novel.verify.overlap.record import _comparison
from novel.workflow import graph

from .manifest import Candidate


def _origins(c, catalog, worker):
    """Map actual writer packets back to locked chapters. Include unknown planner sends."""
    book = worker.book
    check(graph.head(c, book) == catalog.snapshot, "changed_delivery")
    editions = {(s.ref.version, s.prepared.edition.batch) for s in worker.sources}
    have = {
        (s.grant.catalog, s.bounds, q.sha256)
        for r in worker.receipts
        for s, q in zip(r.selections, r.citations, strict=True)
    }
    used = {}
    for f in catalog.frames:
        p = f.request.payload
        check(all((v, b) in editions for v, b, _, _ in p["sources"]), "missing_delivery_source")
        row = c.execute(
            "SELECT manifest FROM candidate_handoffs WHERE book_id=? AND writer=?",
            (book, p["writer"]),
        ).fetchone()
        manifest = row and json.loads(row[0])
        check(manifest and fingerprint(manifest) == p["candidate"], "changed_locked_candidate")
        for call in manifest["calls"]:
            reading = call["origins"]["reading"]
            if reading:
                used[call["packet"]] = (f.chapter, reading)

    rows = c.execute(
        """SELECT u.packet,json_extract(u.manifest,'$.reading'),m.version,m.comparison,m.evidence
        FROM learning_uses u JOIN task_calls t USING(book_id,task_id,attempt)
        LEFT JOIN learning_materials m USING(book_id,packet)
        WHERE u.book_id=? AND t.input_sha256=u.packet AND t.state!='rejected'
        ORDER BY u.packet,m.position""",
        (book,),
    )
    seen = set()
    joined = defaultdict(set)
    stamps = {(s.ref.version, s.ref.stamp) for s in worker.sources}
    records = []
    for packet, reading, version, stamp, raw in rows:
        check((version, stamp) in stamps and raw, "missing_read_source")
        data = json.loads(raw)
        check(
            data["windows"]
            and all(
                (version, Window(**w), h) in have
                for w, h in zip(data["windows"], data["hashes"], strict=True)
            ),
            "missing_book_reading",
        )
        if packet in used:
            chapter, expected = used[packet]
            check(reading == expected, "changed_book_reading")
            joined[version].add(chapter)
        seen.add(packet)
        records.append((packet, reading, version, stamp, raw))
    check(used.keys() <= seen, "missing_book_packet")
    check(
        not c.execute(
            """SELECT 1 FROM learning_holds WHERE book_id=? AND resolution IS NULL""", (book,)
        ).fetchone(),
        "open_learning_issue",
    )
    for version, stamp in stamps:
        check(
            not c.execute(
                """SELECT 1 FROM learning_stops WHERE book_id=? AND version=?
              AND credential=? AND purpose='compare'""",
                (book, version, stamp),
            ).fetchone(),
            "comparison_closed",
        )
    return fingerprint(records), joined


def _sources(worker, joined, first, last):
    result = []
    for source in worker.sources:
        numbers = joined.get(source.ref.version, set()).union(source.joined)
        result.append(
            replace(source, joined=tuple(sorted(n for n in numbers if first <= n <= last)))
        )
    return tuple(result)


@dataclass(frozen=True, repr=False)
class Proof:
    catalog: Candidate
    worker: Overlap
    readings: str
    sources: tuple[Source, ...]
    background: Background
    windows: tuple

    @property
    def summary(self):
        return dict(
            catalog=self.catalog.digest,
            readings=self.readings,
            windows=[dict(scope=req.scope, **_comparison(result)) for req, result in self.windows],
        )

    @property
    def digest(self):
        return fingerprint(self.summary)

    def confirm(self, c):
        """Complete the live library check before claiming the freeze task."""
        return self._valid(c, external=True)

    def fence(self, c):
        """No index, object store or library call while holding the book write lock."""
        return self._valid(c, external=False)

    def _valid(self, c, *, external):
        w = self.worker
        if w.sources != self.sources or w.background != self.background:
            return False
        try:
            pin, joined = _origins(c, self.catalog, w)
            if pin != self.readings:
                return False
            for req, result in self.windows:
                n = req.local.text.source.local_id
                if req.receipts != w.receipts or req.names != w.names or req.common != w.common:
                    return False
                if external:
                    sources = _sources(w, joined, max(1, n - 1), n)
                    if not w.checks.confirm(result, req, sources, background=w.background):
                        return False
                grants = {x.stamp for x in result.checked}
                grants.update(sel.grant.fingerprint for _, sel in result.permits)
                if any(
                    c.execute(
                        "SELECT 1 FROM revoked_sources WHERE book_id=? AND stamp=?", (w.book, g)
                    ).fetchone()
                    for g in grants
                ):
                    return False
            return True
        except (ValueError, PermissionError, ConnectionError, TimeoutError):
            return False


def _windows(catalog, worker):
    previous = None
    for frame, changes in zip(catalog.frames, catalog.changes, strict=True):
        passage = SimpleNamespace(candidate=frame, changes=changes)
        local = tuple(
            replace(s, scene=frame.chapter) for s in _steps(worker.checks.index.encoder, passage)
        )
        details = [
            (r.item.种类, r.item.主体, r.item.对象, r.item.前态, r.item.后态) for r in changes
        ]
        current = (frame, local, details)
        pair = (previous, current) if previous else (current,)
        steps = tuple(s for _, group, _ in pair for s in group)
        ordered = tuple(
            replace(s, action=i, reveal=i if s.reveal else None) for i, s in enumerate(steps, 1)
        )
        clauses = tuple(
            dict.fromkeys(
                q
                for r in catalog.requirements
                if r.start <= frame.chapter and r.stop >= pair[0][0].chapter
                for q in r.quotes
            )
        )
        query = " ".join(dict.fromkeys(row[0] for _, _, rows in pair for row in rows))
        yield Request(
            "book",
            catalog.digest,
            f"核书第{frame.chapter}章",
            frame.version,
            ordered,
            worker.background.genre,
            query or "场景经过",
            canonical([dict(卷=f.volume, 章=f.chapter, 变化=rows) for f, _, rows in pair]),
            "只按已锁原文及委托依据核对，不推定独立构想。",
            "\n".join(clauses) or "无指定原句",
            locked=tuple(f"已锁第{f.chapter}章" for f, _, _ in pair),
            receipts=worker.receipts,
            previous=previous[0].version if previous else None,
            names=worker.names,
            common=worker.common,
        )
        previous = current


def _needs(c, book, result):
    """A resumed C07 supplement must reopen the original missing ranges, not spend another call."""
    gaps = gap_list(result)
    returned = {(out.number, out.version) for out in result.outcomes}
    for number in dict.fromkeys(result.pending):
        rows = c.execute(
            """SELECT a.version,d.content FROM originality_reviews a
            JOIN originality_reviews b USING(book_id,issue,version,candidate)
            JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.task_id
            JOIN dispatch_replies d ON d.book_id=t.book_id AND d.task_id=t.task_id
                AND d.result_ref=t.result_ref AND d.status='accepted'
            WHERE a.book_id=? AND a.issue=? AND a.candidate=? AND a.supplement=0 AND b.supplement=1""",
            (book, number, result.candidate),
        )
        for version, raw in rows:
            if (number, version) in returned:
                continue
            prior = Decision.model_validate_json(raw)
            check(prior.疑点号 == number and prior.结论 == "补证", "changed_supplement")
            gaps.append((number, version, [(g.一侧, g.首段, g.末段) for g in prior.缺口]))
    return gaps


def compare(catalog, comparison):
    w = comparison
    check(
        catalog.snapshot.book_id == w.book
        and catalog.frames
        and tuple(f.chapter for f in catalog.frames)
        == tuple(range(1, catalog.snapshot.last_chapter + 1)),
        "incomplete_delivery",
    )
    pin, joined = w.db.read(lambda c: _origins(c, catalog, w))
    check(
        all(0 < n <= len(catalog.frames) for s in w.sources for n in s.joined),
        "missing_delivery_scene",
    )
    source_set, background = w.sources, w.background
    windows = []
    for n, req in enumerate(_windows(catalog, w), 1):
        sources = _sources(w, joined, max(1, n - 1), n)
        result = w.checks.check(req, sources, background=w.background)
        gaps = (
            w.db.read(lambda c, result=result: _needs(c, w.book, result)) if result.pending else ()
        )
        extra = supplements(req, sources, gaps)
        if extra:
            result = w.checks.check(req, sources, background=w.background, supplemental=extra)
        check(result.passed and len(result.checked) == len(sources), "book_overlap_pending")
        windows.append((req, result))
    proof = Proof(catalog, w, pin, source_set, background, tuple(windows))
    check(w.db.read(proof.confirm), "changed_delivery_sources")
    return proof
