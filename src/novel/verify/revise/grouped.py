"""Recover one approved writing unit from a signed chapter, without reissuing W04."""

from novel.core.material.model import check
from novel.verify.coverage import groups
from novel.writing import receive
from novel.writing.release import Assignment, Release
from novel.writing.scenes import ledger

from . import writer


def restore(c, root, doc, anchor):
    """The target must belong to one disclosure scope, even when both narrators are alike."""
    parts = groups(c, root.store, root.snapshot, doc)
    doc.version.verify(anchor)
    matches = [
        part
        for part in parts
        if part.first <= anchor.spans[0].paragraph <= anchor.spans[-1].paragraph <= part.last
    ]
    check(len(matches) == 1, "revision_requires_scene_rebuild")
    part = matches[0]
    unit = part.unit
    manifest = part.part.candidate.manifest
    check("selection" not in manifest, "revision_requires_scene_rebuild")
    scene = Release(
        root.gateway,
        root.store,
        root.receivers,
        root.snapshot,
        segment=unit,
        scene=unit.first,
        moment=part.moment,
        profiles=root.profiles,
        seam_authority=root.seam_authority if unit.first == 1 else None,
        **root.context.get("contexts", {}).get(unit.first, {}),
    )
    plan, view, row, key = scene._read(c, completed=unit.parent)
    check(
        row
        and scene._status(row) == "W04"
        and key == manifest["context"]
        and row["result_ref"] == manifest["assignment"]
        and row["writer"] == manifest["original"]
        and view.viewpoint == part.viewpoint
        and not plan.pending,
        "changed_scene_history",
    )
    call = manifest["calls"][0]
    check(call["task"] == row["writer"], "changed_scene_history")
    prior = root.history + ledger.history(c, root.snapshot, unit)
    scene.gateway.approval.require_packet(
        scene._writer_request(plan, row),
        doc.chapter,
        call["packet"],
        history=tuple(x.reason for x in prior),
        connection=c,
        review_request=f"审直写{row['reviewer']}",
    )
    public = Assignment.model_validate_json(row["response"])
    check(view.accept(public), "assignment_out_of_scope")
    scope = receive.Scene(
        plan.chapter,
        unit.first,
        call["revision"],
        view.minimum,
        view.maximum,
        view.start,
        view.stop,
        public.给主笔的任务,
        view.freedom,
    )
    # W01 must see all actual disclosures, including later and superseded units.
    # Only the original unit's assignment and bounded seams can reach V04.
    sent = root.history + ledger.history(c, root.snapshot, unit, before=doc.writer)
    original = writer._Selected(scope, view, root.snapshot, plan.branch, call, part, sent)
    return view, original


def recover(c, release, candidate):
    if "segments" in candidate.manifest:
        return groups(c, release.store, release.snapshot, candidate)
    return release.restore(c, candidate.parent)
