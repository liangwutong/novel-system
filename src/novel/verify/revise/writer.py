"""E05. Recreate prior W04 disclosures for W01, then send a separate V04 replacement."""

from dataclasses import asdict, dataclass, replace
from datetime import timedelta

from novel.core.material import RecordRef, Versions
from novel.core.material.model import check
from novel.gateway.budget import Wait
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing import receive
from novel.writing.draft import retry
from novel.writing.release.projection import Assignment, Projection


@dataclass(frozen=True, slots=True, repr=False)
class _Selected:
    """A checked public assignment and its old disclosure, never a dispatchable W04."""

    scene: receive.Scene
    job: Projection
    snapshot: Versions
    branch: str
    call: dict
    group: object = None
    disclosures: tuple = ()


def selected(release, plan, view, row, candidate):
    """Called after Release.restore and the same candidate's E03 and E04 checks."""
    first = candidate.manifest["calls"][0]
    check(
        release.trial is None
        and plan.task == candidate.parent
        and plan.branch == candidate.branch
        and not plan.pending
        and plan.trial_end == len(plan.proposal.场次与候选材料编号)
        and first["task"] == row["writer"] == candidate.manifest["original"]
        and first["mode"] == "trial"
        and first["viewpoint"] == view.viewpoint
        and first["moment"] == release.moment,
        "wrong_revision_source",
    )
    public = Assignment.model_validate_json(row["response"])
    check(view.accept(public), "assignment_out_of_scope")
    scope = receive.Scene(
        plan.chapter,
        release.scene,
        first["revision"],
        view.minimum,
        view.maximum,
        view.start,
        view.stop,
        public.给主笔的任务,
        view.freedom,
    )
    return _Selected(scope, view, release.snapshot, plan.branch, first)


def history(release, original, candidate) -> tuple[Block, ...]:
    """Use physical W04 calls only, even if candidate also contains later V04 calls."""
    if isinstance(original, _Selected):
        first = original.call
        if original.group is not None:
            check(
                first in candidate.manifest["calls"] and original.disclosures, "changed_writer_call"
            )
            return original.disclosures
        check(
            original.snapshot == release.snapshot
            and original.branch == candidate.branch
            and first == candidate.manifest["calls"][0],
            "changed_writer_call",
        )
        prior = Block(
            "既发材料",
            first["disclosure"],
            RecordRef(release.book, "首稿实发", first["task"], first["revision"]),
            scope="private",
            reason=first["packet"],
        )
        return (*release.history, prior)
    req = original.job.request
    check(
        original.scene.key == RoundKey("W04")
        and req.expected == release.snapshot
        and candidate.branch == req.branch
        and candidate.chapter == original.scene.chapter,
        "wrong_revision_source",
    )
    drafts = [original]
    more = release.db.read(lambda c: retry.lookup(c, release.book, req.task_id))
    if more:
        plan, view, _, _ = release.db.read(lambda c: release.restore(c, candidate.parent))
        extra, _ = retry.replacement(release, plan, view, original, more)
        drafts.append(extra)

    prior = list(release.history)
    calls = candidate.manifest["calls"]
    check(len(calls) >= len(drafts), "missing_writer_call")
    for current, entry in zip(drafts, calls[: len(drafts)], strict=True):
        job = current.job
        task = job.request.task_id
        call = release.service.latest(task)
        check(
            call
            and call.state in ("complete", "fragment")
            and task == entry["task"]
            and call.call_id == entry["call_id"]
            and current.scene.revision == entry["revision"]
            and call.attempt == entry["attempt"] == job.attempt
            and call.result_ref == entry["result_ref"]
            and current.fingerprint == entry["packet"] == call.input_sha256,
            "changed_writer_call",
        )
        compiled = current._packet(release.writing).compiled
        release.gateway.approval.require_packet(
            job.request, job.chapter, current.fingerprint, history=tuple(b.reason for b in prior)
        )
        if current is original:
            prior = list(retry.after_decision(release))
        prior.append(
            Block(
                "既发材料",
                retry.prior_text(compiled),
                RecordRef(release.book, "首稿实发", task, current.scene.revision),
                scope="private",
                reason=current.fingerprint,
            )
        )
    return tuple(prior)


def chronological(release, prior, changes, before):
    """Rebuild W01's record without adding later chapter titles to the initial W04."""
    from novel.verify import titles
    from novel.verify.titles.ledger import before_correction

    rule = release.chapter_title_rule
    if rule is None or rule.mode != "拟题":
        return prior + changes
    snap = release.snapshot
    rows = release.db.read(lambda c: before_correction(c, snap, before))
    if not rows:
        return prior + changes
    api = titles.Titles(release.gateway, release.receivers, profiles=release.profiles)
    # One scope may include several rejected drafts before a safe heading.
    seen = set()
    events = [(b.source.local_id, b) for b in changes] + [(r["task_id"], r) for r in rows]
    for _, event in sorted(events):
        if isinstance(event, Block):
            prior += (event,)
        elif event["scope"] not in seen:
            session = api.before_lock(snap, event["candidate"], replace(rule, history=prior))
            check(session.scope == event["scope"], "stale_title_history")
            seen.add(session.scope)
            prior = session.sent()
    return prior


def disclosures(release, candidate) -> tuple[Block, ...]:
    """Rebuild W01's private history before V05, including superseded scenes and refused repairs."""
    from . import assembly

    if "segments" in candidate.manifest:
        from novel.verify.coverage import groups
        from novel.writing.scenes import ledger

        def read(c):
            last = groups(c, release.store, release.snapshot, candidate)[-1]
            sent = ledger.history(c, release.snapshot, last.unit, before=candidate.writer)
            return release.history + sent

        prior = release.db.read(read)
    else:
        plan, view, row, _ = release.db.read(lambda c: release.restore(c, candidate.parent))
        if "selection" in candidate.manifest:
            original = selected(release, plan, view, row, candidate)
        else:
            original = release._draft(plan, view, row, received=candidate.manifest["calls"][0])
        prior = history(release, original, candidate)
    # Preserve retired trials but replay the exact history from before this draft’s F04.
    # Later refused patches belong to the next repair, not the approved original heading.
    changes = release.db.read(
        lambda c: assembly.changes(c, release, candidate, completed_only=True)
    )
    return chronological(release, prior, changes, candidate.writer)


@dataclass(frozen=True, slots=True, repr=False)
class _Replacement(receive.Scene):
    @property
    def key(self):
        return RoundKey("V04")


def prepare(release, request, original, *, revision, blocks, step=1) -> receive.Draft:
    """A revision can be frozen before the write task is registered. Only submit may run it."""
    source = original.job
    if isinstance(original, _Selected):
        expected, branch, task = original.snapshot, original.branch, original.call["task"]
        receiver, reviewer = release.receivers["W04"], release.receivers["W01"]
        cutoff, moment = expected.last_chapter, original.call["moment"]
    else:
        check(source.schema.key == RoundKey("W04"), "wrong_revision_source")
        req = source.request
        expected, branch, task = req.expected, req.branch, req.task_id
        receiver, reviewer = source.receiver, source.reviewer
        cutoff, moment = source.cutoff, source.moment
    check(
        request.expected == expected == release.snapshot
        and request.branch == branch
        and request.task_id != task
        and revision > original.scene.revision,
        "wrong_revision_source",
    )
    blocks = tuple(blocks)
    check(
        len(blocks) == 7
        and {b.slot for b in blocks[:4]} == {"视角", "修改范围", "问题", "通过条件"}
        and tuple(b.slot for b in blocks[4:]) == ("接缝", "待换原文或原意", "接缝")
        and all(b.scope in ("visible", "draft") for b in blocks),
        "revision_materials",
    )
    controls = {b.slot: b.text for b in blocks[:4]}
    scene = _Replacement(
        original.scene.chapter,
        original.scene.number,
        revision,
        original.scene.minimum,
        original.scene.maximum,
        "左接缝后",
        "右接缝前",
        controls["通过条件"],
        controls["修改范围"],
    )
    bound = replace(request, payload={"source": request.fingerprint, "draft": asdict(scene)})
    profile = release.profiles.get(scene.key)
    gateway = release.writing
    route = gateway.route_for(scene.key, profile)
    if isinstance(original, _Selected):
        check(route.model == original.call["model"], "writer_changed")
    else:
        check(route == source.schema.route, "writer_changed")
    last = release.service.latest(request.task_id)
    job = Job(
        bound,
        ReplySchema(scene.key, route=route),
        blocks,
        replace(receiver, role="V04"),
        "writer",
        source.viewpoint,
        cutoff,
        moment,
        reviewer=reviewer,
        stream=True,
        chapter=scene.chapter,
        scene=scene.number,
        step=step,
        attempt=last.attempt + int(last.state == "rejected") if last else 1,
        profile=profile,
    )
    packet = gateway.prepare(job)
    check(packet.compiled.manifest == blocks, "revision_materials")
    return receive.Draft(scene, job, packet.frozen.fingerprint)


def review(release, request, draft, *, limits, basis, history):
    """Private constraints and preceding disclosures belong exclusively to the reviewer."""
    check(
        draft.scene.key == RoundKey("V04") and request.branch == draft.job.request.branch,
        "wrong_revision_target",
    )
    origin = RecordRef(release.book, "修订单", draft.job.request.task_id, draft.scene.revision)
    result = release.gateway.approval.prepare(
        release.gateway,
        request,
        (draft.job,),
        limits=Block("限制", limits, origin, scope="private"),
        basis=Block("私有依据", basis, origin, scope="private"),
        history=tuple(history),
        profile=release.profiles.get(RoundKey("W01")),
    )
    check(result.job.review_items[0][1].frozen.fingerprint == draft.fingerprint, "changed_draft")
    return result


def submit(release, draft, claim):
    """T12 records only the replacement. The owner of the edit must splice and reverify it."""
    service = release.service
    req = draft.job.request

    def validate(c):
        check(
            draft.scene.key == RoundKey("V04")
            and graph.current(c, release.book, req.task_id)["acceptance"] == "V04"
            and not receive._task(c, req, draft.scene),
            "wrong_revision_target",
        )

    release.db.read(validate)
    lease = claim(req.task_id)
    try:
        with service.heartbeat(lease):
            return draft.submit(release.writing, lease)
    except Wait as wait:
        until = service.runtime.clock.utc_now() + timedelta(seconds=wait.seconds)
        service.wait(lease, str(wait), until)
        raise
