"""D01. Freeze the local plan for I01, without issuing an authorization or a probe."""

import json
import re
from dataclasses import asdict, dataclass
from sqlite3 import Connection

from novel.core.material import Domain, Span, TextVersion
from novel.core.material.model import check
from novel.prompts import RoundKey, Route, load_registry
from novel.prompts.compile.model import canonical

from .documents import Submission

__all__ = ["Analysis", "Unit", "analysis", "freeze", "paragraphs"]


@dataclass(frozen=True, slots=True)
class Analysis:
    key: RoundKey
    template: str
    route: Route
    budget_fen: int


@dataclass(frozen=True, slots=True)
class Unit:
    number: int
    item: int
    kind: str
    headers: tuple[int, ...]
    subjects: tuple[int, ...]
    sentences: tuple[Span, ...]


def _sentences(value):
    start = 0
    for end in re.finditer(r'[。！？!?]+[”’」』）》）】"]*', value):
        yield start, end.end()
        start = end.end()
    if start < len(value):
        yield start, len(value)


def _rows(book, submission, versions):
    for i, (doc, version) in enumerate(zip(submission.files, versions, strict=True), 1):
        src = version.text.source
        check(
            src.domain is Domain.COMMISSION
            and src.owner_id == book
            and src.local_id == i
            and src.revision == 1,
            "commission_order",
        )
        text = doc.text.decode()
        for p in version.paragraphs:
            value = text[p.start : p.end]
            if doc.lines:
                line = doc.lines[p.number - 1]
                item, kind, headers, subjects = line.item, line.kind, line.headers, line.subjects
            else:
                item, headers, subjects = p.number, (), ()
                kind = (
                    "heading"
                    if re.match(
                        r"^\s*(?:#{1,6}\s|第[零一二三四五六七八九十百千\d]+[卷章](?:\s|$))", value
                    )
                    else "paragraph"
                )
            yield (
                book,
                i,
                src.revision,
                p.number,
                item,
                kind,
                canonical(headers),
                canonical(subjects),
                canonical(list(_sentences(value))),
            )


def freeze(
    c: Connection, submission: Submission, versions: tuple[TextVersion, ...], *, budget_fen: int
):
    """Inside the one U05 accept transaction, after U04 and submissions."""
    book = versions[0].text.source.owner_id
    record = c.execute(
        "SELECT input_sha256,budget_fen FROM submissions WHERE book_id=?", (book,)
    ).fetchone()
    check(
        record is not None and tuple(record) == (submission.fingerprint, budget_fen),
        "submission_mismatch",
    )
    template = load_registry().resolve(RoundKey("I01"))
    c.execute(
        "INSERT INTO intake_analysis VALUES(?,?,?,?)",
        (book, template.key.revision, template.digest, canonical(asdict(template.route))),
    )
    c.executemany(
        """INSERT INTO intake_units
          (book_id,local_id,revision,paragraph_no,item_no,kind,headers,subjects,sentences)
          VALUES(?,?,?,?,?,?,?,?,?)""",
        _rows(book, submission, versions),
    )


def analysis(c: Connection, book: str, *, profile=None) -> Analysis:
    """Compare the registered template and optional T10 binding before I01 dispatch."""
    row = c.execute(
        """SELECT instruction,template,route,budget_fen
                    FROM intake_analysis JOIN submissions USING(book_id) WHERE book_id=?""",
        (book,),
    ).fetchone()
    check(row is not None, "commission_not_frozen")
    key = RoundKey("I01", revision=row["instruction"])
    template = load_registry().resolve(key)
    check(
        row["template"] == template.digest and row["route"] == canonical(asdict(template.route)),
        "analysis_changed",
    )
    if profile is not None:
        check(
            profile.book_id == book
            and profile.key == key
            and profile.route == template.route
            and profile.template == template.digest
            and profile.purpose == "summary",
            "analysis_profile",
        )
    return Analysis(key, template.digest, template.route, row["budget_fen"])


def paragraphs(c: Connection, version: TextVersion) -> tuple[Unit, ...]:
    """Return local, ordered U03 coordinates including blank paragraphs. No duplicate text."""
    src = version.text.source
    check(src.domain is Domain.COMMISSION, "commission_required")
    rows = c.execute(
        """SELECT u.* FROM intake_units u JOIN sources s
           USING(book_id,domain,local_id,revision,branch)
           WHERE u.book_id=? AND u.local_id=? AND u.revision=? AND s.text_sha256=? AND s.original_sha256=?
           ORDER BY paragraph_no""",
        (src.owner_id, src.local_id, src.revision, version.text.sha256, version.original.sha256),
    )
    items = []
    for row in rows:
        n = row["paragraph_no"]
        spans = tuple(Span(n, a, b) for a, b in json.loads(row["sentences"]))
        items.append(
            Unit(
                n,
                row["item_no"],
                row["kind"],
                tuple(json.loads(row["headers"])),
                tuple(json.loads(row["subjects"])),
                spans,
            )
        )
    check(items and len(items) == len(version.paragraphs), "incomplete_commission")
    return tuple(items)
