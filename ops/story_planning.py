"""Plan through one requested boundary of the D06 ROAD long serial. Never draft here."""

from dataclasses import replace

from novel.bootstrap.database import book_database
from novel.bootstrap.flash import require
from novel.bootstrap.material import book_store
from novel.core.material import Citation, RecordRef
from novel.gateway.dispatch.authority import Authority
from novel.planning import book, chapter, volume
from novel.planning.comparison import Comparison
from novel.prompts import RoundKey
from novel.prompts.routes import archived
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from . import story_baseline as baseline
from . import story_titles
from .plan_study import PlanStudy
from .story_comparison import for_book
from .story_gateway import assemble, check_holds, standard_roles
from .story_intake import ClosingStopped, closing_hold, start

_MODES = {"D09": ("P01", "book"), "D10": ("P03", "volume"), "D12": ("P07", "chapter")}
PLAN_STAGES = tuple(_MODES)
_STAGES = ("D06", *PLAN_STAGES)
# The pre-draft path carries the same submitted commission and its adopted plans.
_ROUNDS = {
    "book": ("P01", "开书记忆", "全书轮"),
    "volume": ("P03", "全书计划", "卷方案轮"),
    "closing": ("F03", "分卷计划", "收束轮"),
    "chapter": ("P07", "分卷计划", "章方案轮"),
}


def _authority(head, source, pin, *, study_role=None, reader=None):
    extra = {}
    if study_role:
        require((head.plan, study_role) in ((0, "P01"), (1, "P03")), "wrong_study_stage")
        _, basis, proposal = _ROUNDS["volume" if head.plan else "book"]
        extra = {
            "L04": ("planning", ("L04",), (proposal,), True),
            "W01": ("review", ("W01",), ("学习审核", proposal), False),
            "alternate": ("planning", (study_role, "W01"), (basis, "学习分流"), True),
            "wa": ("review", ("W01",), ("审件", proposal), False),
            "decision": ("planning", ("P09",), ("规划比较", "开书记忆", basis), True),
        }

    def lookup(req, block, who, purpose):
        level, _, task = req.request_id.partition("_")
        snapshot = req.expected
        if (
            task != str(req.task_id)
            or req.run_id != "planning"
            or not req.parent
            or req.branch is not None
            or snapshot != head
            or snapshot.last_chapter
            or who != replace(baseline.RECEIVER, role=who.role)
        ):
            return None
        ref = block.source
        scope = req.payload.get("scope", {})
        if level in extra:
            use, roles, kinds, cite = extra[level]
            if purpose != use or who.role not in roles:
                return None
        elif level in _ROUNDS and purpose == "planning":
            author, base, draft = _ROUNDS[level]
            if who.role != ("P02" if scope.get("mode") == level else author):
                return None
            kinds, cite = (base,), True
            if isinstance(ref, RecordRef) and ref.book_id == head.book_id:
                if ref.category == draft and block.scope == "proposal":
                    return pin
                if (
                    author == study_role
                    and who.role == "P02"
                    and scope.get("doubt")
                    and ref.category == "择案"
                    and ref.local_id == scope.get("ballot")
                    and ref.revision == 1
                ):
                    kinds = ("择案",)
        else:
            return None
        if isinstance(ref, RoundKey):
            return (
                pin if block.scope == "repair" and block.reason and ref.card == who.role else None
            )
        if block.scope == "private":
            if cite and isinstance(ref, Citation):
                return pin if source.verify(ref) == block.text else None
            if isinstance(ref, RecordRef) and ref.book_id == head.book_id and ref.category in kinds:
                return pin
        return None

    return Authority(lookup, reader)


def _status(c, head):
    require(
        not head.last_chapter and head.memory == 1 and head.plan in range(len(_STAGES)),
        "outside_opening",
    )
    result = {"stage": _STAGES[head.plan], "planned": head.plan}
    if head.plan:
        overall = book.results(c, head)
        result.update(volumes=len(overall.layout.ends), book_receipt=overall.receipt)
    if head.plan >= 2:
        current = volume.results(c, head)
        result.update(volume=current.index, volume_receipt=current.receipt)
    if head.plan == 2:
        result.update(closing_hold(c, head))
    if head.plan >= 3:
        adopted = chapter.results(c, head)
        task = graph.current(c, head.book_id, adopted.task)
        require(task["acceptance"] == "P08", "not_ready_for_writer")
        if adopted.pending and task["state"] == "blocked" and task["reason"] == "pending_questions":
            result.update(
                task=adopted.task, blocked=task["reason"], resume_when=task["resume_when"]
            )
        else:
            require(task["state"] == "ready", "not_ready_for_writer")
        result.update(chapter=adopted.chapter, terminal=bool(adopted.permit), next_role="P08")
    return result


def resume(
    cfg,
    meter,
    service,
    store,
    original,
    through,
    *,
    send,
    permit,
    replay,
    study: PlanStudy | None = None,
    comparison: Comparison | None = None,
):
    """Keep the caller's checked source and snapshot. Adopt at most one plan."""
    source, pin, head = original
    require(head.memory, "D06_required")
    db = service.db
    info = db.read(lambda c: _status(c, head))
    stage = _STAGES.index(through)
    # A volume can be adopted just before a lost connection or a title conflict.
    missing = head.plan == 2 and db.read(lambda c: story_titles.opening_due(c, head))
    if missing:
        info["next_role"] = "E06"
    if not send or "blocked" in info or (head.plan >= stage and not (missing and stage == 2)):
        return info
    rules = story_titles.read(service) if stage >= 2 and head.plan else {}
    if missing:
        check_holds(service, meter)
        access = story_titles.authority(_authority(head, source, pin), original, rules)
        profiles = [
            r
            for r in standard_roles(baseline.RECEIVER)
            if not r.external and r.receiver.role in ("W01", "V05")
        ]
        story = assemble(cfg, service, access, meter, profiles, permit=permit, replay=replay)
        story_titles.Flow(story, rules).opening(head)
        info.pop("next_role")
    if head.plan >= stage:
        return info
    require(stage == head.plan + 1, "previous_plan_required")
    check_holds(service, meter)

    roles = {"P01", "P02"}
    if stage >= 2:
        roles.add("P03")
        if rules:
            roles.update(("W01", "V05"))
    if stage >= 3:
        roles.update(("F03", "P07"))
    role, mode = _MODES[through]
    required = [role, ("P02", mode)]
    if study is not None:
        require(stage in (1, 2) and comparison is None, "wrong_study_stage")
        require(
            study.reader.project == service.book and study.reader.subject == cfg.subject,
            "wrong_study_book",
        )
        comparison = study.comparison
        roles.update(("L04", "W01", "P09"))
        required.extend(("L04", "W01", (role, "alternate"), "P09"))
    compare = for_book(cfg, service, store, meter, comparison)
    profiles = [
        r
        for r in standard_roles(baseline.RECEIVER, alternatives=study is not None)
        if r.receiver.role in roles
        and (not r.external or (study is not None and r.schema.key == RoundKey(role, "alternate")))
    ]
    auth = _authority(
        head,
        source,
        pin,
        study_role=role if study else None,
        reader=study.reader if study else None,
    )
    if rules:
        auth = story_titles.authority(auth, original, rules)
    with compare as checks:
        story = assemble(cfg, service, auth, meter, profiles, permit=permit, replay=replay)
        for key in required:
            story.probe(key, send=True)
        try:
            start(
                story.gateway,
                store,
                story.receivers,
                checks,
                profiles=story.profiles,
                through=through,
                alternate=study.adoption(story) if study else None,
                open_volume=story_titles.Flow(story, rules).opening if rules else None,
            )
        except ClosingStopped as stop:
            hold = db.read(lambda c: _status(c, graph.head(c, service.book)))
            if through == "D12" and "blocked" in hold and str(stop) == f"closing_{hold['blocked']}":
                return hold
            raise
    info = db.read(lambda c: _status(c, graph.head(c, service.book)))
    require(info["stage"] == through, "uncommitted_plan")
    return info


def run(
    cfg, meter, *, permit=None, replay=None, send=False, through="D09", single=False, guided=False
):
    """Historical single-provider tapes only. Use ops.story_serial for current books."""
    require(archived() and cfg.space == "replay" and permit is None, "archived_replay_only")
    require(type(send) is bool and through in PLAN_STAGES, "unsupported_stage")
    info = baseline.run(cfg, meter, permit=permit, replay=replay, single=single, guided=guided)
    require(info["stage"] == "D06", "D06_required")
    identity = info["book"]
    with book_database(cfg, identity) as db:
        service = LeaseService(db, meter.ledger.runtime)
        store = book_store(cfg, identity)
        original = baseline._source(service, store, single=single, guided=guided)
        result = resume(
            cfg, meter, service, store, original, through, send=send, permit=None, replay=replay
        )
        if result["planned"] and send:
            info.update(baseline._billing(service, meter))
        return info | result


if __name__ == "__main__":
    raise SystemExit("历史回放入口已关闭。现行自拟样书请使用 ops.story_serial --help。")
