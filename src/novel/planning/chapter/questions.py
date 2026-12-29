"""Persist internal identities by source position. A review sees only ordered aliases."""

import json
from dataclasses import dataclass

from novel.core.material.model import check
from novel.planning.book.materials import digest
from novel.prompts.compile.model import canonical


@dataclass(frozen=True)
class Registered:
    id: int
    scene: int
    ordinal: int
    category: str
    origin: dict
    question: str
    impact: str
    state: str
    judgment: dict | None


def origin(inputs, alias):
    if alias in inputs.upstream:
        g = inputs.position.volume.graph
        return dict(
            alias=alias,
            kind="action",
            number=inputs.upstream[alias],
            version=g.version,
            proof=g.digest,
        )
    cite = inputs.aliases[alias]
    return dict(
        alias=alias,
        kind="constraint" if alias.startswith("R") else "evidence",
        number=inputs.records[alias],
        version=cite.source.revision,
        source=cite.source.local_id,
        proof=cite.sha256,
    )


def register(c, request, p, version, origins):
    b = request.book_id
    branch = request.branch or "main"
    latest = c.execute(
        "SELECT coalesce(max(question_id),0) FROM chapter_questions WHERE book_id=?", (b,)
    ).fetchone()[0]
    for i, j, q in p.questions():
        source = (b, request.parent, branch, i, "P07", request.task_id, version, j)
        info = origins[q.关联号]
        stamp = digest([source, q.model_dump(), info])
        existing = c.execute(
            """SELECT digest FROM chapter_questions WHERE book_id=? AND parent=? AND branch=? AND scene=?
                 AND source_kind=? AND source_id=? AND source_version=? AND ordinal=?""",
            source,
        ).fetchone()
        if existing:
            check(existing[0] == stamp, "question_collision")
            continue
        latest += 1
        c.execute(
            """INSERT INTO chapter_questions
             (book_id,parent,branch,scene,source_kind,source_id,source_version,ordinal,version,
              question_id,category,origin,question,impact,digest,state)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'待核')""",
            (*source, version, latest, q.类别, canonical(info), q.问题, q.影响, stamp),
        )


def read(c, b, version):
    rows = c.execute(
        """SELECT * FROM chapter_questions WHERE book_id=? AND version=?
                  AND source_kind='P07' ORDER BY scene,ordinal""",
        (b, version),
    )
    result = []
    for r in rows:
        source = (
            b,
            r["parent"],
            r["branch"],
            r["scene"],
            r["source_kind"],
            r["source_id"],
            r["source_version"],
            r["ordinal"],
        )
        info = json.loads(r["origin"])
        text = dict(
            类别=r["category"], 关联号=info.get("alias"), 问题=r["question"], 影响=r["impact"]
        )
        check(
            r["source_version"] == version and digest([source, text, info]) == r["digest"],
            "changed_question",
        )
        result.append(
            Registered(
                r["question_id"],
                r["scene"],
                r["ordinal"],
                r["category"],
                info,
                r["question"],
                r["impact"],
                r["state"],
                json.loads(r["judgment"]) if r["judgment"] else None,
            )
        )
    return tuple(result)


def verify(registered, p, answers=None):
    keys = tuple(p.questions())
    check(len(registered) == len(keys), "question_count")
    for alias, (row, (i, j, q)) in enumerate(zip(registered, keys, strict=True), 1):
        check(
            (row.scene, row.ordinal, row.category, row.origin["alias"], row.question, row.impact)
            == (i, j, q.类别, q.关联号, q.问题, q.影响),
            "changed_question",
        )
        if answers is not None:
            answer = answers[alias]
            check(
                row.state == answer.判定 and row.judgment == answer.model_dump(), "wrong_decision"
            )


def decide(c, b, version, answers):
    rows = read(c, b, version)
    check(len(rows) == len(answers), "question_count")
    for alias, q in enumerate(rows, 1):
        item = answers[alias]
        check(
            item["原句"] == q.question and item["计划落点"] == f"第{q.scene}场", "question_mismatch"
        )
        check(
            c.execute(
                """UPDATE chapter_questions SET state=?,judgment=? WHERE book_id=? AND question_id=? AND state='待核'""",
                (item["判定"], canonical(item), b, q.id),
            ).rowcount
            == 1,
            "already_decided",
        )
