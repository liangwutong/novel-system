"""One D12 registration, tied to the actual P07.trial, P02.pair and selected W04."""

import json
from copy import copy
from dataclasses import asdict, replace

from novel.core.material import Request, Versions
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.planning import chapter
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.workflow import graph
from novel.writing import receive
from novel.writing.draft import handoff
from novel.writing.scenes.ledger import disclosure
from novel.writing.trials import projection

from .protocol import KEY


def _archive(c, inputs, selected):
    """Project the chosen components, retaining both real dispatch references."""
    s = inputs.snapshot
    b, root = s.book_id, inputs.parent
    row = c.execute(
        "SELECT * FROM trial_rounds WHERE book_id=? AND parent=? AND status='ready'", (b, root)
    ).fetchone()

    def add(step, task, scope, packet, item, decision, version):
        call = c.execute(
            """SELECT d.attempt,d.result_ref,u.request_id FROM tasks t
            JOIN dispatch_replies d USING(book_id,task_id,result_ref) JOIN receipts u USING(book_id,task_id)
            WHERE t.book_id=? AND t.parent=? AND t.task_id=? AND t.state='done' AND d.status='accepted'
            AND u.operation='dispatch' AND u.expected=?""",
            (b, root, task, s.snapshot_id),
        ).fetchone()
        check(call, "missing_trial_round")
        c.execute(
            "INSERT INTO chapter_plan_steps VALUES(?,?,?,?,?,?)",
            (b, root, step, task, canonical(dict(scope, basis=inputs.basis)), packet),
        )
        c.execute(
            """INSERT INTO chapter_plan_outputs
            (book_id,parent,step,task_id,attempt,request_id,result_ref,response,decision,version)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                b,
                root,
                step,
                task,
                call["attempt"],
                call["request_id"],
                call["result_ref"],
                canonical(item.model_dump()),
                canonical(decision),
                version,
            ),
        )
        return call["result_ref"]

    pos = inputs.position
    g = selected.graph
    source = add(
        selected.source,
        row["task_id"],
        dict(mode="trial", version=g.version, **({"entrance": True} if inputs.entrance else {})),
        row["packet"],
        selected.proposal,
        dict(
            next="review",
            digest=selected.digest,
            records=inputs.records,
            **({"entrance": sorted(inputs.entrance)} if inputs.entrance else {}),
            graph=g.digest,
            trial=summary(selected.trial),
            requirements=pos.requirements,
            preparations=pos.preparations,
            bans=pos.bans,
        ),
        g.version,
    )
    add(
        selected.last,
        row["reviewer"],
        dict(mode="chapter", source=selected.source, proposal=source),
        row["review_packet"],
        selected.review,
        dict(next="comparison", digest=digest(selected.review.model_dump())),
        None,
    )


def _seal(c, book, row):
    disputes = json.loads(row["disputes"])
    tasks = [row["ballot"], row["reviewer"], *disputes.values()]
    result = []
    for n in filter(None, tasks):
        t = graph.current(c, book, n)
        check(t["state"] == "done" and t["outcome"] == "value", "trial_unresolved")
        result.append([n, t["result_ref"]])
    return dict(
        basis=row["basis"], packet=row["packet"], swap=row["swap"], disputes=disputes, tasks=result
    )


def chosen(c, book, writer):
    """Open the D12 decision for an actual winning W04.trial. Losers have no such row."""
    row = c.execute(
        """SELECT s.*,a.comparison,a.request_id,a.snapshot_id,u.input_sha256,t.snapshot_id AS prior
       FROM trial_selections s JOIN trial_branches v USING(book_id,parent,branch)
       JOIN chapter_plan_adoptions a USING(book_id,parent,branch,version)
       JOIN tasks t ON t.book_id=s.book_id AND t.task_id=s.parent
       JOIN receipts u ON u.book_id=a.book_id AND u.task_id=a.parent AND u.operation=a.operation
        AND u.request_id=a.request_id AND u.actual=a.snapshot_id
       WHERE s.book_id=? AND s.writer=?""",
        (book, writer),
    ).fetchone()
    check(row, "trial_not_selected")
    m = json.loads(row["manifest"])
    old = Versions(
        *c.execute(
            "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (book, row["prior"])
        ).fetchone()
    )
    proof = json.loads(row["comparison"])["approval"]
    req = Request(book, "planning", row["parent"], row["request_id"], old, proof)
    check(
        m["writer"] == writer
        and m["branch"] == row["branch"]
        and m["selection"] == row["parent"]
        and proof["decision"] == dict(_seal(c, book, row), selected=fingerprint(m))
        and req.fingerprint == row["input_sha256"],
        "changed_selection",
    )
    from novel.learning.receipts import guard_candidate

    call = m["calls"][0]
    pin = guard_candidate(c, book, writer, trial=True)
    check(pin == (call["packet"] if call["origins"]["reading"] else None), "changed_reading")
    original = c.execute(
        """SELECT w.*,u.outputs,t.kind,t.acceptance,t.state,t.result_ref,a.input_sha256
        FROM writing_candidates w JOIN receipts u USING(book_id,operation,request_id)
        JOIN tasks t ON t.book_id=w.book_id AND t.task_id=w.task_id
        JOIN task_calls a ON a.book_id=w.book_id AND a.task_id=w.task_id AND a.attempt=w.attempt
        WHERE w.book_id=? AND w.task_id=? AND u.task_id=w.task_id AND u.expected=? AND a.state='complete'""",
        (book, writer, old.snapshot_id),
    ).fetchone()
    check(
        original
        and original["mode"] == call["mode"] == original["kind"] == "trial"
        and original["acceptance"] == "W04"
        and original["state"] == "done"
        and original["result_ref"] == call["result_ref"]
        and original["input_sha256"] == call["packet"]
        and original["request_id"] == call["request"]
        and original["attempt"] == call["attempt"]
        and json.loads(original["outputs"]) == [[book, "试稿", writer, m["revision"]]]
        and json.loads(original["origins"]) == call["origins"]
        and all(
            m[k] == original[k]
            for k in ("branch", "chapter", "revision", "scene", "text_sha256", "chars")
        ),
        "changed_selection",
    )
    text = journal.selected(c, book, writer, call["result_ref"], RoundKey("W04", "trial"))
    check(handoff._hash(text) == call["content_sha256"] == m["text_sha256"], "changed_trial_text")
    if row["ballot"]:
        journal.selected(c, book, row["ballot"], proof["decision"]["tasks"][0][1], KEY)
    return m


class Decision:
    """The same P02/C08 and joint-solver fence as D12, with an additional W05 witness."""

    def __init__(self, selection, result):
        winner = selection._choose(result)
        self.selection = selection
        self.work = w = selection.work
        f = w.flow
        self.row = f.db.read(selection._row)
        self.entries = result.entries
        self.basis = result.digest
        _, releases, self.rows = w._prepare()
        self.r = r = next(x for x in releases if x.trial.permit.branch == winner.branch)
        permit = r.trial.permit
        draft = winner.report.draft
        plan, _, row, key = r._state()
        saved, call = handoff._read_call(r, draft)
        check(
            saved.result.reply.content == winner.text and saved.status == "accepted",
            "changed_trial_text",
        )
        call["disclosure"] = disclosure(draft._packet(w.writer).compiled)
        self.m = dict(
            selection=f.root,
            trial_root=r.trial.root,
            trial_plan=permit.approval,
            assignment=row["result_ref"],
            context=key,
            original=row["writer"],
            writer=row["writer"],
            chapter=plan.chapter,
            scene=1,
            last_scene=permit.stop_scene,
            branch=permit.branch,
            revision=draft.scene.revision,
            chars=receive.count(winner.text),
            text_sha256=handoff._hash(winner.text),
            prefix_end=0,
            prefix_sha256=handoff._hash(""),
            calls=[call],
        )
        audit = (
            f.db.read(lambda c: _seal(c, f.b, self.row))
            if self.row
            else dict(basis=self.basis, packet=None, swap=0, disputes={}, tasks=[])
        )
        self.audit = dict(audit, selected=fingerprint(self.m))
        step = len(f.plan._history(f.inputs)) + 1
        self.candidate = chapter.Candidate(
            permit.proposal,
            permit.review,
            permit.graph,
            chapter.trial(f.inputs),
            digest(permit.proposal.model_dump()),
            step,
            step + 1,
            permit.questions,
        )
        self.port = copy(f.plan.comparison)
        self.material = chapter.material(self.candidate, f.inputs)
        self.result = self.port.check(self.material)

    def current(self, c):
        f = self.work.flow
        if graph.head(c, f.b) != f.snap:
            return chosen(c, f.b, self.m["writer"]) == self.m
        if self.row:
            check(
                self.row == self.selection._row(c)
                and self.row["basis"] == self.basis
                and self.audit == dict(_seal(c, f.b, self.row), selected=fingerprint(self.m)),
                "changed_ballot",
            )
            request = Request(
                f.b,
                "planning",
                self.row["ballot"],
                f"盲选{self.row['ballot']}",
                f.snap,
                dict(basis=self.basis),
            )
            self.work.gateway.approval.require_packet(
                request, self.m["chapter"], self.row["packet"], connection=c
            )
        return all(x.report.fence(c) for x in self.entries)

    def save(self, c, current, inputs, selected, req, comparison):
        f = self.work.flow
        m = self.m
        projection._plan(c, current, inputs, self.r.trial.permit, m["trial_root"])
        if self.row is None:
            c.execute(
                "INSERT INTO trial_selections(book_id,parent,basis,swap) VALUES(?,?,?,0)",
                (*f.key, self.basis),
            )
        updated = c.execute(
            """UPDATE trial_selections SET branch=?,writer=?,manifest=?
                WHERE book_id=? AND parent=? AND writer IS NULL AND basis=?""",
            (m["branch"], m["writer"], canonical(m), *f.key, self.basis),
        )
        check(updated.rowcount == 1, "trial_changed")
        _archive(c, inputs, selected)
        for row in self.rows:
            root = row["root"]
            graph.claim(c, f.b, root, f.s.runtime.clock.utc_now())
            graph.report(c, f.b, root, fingerprint([row["approval"], self.basis]))
            graph.approve(c, f.b, root)
            graph.seal(c, f.b, (root,))
        return chapter.ledger.adopt(
            c, current, inputs, selected, req, comparison, trial_branch=m["branch"]
        )

    def choose(self, c, ref):
        check(ref.local_id == self.m["chapter"], "wrong_chapter")


def restore(c, release, m):
    """Read-only inspection of the chosen disclosure at its original planning snapshot."""
    from novel.writing.release.projection import Assignment, _render
    from novel.writing.scenes import Segment, expected_size, visible

    b = release.book
    original = chosen(c, b, m["writer"])
    p = chapter.results(c, release.snapshot)
    check(
        all(m.get(k) == v for k, v in original.items())
        and m.get("plan", p.receipt) == p.receipt
        and p.branch == m["branch"]
        and release.scene == 1
        and m["chapter"] == p.chapter
        and release.snapshot == graph.head(c, b),
        "changed_selection",
    )
    release._permit(c, p)
    root = m["trial_root"]
    prior = graph.current(c, b, root)
    check(
        prior["state"] == "done"
        and prior["sealed"]
        and prior["kind"] == "prepare"
        and prior["acceptance"] == "P08",
        "missing_trial_history",
    )
    old = Versions(
        *c.execute(
            "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?",
            (b, prior["snapshot_id"]),
        ).fetchone()
    )
    row = release._latest(c, root)
    check(
        row
        and row["writer"] == m["writer"]
        and row["result_ref"] == row["chosen"] == m["assignment"]
        and row["state"] == "done"
        and release._status(row) == "W04",
        "changed_history",
    )
    proof = c.execute(
        """SELECT w.approval,v.digest FROM trial_writes w JOIN trial_branches v USING(book_id,parent,branch)
       WHERE w.book_id=? AND w.root=? AND w.branch=? AND w.parent=? AND v.version=?""",
        (b, root, p.branch, m["selection"], p.version),
    ).fetchone()
    check(proof and proof["approval"] == m["trial_plan"], "changed_selection")
    first = replace(p, task=root, receipt=proof["approval"], digest=proof["digest"], permit=None)
    scenes = p.proposal.场次与候选材料编号
    scene = scenes[0]
    unit = None
    if len(scenes) > 1:
        last = m["last_scene"]
        lo = hi = max(1, expected_size(p) * last // len(scenes))
        unit = Segment(root, root, 1, last, 1, first.receipt, lo, hi, ())
        scene = visible.group(first, unit)
    view = _render(
        c,
        release.store,
        old,
        first,
        scene,
        root,
        root,
        moment=release.moment,
        segment=unit,
        trial=True,
        **release.context,
    )
    key = digest(
        [
            1,
            release.moment,
            release.context,
            asdict(old),
            first.receipt,
            None,
            [asdict(release.receivers[r]) for r in ("P08", "W01", "W04")],
            [x.text for x in (*view.blocks, *view.writer_blocks)],
            view.limits,
            view.basis,
        ]
    )
    assignment = journal.selected(c, b, row["task_id"], row["result_ref"], RoundKey("P08", "trial"))
    check(
        key == row["context"] == m["context"]
        and view.accept(Assignment.model_validate_json(assignment)),
        "changed_projection",
    )
    req = replace(release._writer_request(first, row), expected=old)
    release.gateway.approval.require_packet(
        req,
        p.chapter,
        m["calls"][0]["packet"],
        connection=c,
        history=tuple(x.reason for x in release.history),
        review_request=f"审直写{row['reviewer']}",
    )
    ballot = c.execute(
        "SELECT ballot,packet,basis FROM trial_selections WHERE book_id=? AND writer=?",
        (b, m["writer"]),
    ).fetchone()
    if ballot["ballot"]:
        task = ballot["ballot"]
        request = Request(b, "planning", task, f"盲选{task}", old, dict(basis=ballot["basis"]))
        release.gateway.approval.require_packet(
            request, m["chapter"], ballot["packet"], connection=c, history=()
        )
    return p, view, row, key


def prefix(c, book, manifest):
    """Validate an immutable first trial call in a whole candidate or its first scene."""
    calls = manifest["calls"]
    first = calls[0]
    original = chosen(c, book, first["task"])
    signed_call = original["calls"][0]
    link = c.execute(
        """SELECT u.receipt_id FROM chapter_plan_adoptions a
        JOIN receipts u USING(book_id,operation,request_id)
        WHERE a.book_id=? AND a.parent=? AND a.branch=? AND a.chapter=? AND a.snapshot_id=u.actual""",
        (book, original["selection"], manifest["branch"], manifest["chapter"]),
    ).fetchone()
    if "assembly" in manifest:
        # A local repair has a separate signed V04 receipt. Retain the original
        # assignment, author and exact first disclosure in every revision.
        check(len(calls) > 1 and manifest["writer"] != original["writer"], "changed_selection")
        mutable = {"writer", "revision", "chars", "text_sha256", "calls"}
        original = {k: v for k, v in original.items() if k not in mutable}
    check(
        link
        and str(link[0]) == manifest["plan"]
        and signed_call == first
        and all(call["mode"] != "trial" for call in calls[1:])
        and (
            ("segments" in manifest and "selection" not in manifest and len(calls) > 1)
            or all(manifest.get(k) == v for k, v in original.items())
        ),
        "changed_selection",
    )
