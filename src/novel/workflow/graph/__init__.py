"""One book's dependency graph. SQL state changes share a writer and transaction."""

from collections import deque
from dataclasses import dataclass, fields
from graphlib import CycleError, TopologicalSorter

from novel.core.material import Versions
from novel.core.material.model import identifier, number

from .state import (
    GraphError,
    Status,
    approve,
    arm,
    block,
    claim,
    correct,
    current,
    differences,
    head,
    inspect,
    next_chapter,
    report,
    require,
    resume,
    retry,
    seal,
    skip,
    valid,
    wait,
)

__all__ = [
    "GraphError",
    "Status",
    "Task",
    "Edge",
    "create",
    "add",
    "claim",
    "inspect",
    "current",
    "approve",
    "block",
    "correct",
    "report",
    "resume",
    "retry",
    "seal",
    "skip",
    "wait",
    "refresh",
    "reopen",
    "valid",
]

_REVISIONS = tuple(f.name for f in fields(Versions)[2:])


@dataclass(frozen=True, slots=True)
class Task:
    id: int
    kind: str
    snapshot_id: str
    scope: str
    acceptance: str
    parent: int | None = None
    optional: bool = False
    chapter: int | None = None
    revision: int = 1
    depends: tuple[str, ...] = _REVISIONS


@dataclass(frozen=True, slots=True)
class Edge:
    task: int
    prerequisite: int
    revision: int = 1
    required: bool = True


def create(c, book_id, run_id, snapshot_id):
    identifier(run_id)
    c.execute("INSERT INTO runs VALUES(?,?,?)", (book_id, run_id, snapshot_id))


def _topology(c, book, run, edges):
    sorter = TopologicalSorter()
    for a, b in c.execute(
        "SELECT task_id,prerequisite FROM dependencies WHERE book_id=? AND run_id=?", (book, run)
    ):
        sorter.add(a, b)
    for edge in edges:
        sorter.add(edge.task, edge.prerequisite)
    try:
        sorter.prepare()
    except CycleError:
        raise GraphError("cyclic_task") from None


def add(c, book_id, run_id, tasks, edges=()):
    """New subproblems can only consume a running parent's frozen input."""
    require(
        c.execute("SELECT 1 FROM runs WHERE book_id=? AND run_id=?", (book_id, run_id)).fetchone(),
        "unknown_run",
    )
    parents = set()
    proposed = list(edges)
    rows = []
    counts = {}
    new = {}
    for t in tasks:
        number(t.id, 1)
        number(t.revision, 1)
        identifier(t.kind)
        require(t.id not in new and t.scope and t.acceptance, "invalid_task")
        require(t.depends and set(t.depends) <= set(_REVISIONS), "invalid_dependencies")
        root, depth = t.id, 0
        if t.kind == "write":
            require(t.chapter == next_chapter(c, book_id), "wrong_chapter")
            require(
                not any(other.kind == "write" for other in new.values())
                and not c.execute(
                    "SELECT 1 FROM tasks WHERE book_id=? AND kind='write' AND state NOT IN ('done','stale')",
                    (book_id,),
                ).fetchone(),
                "writer_active",
            )
        if t.parent is not None:
            p = current(c, book_id, t.parent)
            require(
                p["run_id"] == run_id
                and p["state"] == "running"
                and p["kind"] != "idea"
                and p["snapshot_id"] == t.snapshot_id,
                "invalid_parent",
            )
            root = p["root"]
            depth = p["depth"] + int(t.kind == "specialty")
            parents.add(t.parent)
            proposed.append(Edge(t.parent, t.id, t.revision, not t.optional))
        if t.kind == "specialty":
            require(t.parent is not None and depth <= 2, "specialty_depth")
            if root not in counts:
                counts[root] = c.execute(
                    "SELECT count(*) FROM tasks WHERE book_id=? AND root=? AND kind='specialty'",
                    (book_id, root),
                ).fetchone()[0]
            counts[root] += 1
            require(counts[root] <= 6, "specialty_limit")
        new[t.id] = t
        rows.append(
            (
                book_id,
                t.id,
                run_id,
                t.kind,
                t.snapshot_id,
                t.snapshot_id,
                t.scope,
                t.acceptance,
                t.revision,
                ",".join(t.depends),
                t.optional,
                t.chapter,
                t.parent,
                root,
                depth,
            )
        )

    def version(i, consumer=False):
        if i in new:
            return new[i].revision
        row = current(c, book_id, i)
        require(row["run_id"] == run_id and row["state"] != "stale", "invalid_edge")
        if consumer:
            require(row["state"] in ("waiting", "ready") or i in parents, "active_consumer")
        return row["revision"]

    links = []
    if proposed:
        _topology(c, book_id, run_id, proposed)
        for e in proposed:
            require(version(e.prerequisite) == e.revision, "edge_revision")
            links.append(
                (
                    book_id,
                    run_id,
                    e.task,
                    version(e.task, True),
                    e.prerequisite,
                    e.revision,
                    e.required,
                )
            )
    c.executemany(
        """INSERT INTO tasks(book_id,task_id,run_id,kind,snapshot_id,basis,scope,acceptance,
            revision,depends,optional,chapter,parent,root,depth,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'waiting')""",
        rows,
    )
    c.executemany(
        """INSERT INTO dependencies(book_id,run_id,task_id,revision,prerequisite,required_revision,required)
            VALUES(?,?,?,?,?,?,?)""",
        links,
    )
    c.executemany(
        "UPDATE tasks SET state='waiting' WHERE book_id=? AND task_id=?",
        ((book_id, p) for p in parents),
    )
    arm(c, book_id, run_id)


def refresh(c, book_id, actual: Versions, still_valid=None):
    """Keep the frozen snapshot. Rebase only with a positive business recheck."""
    require(head(c, book_id) == actual, "stale_head")
    invalid = set()
    for row in c.execute(
        "SELECT * FROM tasks WHERE book_id=? AND sealed=0 AND state<>'stale' AND basis<>?",
        (book_id, actual.snapshot_id),
    ).fetchall():
        changed = differences(c, row, actual)
        if changed:
            if still_valid is not None and still_valid(row, frozenset(changed)) is True:
                c.execute(
                    "UPDATE tasks SET basis=? WHERE book_id=? AND task_id=?",
                    (actual.snapshot_id, book_id, row["task_id"]),
                )
            else:
                invalid.add(row["task_id"])
    queue = deque(invalid)
    while queue:
        task = queue.popleft()
        for (child,) in c.execute(
            """SELECT t.task_id FROM dependencies d
               JOIN tasks t ON d.book_id=t.book_id AND d.task_id=t.task_id
               WHERE d.book_id=? AND d.prerequisite=? AND t.sealed=0 AND t.state<>'stale'""",
            (book_id, task),
        ):
            if child not in invalid:
                invalid.add(child)
                queue.append(child)
    c.executemany(
        "UPDATE tasks SET state='stale',reason='basis_changed' WHERE book_id=? AND task_id=?",
        ((book_id, i) for i in invalid),
    )
    return tuple(sorted(invalid))


def reopen(c, book_id, parent, tasks, *, retained=()):
    """Re-run unsealed local results before their parent starts consuming the handoff."""
    p = current(c, book_id, parent)
    require(tasks and p["state"] in ("waiting", "ready") and valid(c, p), "parent_started")
    for n in tasks:
        row = current(c, book_id, n)
        require(
            row["kind"] == "specialty"
            and row["parent"] == parent
            and not row["sealed"]
            and row["state"] in ("done", "blocked")
            and valid(c, row),
            "cannot_reopen",
        )
        consumers = c.execute(
            """SELECT t.* FROM dependencies d JOIN tasks t USING(book_id,task_id)
               WHERE d.book_id=? AND d.prerequisite=? AND d.task_id<>?""",
            (book_id, n, parent),
        )
        for t in consumers:
            require(
                t["parent"] == parent
                and t["kind"] == "specialty"
                and not t["sealed"]
                and (
                    t["state"] in ("waiting", "ready")
                    or t["task_id"] in tasks
                    or t["state"] == "done"
                    and (t["task_id"], t["result_ref"]) in retained
                ),
                "active_consumer",
            )
    for n in tasks:
        c.execute(
            """UPDATE tasks SET state='waiting',outcome=NULL,result_ref=NULL,reason=NULL,
            resume_when=NULL,retry_utc=NULL WHERE book_id=? AND task_id=?""",
            (book_id, n),
        )
        c.execute(
            "UPDATE dependencies SET consumed=NULL WHERE book_id=? AND task_id=?", (book_id, n)
        )
    arm(c, book_id, p["run_id"])
