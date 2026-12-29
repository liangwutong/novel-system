"""Bind the proposed local ordinals and scope before U06 attaches any tasks."""

import json
import re
from dataclasses import asdict, replace

from novel.core.material import RecordRef
from novel.gateway.tools import budget
from novel.gateway.tools.protocol import fingerprint, require
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import ASK, ROLES, Design, Direct, Learn, Node, Plan, Proof, catalog


def clean(question):
    return re.sub(r"[\W_]+", "", question.casefold())


def digest(citation):
    return fingerprint(asdict(citation))


def subset(view, parent):
    if (
        view is None
        or parent is None
        or view.snapshot != parent.snapshot
        or view.cutoff > parent.cutoff
    ):
        return False
    if parent.viewpoint is not None and (
        view.viewpoint != parent.viewpoint or view.address != parent.address
    ):
        return False
    if parent.day is not None and (view.day is None or view.day > parent.day):
        return False
    if not set(view.aliases) <= set(parent.aliases) or not set(view.notes) <= set(parent.notes):
        return False
    if parent.allowed is None:
        return True
    if view.allowed is None:
        return False
    limits = {r.position: r for r in parent.allowed}
    for v in view.allowed:
        p = limits.get(v.position)
        if (
            p is None
            or v.day != p.day
            or v.learned != p.learned
            or v.start < p.start
            or (p.stop is not None and (v.stop is None or v.stop > p.stop))
        ):
            return False
    return True


def lineage(c, session):
    b = session.brief
    task = session.parent
    questions = {clean(b.question), clean(b.decision)}
    while True:
        row = c.execute(
            """SELECT i.objective,i.work,t.parent FROM split_items i
                JOIN split_turns t ON i.book_id=t.book_id AND i.turn_id=t.task_id
                WHERE i.book_id=? AND i.task_id=?""",
            (session.book, task),
        ).fetchone()
        if row is None:
            break
        data = json.loads(row["work"])
        require(
            row["objective"] != b.objective
            and clean(b.question) not in (clean(data["问题"]), clean(data["上层问题"])),
            "ancestor_question",
        )
        questions.update((clean(data["问题"]), clean(data["上层问题"])))
        require(
            set(b.editable) <= set(data["影响范围"])
            and (not b.learning or data["可学习"])
            and {digest(q) for q in b.materials} <= set(data["许可段"]),
            "wider_specialty",
        )
        task = row["parent"]
        require(subset(session.view, session.search.view(c, task, waiting=True)), "wider_read")
    return questions


def load(c, book, task):
    """Local H10 instruction only. Acquiring and validating the input grants remain mandatory."""
    row = c.execute(
        "SELECT ordinal,work FROM split_items WHERE book_id=? AND task_id=?", (book, task)
    ).fetchone()
    require(row, "unknown_specialty")
    item = graph.current(c, book, task)
    data = json.loads(row["work"])
    require(
        fingerprint(data) == item["scope"]
        and graph.valid(c, item)
        and ROLES.get(data["操作"]) == item["acceptance"]
        and data["局部序号"] == row["ordinal"],
        "changed_specialty",
    )
    return Node(row["ordinal"], task, item["acceptance"], data)


def basis(s, request):
    return fingerprint([s.basis, request.model_dump()])


def reusable(c, s, request):
    rows = c.execute(
        """SELECT i.task_id,t.result_ref,i.work FROM split_items i JOIN tasks t USING(book_id,task_id)
           WHERE i.book_id=? AND i.basis=? AND t.run_id=? AND t.state='done' AND t.outcome='value'
           ORDER BY i.task_id""",
        (s.book, basis(s, request), s.run_id),
    )
    results = []
    for r in rows:
        data = json.loads(r["work"])
        task = graph.current(c, s.book, r["task_id"])
        if data["最终交付"] and graph.valid(c, task) and fingerprint(data) == task["scope"]:
            results.append([r["task_id"], r["result_ref"], data["交付物"]])
    return results


def _proposals(session, request, decision, left):
    single = isinstance(decision, Direct)
    items = [decision.设计项] if single else sorted(decision.条目, key=lambda a: a.局部序号)
    require(len(items) + int(not single) <= left, "no_merge_capacity")
    allowed = set(range(1, len(items) + 1))
    require({a.局部序号 for a in items} == allowed, "bad_ordinal")
    required = {i.局部序号 for i in items if isinstance(i, Design) and not i.是否可跳过}
    require(required, "no_design")
    labels = catalog()
    seen = set()
    for a in items:
        deps = set(a.前置序号)
        require(
            deps <= allowed and a.局部序号 not in deps and len(deps) == len(a.前置序号),
            "invalid_parent_edge",
        )
        require(
            set(a.影响范围) <= set(request.可改范围) and set(a.输入) <= set(request.前提),
            "outside_parent",
        )
        signature = (
            a.操作,
            frozenset(a.输入),
            frozenset(a.影响范围),
            clean(a.交付物),
            clean(a.核验条件),
        )
        require(
            clean(a.问题) and clean(a.问题) not in session.ancestors and signature not in seen,
            "duplicate_question",
        )
        seen.add(signature)
        if isinstance(a, Design):
            require(a.卡号 == "普通" or a.卡号 in labels, "unknown_specialty")
        elif isinstance(a, Learn):
            require(
                session.brief.learning
                and a.是否可跳过
                and (session.brief.independent.strip() or required.intersection(deps)),
                "unprepared_learning",
            )
        elif isinstance(a, Proof):
            require(
                session.brief.topic and not (session.brief.topic.hard and a.是否可跳过),
                "unbound_question",
            )
    rows = [a.model_dump() for a in items]
    if not single:
        rows.append(
            dict(
                局部序号=0,
                操作="合并",
                问题=request.事项,
                输入=request.前提,
                前置序号=sorted(allowed),
                交付物=request.交付物,
                核验条件=request.验收条件,
                影响范围=request.可改范围,
                是否可跳过=False,
            )
        )
    return rows


def install(s, turn, request, decision):
    book, parent = s.book, s.parent
    rows = _proposals(s, request, decision, turn.left)
    ids = {r["局部序号"]: s.number(f"item{r['局部序号']}") for r in rows}
    tasks = []
    edges = []
    nodes = []
    saved = []
    for row in rows:
        n = row["局部序号"]
        identity = ids[n]
        role = ROLES[row["操作"]]
        data = dict(
            row,
            上层问题=s.brief.question,
            可学习=s.brief.learning,
            许可段=[digest(s.evidence[k]) for k in row["输入"] if k != "任务"],
            最终交付=n == 0 or len(rows) == 1,
        )
        tasks.append(
            graph.Task(
                identity,
                "specialty",
                s.view.snapshot.snapshot_id,
                fingerprint(data),
                role,
                parent=parent,
                chapter=s.chapter,
                optional=row["是否可跳过"],
            )
        )
        edges.extend(
            graph.Edge(identity, ids[p], required=not rows[p - 1]["是否可跳过"])
            for p in row["前置序号"]
        )
        saved.append(
            (book, identity, turn.task, n, s.brief.objective, basis(s, request), canonical(data))
        )
        if n:
            nodes.append(Node(n, identity, role, data))
    req = replace(
        turn.request,
        task_id=parent,
        parent=None,
        payload={"packet": turn.packet, "work": fingerprint(saved)},
    )

    def write(c, current):
        s.live(c)
        require(len(tasks) <= budget(c, book, parent, ASK)[1], "no_merge_capacity")
        root = graph.current(c, book, parent)["root"]
        require(
            not c.execute(
                """SELECT 1 FROM split_items i JOIN tasks t USING(book_id,task_id)
                  WHERE i.book_id=? AND t.root=? AND i.objective=? AND t.state!='stale' LIMIT 1""",
                (book, root, s.brief.objective),
            ).fetchone(),
            "duplicate_objective",
        )
        # This ownership change is local to one transaction. A rejected trial leaves the parent ready.
        graph.claim(c, book, parent, s.service.runtime.clock.utc_now())
        graph.add(c, book, s.run_id, tuple(tasks), tuple(edges))
        c.executemany("INSERT INTO split_items VALUES(?,?,?,?,?,?,?)", saved)
        for n in nodes:
            if n.role == "P05":
                require(subset(s.search.view(c, n.task, waiting=True), s.view), "wider_read")
        return Change(
            current,
            (RecordRef(book, "专项", turn.task, 1),),
            mapping=tuple((n, t) for n, t in ids.items() if n),
            successors=tuple(ids.values()),
        )

    s.committer.apply("split_install", req, guard=lambda c: s.live(c), write=write)

    def verify(c):
        s.live(c)
        for expected in saved:
            row = c.execute(
                "SELECT * FROM split_items WHERE book_id=? AND task_id=?", expected[:2]
            ).fetchone()
            task = graph.current(c, book, expected[1])
            require(row and tuple(row) == expected and graph.valid(c, task), "changed_specialty")

    s.db.read(verify)
    return Plan(decision.决定, decision.理由, tuple(nodes), ids.get(0))
