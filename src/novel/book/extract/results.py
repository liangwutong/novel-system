"""I01 batch receipts and unpromoted candidates for I02 and I04."""

import json
from dataclasses import asdict, dataclass

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change

from .protocol import Coverage, Evidence, Item, Question


@dataclass(frozen=True, slots=True)
class Candidate:
    batch: int
    item: Item
    evidence: tuple[Evidence, ...]

    @property
    def local_no(self):
        return self.item.局部序号

    @property
    def state(self):
        return "待办" if self.item.类别 == "未来硬要求" else "候选"


@dataclass(frozen=True, slots=True)
class BatchResult:
    number: int
    model: str
    attempt: int
    result_ref: str
    coverage: tuple[Coverage, ...]
    questions: tuple[Question, ...]
    candidates: tuple[Candidate, ...]


def save(c, current, request, batch, value, ref, evidence):
    key = request.book_id, batch
    raw = value.model_dump(mode="json")
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies WHERE book_id=? AND task_id=?
                       AND result_ref=? AND status='accepted'""",
        (request.book_id, request.task_id, ref),
    ).fetchone()[0]
    c.execute(
        """INSERT INTO extract_outputs
             (book_id,batch,task_id,attempt,request_id,result_ref,coverage,questions)
             VALUES(?,?,?,?,?,?,?,?)""",
        (
            *key,
            request.task_id,
            attempt,
            request.request_id,
            ref,
            canonical(raw["段落覆盖"]),
            canonical(raw["待回查"]),
        ),
    )
    for row in raw["条目"]:
        n = row["局部序号"]
        c.execute(
            "INSERT INTO extract_candidates VALUES(?,?,?,?,?,?)",
            (*key, n, row["类别"], canonical(row), canonical([asdict(x) for x in evidence[n]])),
        )
    return Change(current, (RecordRef(request.book_id, "提取批", batch, 1),))


def results(c, book) -> tuple[BatchResult, ...]:
    """Only expose selected, committed batches once the entire commission is covered."""
    rows = c.execute(
        """SELECT b.batch,b.first_no,b.last_no,o.coverage,o.questions,o.attempt,
            o.result_ref,r.metadata FROM extract_batches b
            LEFT JOIN extract_outputs o USING(book_id,batch,task_id)
            LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
            JOIN tasks t ON b.book_id=t.book_id AND b.task_id=t.task_id
            WHERE b.book_id=? AND t.state='done' AND t.result_ref=o.result_ref
            AND (t.parent=1 OR EXISTS(SELECT 1 FROM tasks p
                JOIN tasks a ON a.book_id=p.book_id AND a.task_id=p.parent
                WHERE p.book_id=t.book_id AND p.task_id=t.parent AND p.state='done'
                AND (p.parent=1 OR a.state='done')))
            AND r.status='accepted' ORDER BY b.batch""",
        (book,),
    ).fetchall()
    count = c.execute("SELECT count(*) FROM intake_units WHERE book_id=?", (book,)).fetchone()[0]
    end = 0
    out = []
    for row in rows:
        batch = row["batch"]
        check(row["first_no"] == end + 1, "incomplete_extraction")
        end = row["last_no"]
        items = tuple(
            Candidate(
                batch,
                Item.model_validate_json(item),
                tuple(Evidence(**x) for x in json.loads(locations)),
            )
            for item, locations in c.execute(
                """SELECT item,evidence FROM extract_candidates
                WHERE book_id=? AND batch=? ORDER BY local_no""",
                (book, batch),
            )
        )
        out.append(
            BatchResult(
                batch,
                json.loads(row["metadata"])["model"],
                row["attempt"],
                row["result_ref"],
                tuple(Coverage.model_validate(x) for x in json.loads(row["coverage"])),
                tuple(Question.model_validate(x) for x in json.loads(row["questions"])),
                items,
            )
        )
    check(end and end == count, "incomplete_extraction")
    return tuple(out)
