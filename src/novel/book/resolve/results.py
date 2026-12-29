"""Only selected dispatch results are visible to the independent I03 verifier."""

from dataclasses import astuple, dataclass

from novel.book import extract
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change

from .materials import Mention
from .protocol import Condition, Proposal


@dataclass(frozen=True, slots=True)
class Resolved:
    candidates: dict
    mentions: tuple[Mention, ...]
    proposals: tuple[Proposal, ...]
    conditions: tuple[Condition, ...]
    receipts: tuple[str, ...]


def save(c, current, request, part, proposal, ref, conditions):
    book = request.book_id
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies
        WHERE book_id=? AND task_id=? AND result_ref=? AND status='accepted'""",
        (book, request.task_id, ref),
    ).fetchone()[0]
    c.execute(
        """INSERT INTO resolve_outputs
            (book_id,part,task_id,attempt,request_id,result_ref,proposal) VALUES(?,?,?,?,?,?,?)""",
        (
            book,
            part,
            request.task_id,
            attempt,
            request.request_id,
            ref,
            canonical(proposal.model_dump()),
        ),
    )
    c.executemany(
        "INSERT INTO resolve_conditions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ((book, part, n, *astuple(data)) for n, data in enumerate(conditions, 1)),
    )
    return Change(current, (RecordRef(book, "候选归并", part, 1),))


def _conditions(c, book, candidate=None):
    """Use either endpoint or the originating claim to look up a constraint and its evidence."""
    query = """SELECT owner,position,lhs,rhs,relation,low_state,low,high_state,high,unit,activation,anchor
             FROM resolve_conditions WHERE book_id=?"""
    args = (book,)
    if candidate is not None:
        query += " AND (lhs=? OR rhs=? OR owner=?)"
        args += (candidate,) * 3
    return tuple(Condition(*row) for row in c.execute(query + " ORDER BY owner,position", args))


def _parts(c, book, *, parent=None):
    parts = c.execute(
        """WITH RECURSIVE descendants(id) AS (
            SELECT task_id FROM tasks WHERE book_id=?1 AND parent=?2 AND kind='resolve'
            UNION
            SELECT t.task_id FROM tasks t JOIN descendants d ON t.parent=d.id
            WHERE t.book_id=?1 AND t.kind='resolve'
        )
        SELECT b.part,o.proposal,o.result_ref,t.state,t.result_ref,r.status,
        EXISTS(SELECT 1 FROM tasks child WHERE child.book_id=b.book_id AND child.parent=b.task_id AND child.kind='resolve') AS internal
        FROM resolve_batches b LEFT JOIN resolve_outputs o USING(book_id,part,task_id)
        LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
        JOIN tasks t ON t.book_id=b.book_id AND t.task_id=b.task_id
        WHERE b.book_id=?1 AND (?2 IS NULL OR b.task_id IN (SELECT id FROM descendants))
        ORDER BY b.part""",
        (book, parent),
    ).fetchall()
    check(
        all(
            state == "done"
            and chosen
            and (internal and not ref or not internal and ref == chosen and status == "accepted")
            for _, _, ref, state, chosen, status, internal in parts
        ),
        "incomplete_resolution",
    )
    return [row for row in parts if not row[-1]]


def conditions(c, book, candidate):
    check(_parts(c, book), "incomplete_resolution")
    return _conditions(c, book, candidate)


def results(c, book):
    batches = extract.results(c, book)
    originals = {(v.batch, v.local_no): v for b in batches for v in b.candidates}
    candidates = {
        n: originals[b, i]
        for n, b, i in c.execute(
            "SELECT candidate,batch,local_no FROM resolve_candidates WHERE book_id=? ORDER BY candidate",
            (book,),
        )
    }
    parts = _parts(c, book)
    check(
        len(originals) == len(candidates) and bool(parts) == bool(originals),
        "incomplete_resolution",
    )
    mentions = tuple(
        Mention(*r)
        for r in c.execute(
            """SELECT candidate,mention,paragraph,start,end,spelling
        FROM resolve_mentions WHERE book_id=? ORDER BY mention,candidate""",
            (book,),
        )
    )
    return Resolved(
        candidates,
        mentions,
        tuple(Proposal.model_validate_json(r[1]) for r in parts),
        _conditions(c, book),
        tuple(r[2] for r in parts),
    )
