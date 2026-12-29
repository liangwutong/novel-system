"""D07. Build or recover a version-local action graph without adopting the plan."""

from dataclasses import replace
from hashlib import sha256

from novel.core.material.model import check, number
from novel.memory.opening import planning
from novel.workflow.graph import head

from .index import Dependency, Graph, ResultRef, length_rules
from .protocol import Action, Candidate, Goal, Issue, Result

__all__ = [
    "Action",
    "Goal",
    "Issue",
    "Result",
    "Dependency",
    "Graph",
    "ResultRef",
    "length_rules",
    "build",
    "save",
    "load",
    "bind",
]


def _read(c, book, version):
    row = c.execute(
        "SELECT snapshot_id,payload,digest FROM action_candidates WHERE book_id=? AND version=?",
        (book, version),
    ).fetchone()
    check(row, "unknown_candidate")
    check(sha256(row[1].encode()).hexdigest() == row[2], "candidate_drift")
    return row[0], Candidate.model_validate_json(row[1]), row[2]


def _parents(c, snapshot, versions):
    if not versions:
        return set()
    # A replacement of an ancestor invalidates the old lineage for new plans.
    book = snapshot.book_id
    live = dict(
        c.execute(
            """SELECT scope,version FROM action_bindings
           JOIN book_snapshots USING(book_id,snapshot_id)
           WHERE book_id=? AND plan<=? ORDER BY plan""",
            (book, snapshot.plan),
        )
    ).values()
    pending = list(versions)
    visited = set()
    sources = set()
    while pending:
        v = pending.pop()
        if v in visited:
            continue
        check(v in live, "inactive_parent")
        visited.add(v)
        _, parent, _ = _read(c, book, v)
        if v in versions:
            sources.update(
                ResultRef(book, v, i, j)
                for i, a in enumerate(parent.actions, 1)
                for j in range(1, len(a.预期结果) + 1)
            )
        pending.extend(parent.parents)
    return sources


def _graph(c, snapshot, version, data):
    memory = planning(c, snapshot)
    check(
        len(set(data.parents)) == len(data.parents) and all(p < version for p in data.parents),
        "invalid_parent",
    )
    g = Graph(snapshot, version, memory, data, _parents(c, snapshot, data.parents))
    g.digest = sha256(data.model_dump_json().encode()).hexdigest()
    return g


def build(c, snapshot, version, actions, *, parents=(), goals=(), issues=(), near=()):
    number(version, 1)
    data = Candidate(
        actions=list(actions),
        parents=list(parents),
        goals=list(goals),
        issues=list(issues),
        near=list(near),
    )
    return _graph(c, snapshot, version, data)


def load(c, snapshot, version):
    number(version, 1)
    source, data, _ = _read(c, snapshot.book_id, version)
    check(snapshot.snapshot_id == source, "wrong_candidate_snapshot")
    return _graph(c, snapshot, version, data)


def save(c, graph):
    """Use the caller's U05 transaction. No separate commit or approval is implied."""
    s = graph.snapshot
    check(head(c, s.book_id) == s, "stale_candidate")
    body = graph.data.model_dump_json()
    check(sha256(body.encode()).hexdigest() == graph.digest, "candidate_drift")
    c.execute(
        "INSERT INTO action_candidates VALUES(?,?,?,?,?)",
        (s.book_id, graph.version, s.snapshot_id, body, graph.digest),
    )
    c.executemany(
        "INSERT INTO action_parents VALUES(?,?,?)",
        ((s.book_id, graph.version, p) for p in graph.data.parents),
    )


def bind(c, graph, scope, after):
    """Only the verified plan writer binds its selected version into its new U05 snapshot."""
    s = graph.snapshot
    check(
        head(c, s.book_id) == s
        and after == replace(s, snapshot_id=after.snapshot_id, plan=s.plan + 1)
        and after.snapshot_id != s.snapshot_id,
        "stale_candidate",
    )
    source, _, digest = _read(c, s.book_id, graph.version)
    check(
        source == s.snapshot_id
        and digest == graph.digest
        and digest == sha256(graph.data.model_dump_json().encode()).hexdigest(),
        "candidate_drift",
    )
    c.execute(
        "INSERT INTO action_bindings VALUES(?,?,?,?)",
        (s.book_id, graph.version, scope, after.snapshot_id),
    )
