"""Commit the selected complete scene as one provisional chapter. No memory or publication."""

import json
from dataclasses import asdict, dataclass, field
from hashlib import sha256

from novel.core.material import Domain, Kind, RecordRef, Request, Source, TextVersion
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.storage.sqlite import sources
from novel.workflow import graph
from novel.writing import receive

from . import seam


@dataclass(frozen=True, slots=True)
class Candidate:
    parent: int
    writer: int
    chapter: int
    branch: str
    revision: int
    chars: int
    version: TextVersion
    text: str = field(repr=False)
    extract_task: int
    comparison_task: int
    manifest: dict = field(repr=False)


def _hash(text):
    return sha256(text.encode()).hexdigest()


def _request(snapshot, parent, manifest):
    task = manifest.get("assembly", parent)
    return Request(
        snapshot.book_id,
        "planning",
        task,
        f"候选{task}",
        snapshot,
        dict(manifest=fingerprint(manifest)),
        branch=manifest["branch"],
    )


def _read_call(release, draft):
    job = draft.job
    call = release.service.latest(job.request.task_id)
    check(
        call
        and call.state in ("complete", "fragment")
        and call.attempt == job.attempt
        and call.input_sha256 == draft.fingerprint,
        "wrong_writer_call",
    )
    packet = draft._packet(release.writing)
    saved = journal.load(release.db, call)
    check(
        saved
        and saved.result_ref == call.result_ref
        and saved.key == job.schema.key
        and saved.fingerprint == packet.compiled.fingerprint,
        "wrong_writer_reply",
    )
    result = saved.result
    return saved, dict(
        task=call.task_id,
        attempt=call.attempt,
        revision=draft.scene.revision,
        viewpoint=job.viewpoint,
        moment=job.moment,
        call_id=call.call_id,
        request=job.request.request_id,
        request_id=result.request_id,
        packet=call.input_sha256,
        result_ref=saved.result_ref,
        status=saved.status,
        mode=saved.key.mode,
        finish=result.reply.finish_reason if result.reply else None,
        model=result.model,
        usage=asdict(result.usage) if result.usage else None,
        elapsed_ns=result.elapsed_ns,
        content_sha256=_hash(result.reply.content) if result.reply else None,
        origins=json.loads(receive._origins(packet.compiled)),
    )


def _proof(c, book, m):
    from novel.learning.receipts import _stops, guard_candidate

    calls = m["calls"]
    if "selection" in m or any(call.get("mode") == "trial" for call in calls):
        from novel.writing.select.evidence import prefix

        prefix(c, book, m)
        calls = calls[1:]
    for call in calls:
        if not call["origins"]["reading"]:
            continue
        if call["status"] == "accepted":
            check(guard_candidate(c, book, call["task"]) == call["packet"], "changed_reading")
        else:
            # A fragment may have contributed to a retained prefix without a T12 candidate.
            check(
                all(kind == "index" for _, kind in _stops(c, book, call["packet"])),
                "draft_quarantined",
            )


def _selected(c, b, m, rest):
    _proof(c, b, m)
    if "selection" in m and "assembly" not in m:
        check(m["text_sha256"] == _hash(rest), "changed_trial_text")
        return
    final = m["calls"][-1]
    row = c.execute(
        """SELECT w.*,t.state,t.result_ref FROM writing_candidates w
       JOIN tasks t USING(book_id,task_id)
       JOIN task_calls a USING(book_id,task_id,attempt)
       JOIN receipts r ON r.book_id=w.book_id AND r.operation=w.operation AND r.request_id=w.request_id AND r.task_id=w.task_id
       WHERE w.book_id=? AND w.task_id=? AND w.mode='main' AND a.state='complete'
       AND a.result_ref=t.result_ref""",
        (b, m["writer"]),
    ).fetchone()
    check(
        row
        and row["state"] == "done"
        and row["result_ref"] == final["result_ref"]
        and row["attempt"] == final["attempt"]
        and row["request_id"] == final["request"]
        and row["text_sha256"] == final["content_sha256"]
        and row["chars"] == receive.count(rest)
        and json.loads(row["origins"]) == final["origins"]
        and all(row[k] == m[k] for k in ("branch", "chapter", "scene", "revision")),
        "wrong_candidate",
    )
    if "assembly" not in m and m["original"] != m["writer"]:
        first = m["calls"][0]
        retry = c.execute(
            """SELECT d.* FROM draft_retries d
           JOIN task_calls a ON a.book_id=d.book_id AND a.task_id=d.original
           AND a.attempt=d.attempt AND a.result_ref=d.result_ref
           WHERE d.book_id=? AND d.original=? AND d.writer=?""",
            (b, m["original"], m["writer"]),
        ).fetchone()
        check(
            retry
            and retry["result_ref"] == first["result_ref"]
            and retry["attempt"] == first["attempt"]
            and retry["prefix_end"] == m["prefix_end"]
            and retry["prefix_sha256"] == m["prefix_sha256"],
            "changed_prefix",
        )


def check_questions(c, release, plan, row, original):
    """A caller cannot hide an accepted W03 by reconstructing an ordinary Release."""
    check(all(q.state in ("无效", "已解决", "可选") for q in plan.questions), "unapproved_scene")
    if (
        plan.pending
        or getattr(release, "resolution", None)
        or c.execute(
            "SELECT 1 FROM question_batches WHERE book_id=? AND writer=?",
            (release.book, row["writer"]),
        ).fetchone()
    ):
        from novel.writing.resolution import committed

        committed(c, release, plan, row, original.fingerprint)


def publish(release, original: receive.Draft, final: receive.Draft, kept: str) -> Candidate:
    p, view, row, key = release._state()
    b, snapshot = release.book, release.snapshot
    initial = original.job.request.task_id
    req = final.job.request
    writer, revision = req.task_id, final.scene.revision
    retry = writer != initial
    check(
        release._status(row) == "W04"
        and row["writer"] == initial
        and original.fingerprint == release._draft(p, view, row).fingerprint
        and req.expected == snapshot
        and req.branch == p.branch
        and final.scene.number == release.scene
        and final.scene.chapter == p.chapter
        and revision == original.scene.revision + int(retry)
        and final.scene.key == RoundKey("W04", "continue" if kept else "main"),
        "wrong_assignment",
    )
    calls = []
    if retry:
        prior, info = _read_call(release, original)
        check(
            prior.status != "accepted" and seam.prefix(original.scene, prior) == kept,
            "wrong_prefix",
        )
        calls.append(info)
    else:
        check(not kept and original.fingerprint == final.fingerprint, "unexpected_prefix")
    saved, info = _read_call(release, final)
    check(saved.status == "accepted" and saved.result.reply, "unfinished_candidate")
    calls.append(info)
    rest = saved.result.reply.content
    text = seam.join(original.scene, kept, rest)
    m = dict(
        plan=p.receipt,
        assignment=row["result_ref"],
        context=key,
        original=initial,
        writer=writer,
        chapter=p.chapter,
        scene=release.scene,
        branch=p.branch,
        revision=revision,
        chars=receive.count(text),
        text_sha256=_hash(text),
        prefix_end=len(kept),
        prefix_sha256=_hash(kept),
        calls=calls,
    )
    unit = release.segment
    if unit:
        from novel.writing.scenes.ledger import disclosure

        sent = [original, final] if retry else [original]
        for entry, draft in zip(calls, sent, strict=True):
            entry["disclosure"] = disclosure(draft._packet(release.writing).compiled)
        m.update(last_scene=unit.last, chain=unit.chain)
    request = _request(snapshot, p.task, m)
    store = release.store
    src = Source(Domain.CANDIDATE, b, writer, revision, p.branch)
    data = text.encode()
    raw = store.put(src, Kind.ORIGINAL, data)
    reading = store.put(src, Kind.TEXT, data)
    approval = release.gateway.approval
    active = release.service.guard(release._claim(p.task), request)

    def guard(c):
        if not active(c):
            return False
        release._permit(c, p)
        check_questions(c, release, p, row, original)
        if retry:
            # Only the predecessor's own disclosure set applied before the second send.
            approval.require_packet(
                original.job.request,
                p.chapter,
                original.fingerprint,
                history=tuple(x.reason for x in release.history),
                connection=c,
            )
        approval.require_packet(req, p.chapter, final.fingerprint, connection=c)
        return True

    def commit(c, current):
        _selected(c, b, m, rest)
        if unit:
            from novel.writing.scenes.ledger import save

            return save(c, store, current, unit, request, m, raw, reading)
        return register(c, store, current, p.task, request, m, raw, reading, plan=p)

    if unit:
        from novel.writing.scenes import ledger

        release.gateway.committer.apply("scene_handoff", request, guard=guard, write=commit)
        return release.db.read(lambda c: ledger.load(c, store, snapshot, p.task))
    release.gateway.committer.apply("candidate_handoff", request, guard=guard, write=commit)
    return release.db.read(lambda c: load(c, store, snapshot, p.task))


def prerequisite(m, parent):
    # For a selected trial, the chapter's own committed handoff, never the trial,
    # authorizes the successors. Ordinary handoffs retain their original edge.
    if "selection" in m and "assembly" not in m:
        return parent, 1
    return m["writer"], m.get("writer_revision", m["revision"])


def register(c, store, current, parent, request, m, raw, reading, *, plan=None):
    """Accept one immutable whole manuscript and issue two fresh work items."""
    b, writer, revision = current.book_id, m["writer"], m["revision"]
    chapter, branch = m["chapter"], m["branch"]
    if "selection" in m and "assembly" not in m:
        check(
            plan
            and plan.task == parent
            and plan.trial_end == len(plan.proposal.场次与候选材料编号)
            and m["text_sha256"] == reading.sha256,
            "wrong_trial_range",
        )
    if plan and plan.trial_end:
        check(m["calls"][0]["mode"] == "trial", "selected_trial_only")
        _proof(c, b, m)
    sources.register(c, store, raw, reading, branch=branch)
    n = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    children = (n, n + 1)
    graph.report(c, b, request.task_id, request.fingerprint)
    graph.approve(c, b, request.task_id)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(n, "check", current.snapshot_id, "提取候选事实", "V01", chapter=chapter),
            graph.Task(n + 1, "check", current.snapshot_id, "比对候选原文", "C08", chapter=chapter),
        ),
        tuple(graph.Edge(child, *prerequisite(m, parent)) for child in children),
    )
    c.execute(
        """INSERT INTO candidate_handoffs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            parent,
            m["original"],
            writer,
            current.snapshot_id,
            branch,
            chapter,
            revision,
            m["chars"],
            m["text_sha256"],
            canonical(m),
            *children,
        ),
    )
    selected = RecordRef(b, "候选", writer, revision)
    if plan is not None:
        from novel.learning.receipts import Adoption, choose_packet

        ref = RecordRef(b, "章计划", plan.chapter, plan.version)
        for call in m["calls"]:
            if call["status"] == "accepted" and call["origins"]["reading"]:
                kind = "试稿" if call["mode"] == "trial" else "待核稿"
                candidate = RecordRef(b, kind, call["task"], call["revision"])
                choice = Adoption(candidate, ref, selected, ())
                choose_packet(c, b, call["packet"], lambda *_args, value=choice: value)
    return Change(current, (selected,), successors=children)


# Retired comparisons keep their receipts and disclosures, never the active slot.
ACTIVE = """(SELECT h.* FROM candidate_handoffs h
WHERE NOT EXISTS(SELECT 1 FROM reading_checks r WHERE r.book_id=h.book_id
                 AND r.trial=h.writer AND r.status='retired'))"""


def load(c, store, snapshot, parent: int) -> Candidate:
    """Read by U05 receipt. Do not reacquire a completed preparation root."""
    b = snapshot.book_id
    row = c.execute(
        f"""SELECT h.*,r.receipt_id,r.input_sha256 FROM {ACTIVE} h
        LEFT JOIN receipts r ON r.book_id=h.book_id AND r.actual=h.snapshot_id
        AND r.task_id=coalesce(json_extract(h.manifest,'$.assembly'),h.parent)
        AND r.operation='candidate_handoff' AND r.request_id='候选'||r.task_id
        WHERE h.book_id=? AND h.parent=? AND h.snapshot_id=?
        ORDER BY h.revision DESC LIMIT 1""",
        (b, parent, snapshot.snapshot_id),
    ).fetchone()
    check(row and graph.head(c, b) == snapshot, "missing_handoff")
    m = json.loads(row["manifest"])
    check(
        _request(snapshot, parent, m).fingerprint == row["input_sha256"]
        and all(
            m[k] == row[k]
            for k in ("original", "writer", "branch", "chapter", "revision", "chars", "text_sha256")
        ),
        "changed_handoff",
    )
    _proof(c, b, m)
    writer, revision, branch = row["writer"], row["revision"], row["branch"]
    successors = c.execute(
        """SELECT t.task_id,t.acceptance FROM successors s
        JOIN tasks t USING(book_id,task_id) JOIN dependencies d ON d.book_id=t.book_id
        AND d.task_id=t.task_id AND d.prerequisite=? AND d.required_revision=?
        WHERE s.book_id=? AND s.receipt_id=? AND t.state!='stale' ORDER BY s.position""",
        (*prerequisite(m, parent), b, row["receipt_id"]),
    )
    extract, compare = row["extract_task"], row["comparison_task"]
    check(
        [tuple(s) for s in successors] == [(extract, "V01"), (compare, "C08")],
        "wrong_handoff_tasks",
    )
    source = Source(Domain.CANDIDATE, b, writer, revision, branch)
    version = sources.load(c, store, source, branch=branch)
    check(version.text.sha256 == row["text_sha256"], "changed_candidate")
    return Candidate(
        parent,
        writer,
        row["chapter"],
        branch,
        revision,
        row["chars"],
        version,
        store.read(version.text).decode(),
        extract,
        compare,
        m,
    )
