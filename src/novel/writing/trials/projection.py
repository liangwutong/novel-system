"""J07. Rebind one trial to its P08 root without issuing a chapter adoption."""

from dataclasses import replace

from novel.core.material.model import check
from novel.gateway.dispatch import journal
from novel.planning import actions, chapter, expand
from novel.planning.chapter import questions
from novel.planning.expand.protocol import KEY as EXPAND
from novel.planning.expand.protocol import Existing
from novel.planning.trial import protocol
from novel.workflow import graph
from novel.writing.release.projection import _render
from novel.writing.scenes import Segment, expected_size, ranges, visible


def _plan(c, snapshot, inputs, permit, root):
    b = snapshot.book_id
    pos = inputs.position
    row = c.execute(
        """SELECT r.task_id,r.reviewer,v.digest,v.version
           FROM trial_writes w JOIN trial_rounds r USING(book_id,parent)
           JOIN trial_branches v USING(book_id,parent,branch)
           WHERE w.book_id=? AND w.parent=? AND w.root=? AND w.branch=?
           AND w.approval=? AND v.alias=? AND r.status='ready'""",
        (b, inputs.parent, root, permit.branch, permit.approval, permit.alias),
    ).fetchone()
    check(row and inputs.snapshot == snapshot, "trial_not_approved")
    stage = graph.current(c, b, root)
    check(
        stage["parent"] is None
        and stage["kind"] == "prepare"
        and stage["acceptance"] == "P08"
        and stage["chapter"] == pos.chapter == graph.next_chapter(c, b)
        and stage["snapshot_id"] == snapshot.snapshot_id
        and graph.valid(c, stage),
        "wrong_trial_root",
    )
    pair = expand.results(c, snapshot, row["task_id"])
    check(
        isinstance(pair, expand.Pair)
        and any(
            spec.name == permit.alias
            and spec.digest == row["digest"]
            and spec.proposal == permit.proposal
            for spec in pair.branches
        ),
        "changed_trial",
    )
    opening = graph.current(c, b, row["task_id"])
    raw = journal.selected(c, b, row["task_id"], opening["result_ref"], EXPAND)
    stop = Existing.model_validate_json(raw).共同停点
    check(
        permit.stop_scene == protocol.stop_scene(permit.proposal.场次与候选材料编号, stop),
        "changed_trial",
    )
    reviewer = graph.current(c, b, row["reviewer"])
    check(reviewer["state"] == "done", "trial_review_incomplete")
    raw = journal.selected(c, b, row["reviewer"], reviewer["result_ref"], protocol.KEY)
    verdicts = protocol.Pair.model_validate_json(raw)
    g = actions.load(c, snapshot, row["version"])
    qs = questions.read(c, b, g.version)
    check(
        g.version == permit.graph.version
        and g.digest == permit.graph.digest
        and qs == permit.questions
        and any(t.分支别号 == permit.alias and t.核验结果 == permit.review for t in verdicts.条目),
        "trial_evidence_changed",
    )
    return chapter.Adopted(
        g,
        permit.proposal,
        permit.review,
        row["digest"],
        qs,
        root,
        pos.chapter,
        pos.start_receipt,
        permit.approval,
        None,
        pos,
        permit.branch,
        inputs.records,
        entrance=tuple(sorted(inputs.entrance)),
    )


def project(c, store, snapshot, inputs, permit, root, task, moment, context):
    """Run D13 visibility checks against the current child and retain the root for writing."""
    check(set(context) <= {"speaker", "listener", "occasion", "term"}, "wrong_trial_context")
    p = _plan(c, snapshot, inputs, permit, root)
    parts = p.proposal.场次与候选材料编号
    n = len(parts)
    last = permit.stop_scene
    check(ranges(p, (moment,) * n, {}, last)[0] == (1, last), "unequal_trial_range")
    segment = None
    scene = parts[0]
    if n > 1:
        lo = hi = max(1, expected_size(p) * last // n)
        segment = Segment(root, root, 1, last, 1, p.receipt, lo, hi, ())
        scene = visible.group(p, segment)
    view = _render(
        c,
        store,
        snapshot,
        replace(p, task=task),
        scene,
        root,
        None,
        moment=moment,
        segment=segment,
        trial=True,
        **context,
    )
    return p, view
