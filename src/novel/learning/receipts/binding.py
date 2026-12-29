"""Derive the local, text-free link to the exact approved question and receiving job."""

import json
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256

from novel.core.material import RecordRef
from novel.core.rights import Action, Grant, Selection, Use, Window
from novel.core.rights.policy import digest, label, positive
from novel.gateway.approval import Approvals
from novel.gateway.dispatch import require
from novel.learning.question import Permit, Topic
from novel.library.read import Ref
from novel.prompts.compile.model import canonical
from novel.workflow import graph


@dataclass(frozen=True, slots=True)
class Provenance:
    ref: Ref
    family: str
    index: str
    search: str
    comparison: Grant = field(repr=False)
    prefix: tuple[Window, str] | None = None


@dataclass(frozen=True, slots=True)
class Context:
    topic: Topic = field(repr=False)
    permit: Permit = field(repr=False)
    revision: int
    subject: str
    sources: tuple[Provenance, ...]


def comparison(subject, project, grant, windows, hashes, port):
    require(type(grant) is Grant and windows and port is not None, "comparison_required")
    require(grant.subject == subject and grant.project == project, "comparison_scope")
    use = Use(subject, project, grant.purpose, Action.COMPARE)
    selected = tuple(Selection(grant, b) for b in windows)
    reading = port.prepare(use, selected)
    require(
        reading.use == use
        and reading.selections == selected
        and [c.sha256 for c in reading.citations] == hashes,
        "different_edition",
    )
    return reading


def materials(reader, package, sources, port):
    selected = package.compiled.reading.selections
    require(type(sources) is tuple and len(sources) == len(package.links), "missing_source")
    for n, (link, source) in enumerate(zip(package.links, sources, strict=True), 1):
        require(type(source) is Provenance and source.ref == link.ref, "wrong_source")
        label(source.family)
        digest(source.index)
        digest(source.search)
        if source.prefix is not None:
            before, seen = source.prefix
            require(type(before) is Window, "invalid_prefix")
            digest(seen)
        version = link.ref.version
        group = [
            (s, c)
            for s, c in zip(selected, package.compiled.reading.citations, strict=True)
            if s.grant.catalog == version
        ]
        require(group and source.comparison.catalog == version, "wrong_source")
        windows = tuple(s.bounds for s, _ in group)
        hashes = [c.sha256 for _, c in group]
        comparison(reader.subject, reader.project, source.comparison, windows, hashes, port)
        evidence = canonical(
            dict(
                family=source.family,
                link=asdict(link),
                prefix=[asdict(before), seen] if source.prefix else None,
                windows=[asdict(w) for w in windows],
                hashes=hashes,
            )
        )
        yield (
            version,
            n,
            source.search,
            link.stamp,
            group[0][0].grant.fingerprint,
            source.comparison.fingerprint,
            source.index,
            evidence,
        )


def binding(package, packet, context):
    job = package.job
    req = job.request
    require(
        type(context) is Context
        and type(context.permit) is Permit
        and type(context.topic) is Topic,
        "wrong_context",
    )
    topic = context.topic
    positive(context.revision)
    label(context.subject)
    require(
        topic.parent.book_id == req.book_id
        and topic.parent.run_id == req.run_id
        and topic.parent.expected == req.expected
        and topic.mutable
        and (topic.purpose == "主笔") == (job.purpose == "writer")
        and (topic.viewpoint, topic.cutoff, topic.moment, topic.chapter)
        == (job.viewpoint, job.cutoff, job.moment, job.chapter),
        "wrong_decision",
    )
    original = package.original or topic.choice.source
    require(type(original) is RecordRef and original.book_id == req.book_id, "missing_original")
    bound = replace(req, payload={"request": req.fingerprint, "packet": packet})
    manifest = canonical(
        dict(
            identity=package.identity,
            stage=topic.stage,
            trigger=topic.triggered_by,
            original=asdict(original),
            purpose=job.purpose,
            role=asdict(job.schema.key),
            receiver=asdict(job.receiver),
            reviewer=asdict(job.reviewer),
            reading=package.compiled.reading.fingerprint,
            package=package.fingerprint,
            compiled=package.compiled.fingerprint,
            bound=bound.fingerprint,
        )
    )
    return (
        req.book_id,
        packet,
        req.task_id,
        job.attempt,
        req.request_id,
        topic.scope(context.permit),
        topic.decision,
        context.revision,
        context.subject,
        manifest,
    )


def question(c, service, package, context):
    topic = context.topic
    book = service.book
    job = package.job
    row = c.execute(
        "SELECT * FROM learning_questions WHERE book_id=? AND scope=?",
        (book, topic.scope(context.permit)),
    ).fetchone()
    require(
        row
        and row["topic"] == topic.scope()
        and row["parent"] == topic.parent.task_id
        and row["released"]
        and sha256(row["released"]).hexdigest() == package.identity
        and json.loads(row["released"])["匿名请求号"] == row["anonymous"],
        "wrong_question",
    )
    require(graph.head(c, book) == job.request.expected, "changed_premise")
    task = graph.current(c, book, job.request.task_id)
    require(task["run_id"] == job.request.run_id and task["state"] != "stale", "wrong_task")
    # A question already released has its own history. Subsequent disclosures do not
    # become retroactive inputs to that receipt.
    prior = c.execute(
        """SELECT q.released FROM learning_questions q JOIN send_reviews r
        ON r.book_id=q.book_id AND r.target_task=q.task_id
        AND r.request_id=('W01_' || q.review_task)
        WHERE q.book_id=? AND q.chapter=? AND q.released IS NOT NULL AND r.review_id <
        (SELECT max(review_id) FROM send_reviews WHERE book_id=? AND target_task=?)
        ORDER BY q.rowid""",
        (book, topic.chapter, book, row["task_id"]),
    )
    Approvals(service).require_packet(
        replace(topic.parent, task_id=row["task_id"]),
        topic.chapter,
        package.identity,
        connection=c,
        history=tuple(sha256(r[0]).hexdigest() for r in prior),
        review_request=f"W01_{row['review_task']}",
    )
