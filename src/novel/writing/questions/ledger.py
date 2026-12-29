"""J01. Reuse D12's source registry. Only a frozen request can resolve aliases later."""

import json
import secrets
from dataclasses import asdict, dataclass

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.planning import chapter, ending
from novel.planning.book.materials import digest
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .selection import Event, Item


@dataclass(frozen=True)
class Mapping:
    unit: str
    revision: int
    writer: int
    items: tuple[Item, ...]


def lookup(c, request, packet):
    b = request.book_id
    row = c.execute(
        """SELECT * FROM question_batches
           WHERE book_id=? AND request_id=? AND active AND decision_task=?""",
        (b, request.request_id, request.task_id),
    ).fetchone()
    check(
        row
        and row["original"] == request.to_bytes()
        and row["packet"] == packet
        and graph.head(c, b) == request.expected
        and row["writer"] == request.payload["writer"]
        and row["unit"] == request.payload["unit"]
        and row["revision"] == request.payload["revision"],
        "stale_mapping",
    )
    items = []
    for entry in c.execute(
        """SELECT * FROM question_entries WHERE book_id=? AND request_id=? AND ordinal IS NOT NULL
           ORDER BY ordinal""",
        (b, request.request_id),
    ):
        values = json.loads(entry["detail"])
        item = Item(
            **{**values, "actions": tuple(values["actions"]), "evidence": tuple(values["evidence"])}
        )
        check(
            item.alias == entry["alias"] == f"{row['prefix']}-{len(items) + 1}"
            and item.question_id == entry["question_id"]
            and entry["ordinal"] == len(items) + 1,
            "wrong_mapping",
        )
        items.append(item)
    check(
        items and digest([asdict(x) for x in items]) == request.payload["mapping"], "wrong_mapping"
    )
    return Mapping(row["unit"], row["revision"], row["writer"], tuple(items))


def _identities(c, plan, writer, data):
    b = writer.request.book_id
    branch = writer.request.branch
    parent = plan.position.task
    pending = {q.id: q for q in plan.questions if q.scene in data.scenes and q.state == "可选"}
    latest = c.execute(
        "SELECT coalesce(max(question_id),0) FROM chapter_questions WHERE book_id=?", (b,)
    ).fetchone()[0]
    additions = []
    ids = {}
    numbered = {}
    for s in data.signals:
        event = s.source
        if isinstance(event, Event):
            source = (
                b,
                parent,
                branch,
                s.scene,
                event.kind,
                event.source,
                event.revision,
                event.ordinal,
            )
            proof = dict(position=s.evidence, subject=s.subject)
            stamp = digest([source, plan.version, s.category, proof, s.focus, s.effect])
            if source not in ids:
                row = c.execute(
                    """SELECT question_id,digest FROM chapter_questions WHERE book_id=? AND parent=?
                       AND branch=? AND scene=? AND source_kind=? AND source_id=? AND source_version=? AND ordinal=?""",
                    source,
                ).fetchone()
                if row:
                    check(row["digest"] == stamp, "question_collision")
                    ids[source] = row["question_id"]
                else:
                    latest += 1
                    ids[source] = latest
                    additions.append(
                        (
                            *source,
                            plan.version,
                            latest,
                            s.category,
                            canonical(proof),
                            s.focus,
                            s.effect,
                            stamp,
                        )
                    )
            qid = ids[source]
        else:
            qid = event
            q = pending.get(qid)
            check(
                q
                and q.scene == s.scene
                and q.category == s.category
                and s.binding == q.origin["alias"],
                "unverified_question",
            )
        check(qid not in numbered or numbered[qid] == s, "question_collision")
        numbered[qid] = s
    check(pending.keys() <= numbered.keys(), "unmapped_question")
    return numbered, additions


def reserve(c, review, writer, data):
    req = review.request
    b = req.book_id
    check(graph.head(c, b) == req.expected, "stale_snapshot")
    plan = chapter.results(c, req.expected)
    check(
        plan.chapter == writer.chapter and data.scenes[-1] <= len(plan.proposal.场次与候选材料编号),
        "wrong_scene",
    )
    if plan.permit:
        ending.active(c, req.expected, plan.permit)
    scope = (
        b,
        plan.position.task,
        writer.request.branch,
        data.scenes,
        writer.schema.key.card,
        data.turn,
    )
    unit = digest(scope)
    prior = c.execute(
        "SELECT * FROM question_batches WHERE book_id=? AND unit=? ORDER BY revision DESC LIMIT 1",
        (b, unit),
    ).fetchone()
    identities = _identities(c, plan, writer, data)
    if prior and prior["active"]:
        check(
            prior["review_request"] == req.request_id and prior["revision"] == data.revision,
            "active_mapping",
        )
        return scope, identities, prior["prefix"], prior["decision_task"], prior
    check(data.revision == (prior["revision"] + 1 if prior else 1), "wrong_revision")
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    for _ in range(8):
        prefix = secrets.token_hex(6)
        if not c.execute(
            "SELECT 1 FROM question_batches WHERE book_id=? AND prefix=?", (b, prefix)
        ).fetchone():
            return scope, identities, prefix, task, None
    raise ValueError("prefix_collision")


def save(c, review, writer, batch, scope, inputs, numbered, additions, skipped):
    r = review.request
    b = r.book_id
    w = writer.request.task_id
    request = batch.decision.request if batch.decision else r
    task = request.task_id if batch.decision else None
    row = graph.current(c, b, w)
    check(
        row["state"] in ("waiting", "ready")
        and row["snapshot_id"] == r.expected.snapshot_id
        and row["run_id"] == r.run_id
        and row["chapter"] == writer.chapter,
        "active_writer",
    )
    check(
        c.execute(
            """SELECT 1 FROM dependencies WHERE book_id=? AND task_id=? AND prerequisite=? AND required""",
            (b, w, r.task_id),
        ).fetchone(),
        "missing_approval_dependency",
    )
    if task:
        graph.add(
            c,
            b,
            r.run_id,
            (
                graph.Task(
                    task, "check", r.expected.snapshot_id, "执笔决策", "W03", chapter=writer.chapter
                ),
            ),
            (graph.Edge(task, r.task_id, graph.current(c, b, r.task_id)["revision"]),),
        )
        graph.block(c, b, w, "writing_questions", "decision_applied")
    c.executemany(
        """INSERT INTO chapter_questions
             (book_id,parent,branch,scene,source_kind,source_id,source_version,ordinal,version,
              question_id,category,origin,question,impact,digest,state)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'可选')""",
        additions,
    )
    c.execute(
        """INSERT INTO question_batches
              (book_id,unit,revision,scope,snapshot_id,request_id,original,packet,writer_packet,
               inputs,prefix,decision_task,writer,reviewer,review_request)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            digest(scope),
            batch.revision,
            canonical(scope),
            r.expected.snapshot_id,
            request.request_id,
            request.to_bytes(),
            batch.packet,
            batch.writer_packet,
            inputs,
            batch.prefix,
            task,
            w,
            r.task_id,
            r.request_id,
        ),
    )
    entries = [
        (
            b,
            request.request_id,
            x.question_id,
            x.question_id,
            i,
            x.alias,
            canonical(asdict(x)),
            "入选",
        )
        for i, x in enumerate(batch.items, 1)
    ]
    entries.extend(
        (b, request.request_id, i, rep, None, None, canonical(asdict(numbered[i])), why)
        for i, (rep, why) in skipped.items()
    )
    c.executemany("INSERT INTO question_entries VALUES(?,?,?,?,?,?,?,?)", entries)
    return Change(
        r.expected,
        (RecordRef(b, "执笔问题", r.task_id, batch.revision),),
        successors=(task,) if task else (),
    )
