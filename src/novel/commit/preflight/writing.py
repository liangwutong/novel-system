"""E08. Check physical writer calls against their original exposure histories in one transaction."""

import json
from dataclasses import asdict

from novel.core.material import Domain, Source
from novel.core.material.model import check
from novel.gateway.dispatch import journal
from novel.prompts import RoundKey
from novel.storage.sqlite import sources
from novel.verify.revise import assembly, rebuild_history
from novel.verify.titles.ledger import before_correction
from novel.workflow.lease import _call
from novel.writing.draft import handoff, retry


def _prefix(c, release, call, entry, manifest):
    # The first failed reply has no selected T12 row. D14 signed its cut and retry instead.
    row = journal._slot(c, release.db.identity.subject, journal._identity(call), call.result_ref)
    check(
        entry["status"] in retry.CONTENT_FAILURES
        and row["status"] == entry["status"]
        and call.state in ("complete", "fragment")
        and json.loads(row["metadata"])["key"] == asdict(RoundKey("W04")),
        "wrong_initial_reply",
    )
    n = manifest["prefix_end"]
    if n:
        src = Source(
            Domain.CANDIDATE, call.book_id, call.task_id, entry["revision"], manifest["branch"]
        )
        retained = sources.load(c, release.store, src, branch=src.branch)
        check(
            entry["status"] == "truncated"
            and row["content"]
            and len(row["content"]) >= n
            and retained.text.sha256
            == manifest["prefix_sha256"]
            == handoff._hash(row["content"][:n]),
            "changed_prefix",
        )
    return bool(n)


def _grouped(c, release, candidate, parts):
    """Only active groups contributed text. Replaced groups still count as disclosures."""
    from novel.verify import coverage, extract
    from novel.writing.release import Assignment, Release
    from novel.writing.scenes import ledger

    snapshot = release.snapshot
    if parts is None:
        signed = extract.results(c, release.store, snapshot, candidate.parent)
        check(signed.candidate == candidate, "changed_writer_chain")
        parts = coverage.groups(c, release.store, snapshot, candidate)
    else:
        # Preflight reuses the groups read for this very candidate in the same transaction.
        from novel.workflow import graph

        check(
            graph.current(c, release.book, candidate.extract_task)["state"] == "done",
            "uncommitted_extract",
        )
        check(
            parts
            and all(g.unit.root == candidate.parent for g in parts)
            and [g.part.digest for g in parts] == candidate.manifest["segments"]
            and [call for g in parts for call in g.part.candidate.manifest["calls"]]
            == [x for x in candidate.manifest["calls"] if "repair_scene" not in x],
            "changed_scene_history",
        )
    if candidate.branch == "rebuild":
        check(release.history == rebuild_history(c, snapshot), "wrong_rebuild_history")
    prior = tuple(b.reason for b in release.history)
    reviews = {}
    contexts = release.context.get("contexts", {})
    check(
        not release.segment
        and not release.trial
        and isinstance(contexts, dict)
        and set(release.context) <= {"contexts"},
        "wrong_scene_context",
    )
    for part in parts:
        unit = part.unit
        m = part.part.candidate.manifest
        settings = contexts.get(unit.first, {})
        check(
            isinstance(settings, dict)
            and set(settings) <= {"speaker", "listener", "occasion", "term"},
            "wrong_scene_context",
        )
        # D13 replays visibility, listener, role configuration, the live permit and P08.
        scene = Release(
            release.gateway,
            release.store,
            release.receivers,
            snapshot,
            segment=unit,
            scene=unit.first,
            moment=part.moment,
            seam_authority=release.seam_authority if unit.first == 1 else None,
            history=release.history if unit.first == 1 else (),
            **settings,
        )
        if "selection" in m:
            from novel.writing.select.evidence import restore

            check(unit.first == 1 and unit.last == m["last_scene"], "wrong_trial_range")
            plan, view, row, key = restore(c, scene, m)
        else:
            plan, view, row, key = scene._read(c, completed=unit.parent)
        check(
            row
            and scene._status(row) == "W04"
            and key == m["context"]
            and row["result_ref"] == m["assignment"]
            and row["writer"] == m["original"]
            and view.viewpoint == part.viewpoint
            and not plan.pending
            and m["calls"][0]["task"] == m["original"]
            and m["calls"][-1]["task"] == m["writer"],
            "changed_history",
        )
        answer = journal.selected(
            c,
            release.book,
            row["task_id"],
            row["result_ref"],
            RoundKey("P08", "trial" if "selection" in m else "main"),
        )
        check(view.accept(Assignment.model_validate_json(answer)), "assignment_out_of_scope")
        reviews[m["original"]] = f"审直写{row['reviewer']}"
    last = parts[-1]
    history = ledger.history(c, snapshot, last.unit)
    timeline = (
        prior
        + tuple(b.reason for b in history)
        + tuple(x["packet"] for x in last.part.candidate.manifest["calls"])
    )
    drafts = [part.part.candidate.manifest for part in parts]
    changes = assembly.changes(c, release, candidate)
    # A discarded blind trial remains a disclosure but never joins the text.
    timeline += _amendments(c, snapshot, changes)
    if changes:
        repairs = [
            json.loads(x[0])
            for x in c.execute(
                f"""SELECT manifest FROM {handoff.ACTIVE} WHERE book_id=? AND parent=?
               AND snapshot_id=? AND json_extract(manifest,'$.repair') IS NOT NULL
               ORDER BY revision""",
                (release.book, candidate.parent, snapshot.snapshot_id),
            )
        ]
        if repairs:
            check(repairs[-1] == candidate.manifest, "changed_writer_chain")
        drafts.extend(repairs)
    return drafts, timeline, reviews


def _ordinary(c, release, candidate):
    from novel.writing.draft.handoff import ACTIVE

    book, snapshot, chapter = release.book, release.snapshot, candidate.chapter
    plan, _, step, _ = release.restore(c, candidate.parent)
    check(
        plan.branch == candidate.branch and plan.chapter == chapter,
        "wrong_writer_plan",
    )
    previous = release.history
    if candidate.branch == "rebuild":
        check(previous == rebuild_history(c, snapshot), "wrong_rebuild_history")
    drafts = [
        json.loads(x[0])
        for x in c.execute(
            f"""SELECT manifest FROM {ACTIVE} WHERE book_id=? AND parent=? AND snapshot_id=?
           ORDER BY revision""",
            (book, candidate.parent, snapshot.snapshot_id),
        )
    ]
    check(
        drafts and drafts[-1] == candidate.manifest and drafts[-1]["writer"] == candidate.writer,
        "changed_writer_chain",
    )
    changes = assembly.changes(c, release, candidate)
    # A refused V04 is part of the next W01's disclosure history but never part of the output.
    prior = tuple(x.reason for x in previous)
    if (
        plan.pending
        or c.execute(
            "SELECT 1 FROM question_batches WHERE book_id=? AND writer=?",
            (book, step["writer"]),
        ).fetchone()
    ):
        from novel.writing.resolution import committed

        decision = committed(c, release, plan, step, drafts[0]["calls"][0]["packet"])
        if decision and prior[-1:] != (decision,):
            prior += (decision,)
    timeline = (
        prior + tuple(x["packet"] for x in drafts[0]["calls"]) + _amendments(c, snapshot, changes)
    )
    return drafts, timeline, {}


def _amendments(c, snapshot, changes):
    if not changes:
        return ()
    packets = [(b.source.local_id, b.reason) for b in changes]
    rows = before_correction(c, snapshot, packets[-1][0])
    return tuple(
        pin for _, pin in sorted(packets + [(r["task_id"], r["input_sha256"]) for r in rows])
    )


def _physical(c, book, chapter, original):
    """Count every actual disclosure except a distinct, unselected J07 trial."""
    return c.execute(
        """SELECT a.*,t.acceptance,t.kind,t.snapshot_id,t.revision,t.state AS task_state,t.outcome
        FROM task_calls a JOIN tasks t USING(book_id,task_id)
        LEFT JOIN question_batches q ON q.book_id=a.book_id AND q.decision_task=a.task_id
        WHERE a.book_id=? AND t.chapter=? AND (t.acceptance IN ('W03','W04','V04')
          OR (t.acceptance='writer' AND a.task_id<coalesce((
              SELECT max(p.writer) FROM candidate_repairs p WHERE p.book_id=t.book_id
                AND p.chapter=t.chapter),?)))
          AND a.state!='rejected'
          AND NOT (t.kind='trial' AND t.acceptance='W04' AND EXISTS (
            SELECT 1 FROM release_steps s JOIN trial_writes w
              ON w.book_id=s.book_id AND w.root=s.parent
            JOIN trial_selections v ON v.book_id=w.book_id AND v.parent=w.parent
            WHERE s.book_id=t.book_id AND s.writer=t.task_id
              AND v.writer=? AND v.writer!=s.writer AND v.branch!=w.branch
          ))
        ORDER BY coalesce(q.writer,a.task_id),q.writer IS NULL,a.attempt""",
        (book, chapter, original, original),
    ).fetchall()


def verify(c, release, candidate, *, groups=None) -> tuple[str, ...]:
    """candidate is the active handoff read by review in this same book transaction."""
    book, snapshot, chapter = release.book, release.snapshot, candidate.chapter
    from novel.verify import reading

    check(reading.fence(c, release.store, snapshot, candidate), "pending_reading")
    grouped = "segments" in candidate.manifest
    if grouped:
        drafts, timeline, reviews = _grouped(c, release, candidate, groups)
    else:
        check(not groups, "changed_scene_history")
        drafts, timeline, reviews = _ordinary(c, release, candidate)
    calls = candidate.manifest["calls"]
    accepted = {m["writer"]: m for m in drafts}
    check(
        [x["task"] for x in calls if x["status"] == "accepted"] == list(accepted),
        "wrong_writer_order",
    )
    # V05 calls before a W04 or V04 count in that writer’s approvals. The final
    # heading follows the last correction and is checked separately by E06.
    physical = _physical(c, book, chapter, drafts[0]["original"])
    check(tuple(x["input_sha256"] for x in physical) == timeline, "changed_disclosure_history")
    actual = {row["task_id"]: (i, row) for i, row in enumerate(physical)}
    result = []
    for seq, entry in enumerate(calls):
        task = entry["task"]
        check(task in actual, "missing_writer_attempt")
        i, row = actual[task]
        call = _call(row)
        revision = "repair_scene" in entry if grouped else seq >= len(drafts[0]["calls"])
        key = "V04" if revision else "W04"
        expected_snapshot = snapshot.snapshot_id
        if not seq and drafts[0].get("selection"):
            # The winning trial ran on the frozen parent of the selected plan.
            expected_snapshot = c.execute(
                "SELECT snapshot_id FROM tasks WHERE book_id=? AND task_id=?",
                (book, drafts[0]["selection"]),
            ).fetchone()[0]
        check(
            row["snapshot_id"] == expected_snapshot
            and row["acceptance"] == key
            and row["task_state"] == "done"
            and row["revision"] == entry["revision"]
            and call.attempt == entry["attempt"]
            and call.call_id == entry["call_id"]
            and call.result_ref == entry["result_ref"]
            and call.input_sha256 == entry["packet"],
            "changed_writer_call",
        )
        if row["kind"] == "trial" or entry["mode"] == "trial":
            from novel.writing.select.evidence import chosen

            check(
                not seq
                and key == "W04"
                and row["kind"] == "trial"
                and entry["mode"] == "trial"
                and drafts[0].get("selection")
                and drafts[0]["writer"] == task
                and chosen(c, book, task)["calls"] == [entry],
                "unselected_trial",
            )
        # restore already checked the first W04 against the exact P08 and W01 receipt.
        if seq or grouped:
            release.gateway.approval.require_packet(
                call,
                chapter,
                call.input_sha256,
                connection=c,
                history=timeline[:i],
                review_request=reviews.get(task),
            )
        if entry["status"] == "accepted":
            m = accepted[task]
            check(
                (
                    m["calls"][-1] == entry
                    if grouped and not revision
                    else m["calls"] == calls[: seq + 1]
                )
                and row["outcome"] == "value",
                "changed_writer_chain",
            )
            body = journal.selected(c, book, task, call.result_ref, RoundKey(key, entry["mode"]))
            if grouped and revision:
                m = dict(m, scene=entry["repair_scene"])
            handoff._selected(c, book, m, body)
        else:
            initial = next((m for m in drafts if m["original"] == task), None)
            check(
                (grouped or seq == 0) and initial and row["outcome"] == "empty",
                "wrong_initial_reply",
            )
            if not _prefix(c, release, call, entry, initial):
                continue
        result.append(call.input_sha256)
    return tuple(result)
