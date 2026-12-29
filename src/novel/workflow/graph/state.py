"""Task transitions on the caller's U04 write connection. No independent worker queue."""

from dataclasses import dataclass
from datetime import UTC, datetime

from novel.core.material import Versions


class GraphError(ValueError):
    pass


def require(value, code):
    if not value:
        raise GraphError(code)


def utc(t):
    require(isinstance(t, datetime) and t.utcoffset() is not None, "naive_time")
    return t.astimezone(UTC).isoformat(timespec="microseconds")


def current(c, book_id, task_id):
    row = c.execute(
        "SELECT * FROM tasks WHERE book_id=? AND task_id=?", (book_id, task_id)
    ).fetchone()
    require(row, "unknown_task")
    return row


def head(c, book):
    row = c.execute(
        "SELECT * FROM book_head JOIN book_snapshots USING(book_id,snapshot_id) WHERE book_id=?",
        (book,),
    ).fetchone()
    return Versions(**row) if row else None


def next_chapter(c, book):
    now = head(c, book)
    return now.last_chapter + 1 if now else 1


def differences(c, row, actual):
    if row["basis"] == actual.snapshot_id:
        return frozenset()
    basis = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?",
        (row["book_id"], row["basis"]),
    ).fetchone()
    require(basis, "unknown_basis")
    return frozenset(k for k in row["depends"].split(",") if basis[k] != getattr(actual, k))


def valid(c, row):
    """A switched head is visible before refresh. Check actual inputs up to sealed history."""
    book = row["book_id"]
    actual = head(c, book)
    if actual is None or row["state"] == "stale":
        return False
    inputs = c.execute(
        """WITH RECURSIVE chain(id) AS (
        SELECT ? UNION SELECT d.prerequisite FROM dependencies d
        JOIN chain ON d.task_id=chain.id JOIN tasks t ON t.book_id=d.book_id AND t.task_id=d.task_id
        WHERE d.book_id=? AND t.sealed=0
    ) SELECT t.book_id,t.basis,t.depends,t.state FROM chain JOIN tasks t ON t.task_id=chain.id
      WHERE t.book_id=? AND t.sealed=0""",
        (row["task_id"], book, book),
    )
    return all(t["state"] != "stale" and not differences(c, t, actual) for t in inputs)


def missing(c, book, run):
    rows = c.execute(
        """SELECT d.task_id,d.prerequisite FROM dependencies d
        JOIN tasks p ON p.book_id=d.book_id AND p.task_id=d.prerequisite
        JOIN tasks t ON t.book_id=d.book_id AND t.task_id=d.task_id
        WHERE d.book_id=? AND d.run_id=? AND t.state IN ('waiting','ready','blocked')
        AND (p.state<>'done' OR (d.required=1 AND p.outcome<>'value'))
        ORDER BY d.task_id,d.prerequisite""",
        (book, run),
    )
    result = {}
    for child, parent in rows:
        result.setdefault(child, []).append(parent)
    return {k: tuple(v) for k, v in result.items()}


def arm(c, book, run):
    gaps = missing(c, book, run)
    rows = c.execute(
        """SELECT task_id,state FROM tasks WHERE book_id=? AND run_id=?
        AND state IN ('ready','waiting') AND reason IS NULL""",
        (book, run),
    )
    changes = []
    for i, old in rows:
        state = "waiting" if i in gaps else "ready"
        if old != state:
            changes.append((state, book, i))
    c.executemany("UPDATE tasks SET state=? WHERE book_id=? AND task_id=?", changes)
    return gaps


@dataclass(frozen=True, slots=True)
class Status:
    ready: tuple[int, ...]
    missing: dict[int, tuple[int, ...]]
    stops: dict[int, tuple[str, str]]


def inspect(c, book_id, run_id, now) -> Status:
    require(
        c.execute("SELECT 1 FROM runs WHERE book_id=? AND run_id=?", (book_id, run_id)).fetchone(),
        "unknown_run",
    )
    c.execute(
        """UPDATE tasks SET retry_utc=NULL,reason=NULL,resume_when=NULL
        WHERE book_id=? AND run_id=? AND state='waiting' AND retry_utc<=?""",
        (book_id, run_id, utc(now)),
    )
    gaps = arm(c, book_id, run_id)
    rows = c.execute(
        """SELECT * FROM tasks
        WHERE book_id=? AND run_id=? AND state IN ('ready','waiting','blocked') ORDER BY task_id""",
        (book_id, run_id),
    )
    ready = []
    stops = {}
    for row in rows:
        i = row["task_id"]
        if row["state"] == "ready":
            if valid(c, row):
                ready.append(i)
            else:
                stops[i] = ("basis_changed", "refresh")
        elif row["reason"]:
            stops[i] = (row["reason"], row["resume_when"])
    return Status(tuple(ready), gaps, stops)


def claim(c, book_id, task_id, now):
    row = current(c, book_id, task_id)
    require(task_id in inspect(c, book_id, row["run_id"], now).ready, "not_ready")
    if row["kind"] == "write":
        require(row["chapter"] == next_chapter(c, book_id), "wrong_chapter")
    used = c.execute(
        "SELECT count(*) FROM tasks WHERE book_id=? AND state='running'", (book_id,)
    ).fetchone()[0]
    require(used < 4, "workers_full")
    c.execute(
        """UPDATE dependencies AS d SET consumed=(
        SELECT outcome FROM tasks WHERE book_id=d.book_id AND task_id=d.prerequisite)
        WHERE d.book_id=? AND d.task_id=? AND consumed IS NULL""",
        (book_id, task_id),
    )
    c.execute("UPDATE tasks SET state='running' WHERE book_id=? AND task_id=?", (book_id, task_id))


def report(c, book_id, task_id, result_ref):
    require(isinstance(result_ref, str) and result_ref.strip(), "missing_result")
    require(valid(c, current(c, book_id, task_id)), "stale_result")
    n = c.execute(
        """UPDATE tasks SET state='review',result_ref=?
        WHERE book_id=? AND task_id=? AND state='running'""",
        (result_ref, book_id, task_id),
    )
    require(n.rowcount == 1, "late_result")


def _finish(c, book_id, task_id, outcome):
    row = current(c, book_id, task_id)
    require(valid(c, row), "stale_result")
    if outcome == "value":
        require(row["state"] == "review" and row["result_ref"], "not_reviewed")
    else:
        require(
            row["optional"]
            and row["result_ref"] is None
            and row["state"] in ("waiting", "ready", "running", "blocked"),
            "not_optional",
        )
        require(
            not c.execute(
                "SELECT 1 FROM dependencies WHERE book_id=? AND prerequisite=? AND required=1",
                (book_id, task_id),
            ).fetchone(),
            "required_input",
        )
    c.execute(
        """UPDATE tasks SET state='done',outcome=?,reason=NULL,resume_when=NULL,retry_utc=NULL
        WHERE book_id=? AND task_id=?""",
        (outcome, book_id, task_id),
    )
    arm(c, book_id, row["run_id"])


def approve(c, book_id, task_id):
    _finish(c, book_id, task_id, "value")


def skip(c, book_id, task_id, outcome):
    require(outcome in ("empty", "limit"), "unknown_outcome")
    _finish(c, book_id, task_id, outcome)


def _pause(c, book_id, task_id, state, reason, condition, after=None):
    require(reason and condition, "missing_resume")
    row = current(c, book_id, task_id)
    allowed = ("waiting", "ready", "running", "review") if state == "blocked" else ("running",)
    require(row["state"] in allowed, "not_active")
    c.execute(
        """UPDATE tasks SET state=?,reason=?,resume_when=?,retry_utc=?
        WHERE book_id=? AND task_id=?""",
        (state, reason, condition, after, book_id, task_id),
    )


def wait(c, book_id, task_id, reason, resume_when):
    _pause(c, book_id, task_id, "waiting", reason, resume_when)


def block(c, book_id, task_id, reason, resume_when):
    _pause(c, book_id, task_id, "blocked", reason, resume_when)


def resume(c, book_id, task_id, condition):
    row = current(c, book_id, task_id)
    require(
        row["state"] in ("waiting", "blocked")
        and condition
        and row["resume_when"] == condition
        and row["retry_utc"] is None,
        "wrong_resume",
    )
    state = "review" if row["result_ref"] else "waiting"
    c.execute(
        """UPDATE tasks SET state=?,reason=NULL,resume_when=NULL
        WHERE book_id=? AND task_id=?""",
        (state, book_id, task_id),
    )
    arm(c, book_id, row["run_id"])


def retry(c, book_id, task_id, reason, until):
    after = utc(until)
    _pause(c, book_id, task_id, "waiting", reason, after, after)


def correct(c, book_id, task_id, reason):
    row = current(c, book_id, task_id)
    require(
        row["state"] == "review"
        and row["kind"] == "specialty"
        and reason
        and not row["corrections"],
        "correction_limit",
    )
    c.execute(
        """UPDATE tasks SET state='ready',corrections=1,result_ref=NULL
        WHERE book_id=? AND task_id=?""",
        (book_id, task_id),
    )


def seal(c, book_id, tasks):
    for task in tasks:
        n = c.execute(
            """UPDATE tasks SET sealed=1 WHERE book_id=? AND task_id=? AND state='done'""",
            (book_id, task),
        )
        require(n.rowcount == 1, "cannot_seal")
