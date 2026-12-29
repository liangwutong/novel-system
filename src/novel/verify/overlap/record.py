"""A book-only register of decisions, not a second copy of the comparison corpus."""

import json
from dataclasses import asdict, dataclass, field

from novel.core.material import Span
from novel.core.rights.policy import fingerprint
from novel.library.checks import Result
from novel.prompts.compile.model import canonical
from novel.writing.draft.handoff import Candidate

from .external import gap_list
from .internal import Question


@dataclass(frozen=True, slots=True)
class Action:
    status: str
    target: str
    local: tuple[Span, ...]
    public: str


@dataclass(frozen=True, slots=True)
class Report:
    candidate: Candidate
    extract: str
    internal: tuple[Question, ...]
    external: Result | None = field(repr=False)
    actions: tuple[Action, ...]
    status: str
    digest: str
    evidence: str = field(repr=False)
    review: int | None = None

    @property
    def questions(self):
        return tuple(q for q in self.internal if not q.retained)

    @property
    def passed(self):
        return self.status == "passed"

    @property
    def pending(self):
        return self.status in ("verify", "pending", "blocked")


def _position(q):
    return dict(
        source=asdict(q.source),
        text=q.text_sha256,
        spans=[asdict(s) for s in q.spans],
        sha=q.sha256,
    )


def _comparison(result):
    if not result:
        return None

    def pair(case):
        return [
            case.kind,
            case.group,
            [_position(q) for q in case.local],
            [[v.ref.version, [_position(q) for q in v.external], v.pairs] for v in case.variants],
        ]

    return dict(
        key=result.key,
        checked=[asdict(v) for v in result.checked],
        gaps=[asdict(g) for g in result.gaps],
        cases=[pair(v) for v in result.cases],
        clues=[pair(v) for v in result.clues],
        pending=result.pending,
        permits=[s.grant.fingerprint for _, s in result.permits],
        outcomes=[
            [
                o.number,
                o.version,
                o.task_id,
                o.supplemented,
                o.status,
                o.target,
                [[side, index, asdict(w)] for side, index, w in o.proof],
            ]
            for o in result.outcomes
        ],
    )


def _scope(doc, cases, outcome):
    # L07 local appends supplementary evidence after the initial pair. It cannot widen a repair.
    matches = [
        case
        for case in cases
        if case.group == outcome.group
        and case.local == outcome.local[: len(case.local)]
        and any(
            v.ref.version == outcome.version and v.external == outcome.external[: len(v.external)]
            for v in case.variants
        )
    ]
    if len(matches) != 1:
        return ()
    case = matches[0]
    positions = []
    for side, index, w in outcome.proof:
        if side != "本书" or index > len(case.local):
            continue
        q = case.local[index - 1]
        if q.source != doc.version.text.source:
            continue
        if case.kind in ("wording", "name", "dialogue"):
            # Never leave the rest of the exact copied phrase in the writer's seam.
            positions.extend(q.spans)
        else:
            positions.append(Span(w.first, w.start, w.end))
    return tuple(dict.fromkeys(positions))


def report(aggregate, internal, external, receipts, sources, *, review=None, hold=False):
    doc = aggregate.candidate
    outcomes = external.outcomes if external else ()
    actions = tuple(
        Action(
            o.status,
            o.target,
            _scope(doc, external.cases, o),
            o.public,
        )
        for o in outcomes
        if o.status in ("rewrite", "replan", "blocked")
    )
    statuses = {a.status for a in actions}
    if hold or not external or external.gaps or external.pending:
        status = "blocked" if "blocked" in statuses else "pending"
    elif any(a.status == "rewrite" and not a.local for a in actions):
        status = "pending"
    elif actions:
        status = "replan" if "replan" in statuses else "rewrite"
    elif not external.passed:
        status = "pending"
    elif not review and any(not q.retained for q in internal):
        status = "verify"
    else:
        status = "passed"
    data = dict(
        text=doc.version.text.sha256,
        branch=doc.branch,
        revision=doc.revision,
        extract=aggregate.digest,
        candidate=fingerprint(doc.manifest),
        coverage=[asdict(s) for s in aggregate.coverage],
        receipts=[r.fingerprint for r in receipts],
        sources=[s.key() for s in sources],
        internal=[
            [q.id, q.reason, q.retained, [_position(v) for v in q.citations]] for q in internal
        ],
        comparison=_comparison(external),
        review=review,
        status=status,
        more=gap_list(external) if external else [],
    )
    if actions:
        data["repair"] = [[a.target, [asdict(s) for s in a.local]] for a in actions]
    return Report(
        doc,
        aggregate.digest,
        internal,
        external,
        actions,
        status,
        fingerprint(data),
        canonical(data),
        review,
    )


def latest(c, book, writer):
    return c.execute(
        "SELECT * FROM candidate_overlaps WHERE book_id=? AND writer=? ORDER BY id DESC LIMIT 1",
        (book, writer),
    ).fetchone()


def remember(c, book, r):
    obj = r.candidate
    row = latest(c, book, obj.writer)
    if not row or row["digest"] != r.digest:
        c.execute(
            "INSERT INTO candidate_overlaps(book_id,writer,task_id,status,digest,evidence) VALUES(?,?,?,?,?,?)",
            (book, obj.writer, obj.comparison_task, r.status, r.digest, r.evidence),
        )


def requests(c, book, aggregate):
    rows = c.execute(
        """SELECT digest,evidence FROM candidate_overlaps
         WHERE book_id=? AND writer=? AND status='pending' ORDER BY id""",
        (book, aggregate.candidate.writer),
    )
    gaps = {}
    for digest, evidence in rows:
        data = json.loads(evidence)
        if data["extract"] == aggregate.digest and fingerprint(data) == digest:
            for issue, version, parts in data["more"]:
                gaps[issue, version] = (issue, version, parts)
    return tuple(gaps.values())
