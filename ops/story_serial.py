"""Current-plan long serial. Registered live books require their own release."""

import argparse
import json
from contextlib import contextmanager

from novel.book import SERIAL_FORMS, STORY_UNIT
from novel.book.extract import Extraction, compact, read
from novel.book.resolve import Resolution
from novel.book.resolve import results as resolved
from novel.bootstrap import intake
from novel.bootstrap.config import _read
from novel.bootstrap.deepseek import Permit
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import BudgetNotice
from novel.bootstrap.material import book_store
from novel.core.material import Domain, MaterialError, Source
from novel.gateway.dispatch import DispatchError
from novel.memory.opening import planning
from novel.planning.comparison import Comparison
from novel.planning.scale import read_spec
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from . import story_baseline as road
from . import story_titles
from .deepseek import session
from .plan_study import PlanStudy
from .story_gateway import assemble, check_holds, standard_roles
from .story_intake import Originals, submission
from .story_planning import PLAN_STAGES, resume

_STAGES = ("first", "I01", "I02", "D06", *PLAN_STAGES, "E14", "E12", "N12")


def _check_release(path, scope, *, book, subject, manifest, permit):
    """Submission records identity. Only an explicit project-local release allows live use."""
    expected = dict(book=book, subject=subject, manifest=manifest, permit=permit, scope=scope)
    try:
        grant = _read(path, set(expected))
    except (OSError, ValueError):
        raise PermissionError("commission_not_released") from None
    require(scope in ("synthetic", "confirmed") and grant == expected, "commission_not_released")


def _exhausted(service, pending):
    """A final length stop exhausts the reread even before local subdivision reconciles it."""
    if not pending:
        return ()
    pairs = service.db.read(
        lambda c: {
            row[0]
            for row in c.execute(
                """SELECT b.part FROM resolve_batches b
                   JOIN task_calls a USING(book_id,task_id)
                   JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
                   WHERE b.book_id=? AND a.attempt IN (1,2)
                   AND ((a.state='complete' AND r.status IN ('truncated','schema_error'))
                     OR (a.attempt=2 AND a.state='fragment' AND r.status='truncated'))
                   GROUP BY b.part HAVING count(DISTINCT a.attempt)=2""",
                (service.book,),
            )
        }
    )
    return tuple(n for n in pending if n in pairs)


def _verification(c, book):
    """A D03 receipt does not say where a stopped D04 comparison left off."""
    rows = c.execute(
        """SELECT step,mode,result_ref FROM verify_steps
        LEFT JOIN verify_outputs USING(book_id,task_id,step)
        WHERE book_id=? ORDER BY step""",
        (book,),
    ).fetchall()
    if not rows:
        return {}
    waiting = tuple((n, mode) for n, mode, ref in rows if not ref)
    return dict(verification=dict(receipts=len(rows) - len(waiting), pending=waiting))


def _originals(c, book, store, files):
    require(read_spec(c, book).get("form") in (None, *SERIAL_FORMS), "long_story_required")
    try:
        rows = read(c, book, store)
    except MaterialError:
        raise intake.IntakeError("restore_required") from None
    versions = {r.version.text.source: r.version for r in rows.values()}
    for n, item in enumerate(files, 1):
        source = Source(Domain.COMMISSION, book, n, 1)
        v = versions.get(source)
        if (
            not v
            or item["local_id"] != n
            or item["revision"] != 1
            or v.original.sha256 != item["original_sha256"]
            or v.text.sha256 != item["text_sha256"]
        ):
            raise intake.IntakeError("restore_required")
    return Originals(versions, len(rows)), graph.head(c, book)


@contextmanager
def _book(cfg, meter, single, book_id, chapters):
    runtime = meter.ledger.runtime
    if book_id is not None or chapters:
        named = book_id is not None
        if not named:
            key = road._request(True, False, True)
            row = meter.ledger.db.read(
                lambda c: c.execute(
                    "SELECT book_id FROM confirmations WHERE subject=? AND request_id=?",
                    (cfg.subject, key),
                ).fetchone()
            )
            require(row, "D12_required")
            book_id = row[0]
        with intake._opened(cfg, book_id) as (db, row):
            if row["config_fingerprint"] != cfg.fingerprint:
                raise intake.IntakeError("changed_configuration")
            service = LeaseService(db, intake._runtime(cfg, runtime))
            store = book_store(cfg, book_id)
            if named:
                manifest = json.loads(row["manifest"])
                files = manifest["files"]
                source, head = db.read(lambda c: _originals(c, book_id, store, files))
                yield (
                    service,
                    store,
                    (source, row["input_sha256"], head),
                    files[0]["original_sha256"],
                )
            else:
                yield (
                    service,
                    store,
                    road._source(service, store, single=True, serial=True),
                    road.ORIGINAL,
                )
        return
    root = road._files(cfg, single=single, serial=True)
    with submission(
        cfg,
        road._request(single, False, True),
        root / "大纲.txt",
        root / "清单.json",
        root / "成稿",
        runtime=runtime,
        form="长篇",
        target_chars=road.TARGET,
        viewpoint=road.ROAD.viewpoint,
        presentation=road.LAYOUT,
    ) as (service, store):
        original = road._source(service, store, single=single, serial=True)
        yield service, store, original, road.ORIGINAL


def run(
    config,
    meter,
    *,
    permit=None,
    replay=None,
    send=False,
    through="first",
    single=False,
    reread_length=None,
    compact_extract=None,
    extend_extract=None,
    reread_extract=None,
    reread_resolution=None,
    subdivide=None,
    recompose=None,
    only=None,
    limit=None,
    chapter=None,
    prefix_target=None,
    book_id=None,
    release=None,
    bind_study=None,
    expired_review=None,
):
    """For an explicitly opened book, bind_study(service, store, through) may supply
    a PlanStudy (D09/D10), WriterStudy (E14/E12/N12) or Comparison (no new examples).
    The application owns the resources until this call returns. Bind locally only.
    """
    require(
        type(send) is bool and type(single) is bool and through in _STAGES,
        "serial_stage",
    )
    named_live = book_id is not None and config.space == "live"
    require(release is None or named_live, "wrong_release_scope")
    if book_id is not None:
        require(
            not single
            and (
                config.space == "replay"
                and permit is None
                and replay is not None
                or named_live
                and release in ("synthetic", "confirmed")
                and isinstance(permit, Permit)
                and replay is None
            ),
            "registered_replay_only",
        )
    scoped = single or book_id is not None
    upgrade = compact_extract if compact_extract is not None else extend_extract
    if reread_extract is not None:
        require(
            through == "I01"
            and scoped
            and send
            and type(reread_extract) is int
            and reread_extract > 0
            and upgrade is None
            and reread_length is None,
            "wrong_recovery_batch",
        )
    if upgrade is not None:
        require(
            through == "I01"
            and scoped
            and not send
            and (compact_extract is None or extend_extract is None)
            and type(upgrade) is int
            and upgrade > 0
            and reread_length is None,
            "wrong_recovery_batch",
        )
    if through == "E12":
        require(book_id is not None and reread_length is None, "named_unit_required")
    if through == "N12":
        require(
            scoped
            and chapter is None
            and reread_length is None
            and (
                prefix_target is None or send and type(prefix_target) is int and prefix_target > 0
            ),
            "wrong_prefix_scope",
        )
    else:
        require(prefix_target is None, "wrong_prefix_scope")
    if through == "E14":
        require(scoped and reread_length is None, "wrong_chapter_scope")
        require(
            (not send and chapter is None) or (type(chapter) is int and chapter > 0),
            "chapter_required",
        )
    else:
        require(chapter is None, "wrong_chapter_scope")
    if only is not None:
        require(
            type(only) is int
            and only > 0
            and scoped
            and through == "I02"
            and send
            and limit == 1
            and reread_length is None
            and reread_resolution is None
            and subdivide is None
            and recompose is None,
            "wrong_independent_batch",
        )
    if recompose is not None:
        require(subdivide is None, "wrong_subdivision_scope")
        subdivide = recompose
    if reread_resolution is not None:
        require(
            through == "I02"
            and scoped
            and send
            and limit == 1
            and reread_length is None
            and subdivide is None,
            "wrong_recovery_batch",
        )
    if subdivide is not None:
        require(
            type(subdivide) is int
            and subdivide > 0
            and through == "I02"
            and scoped
            and not send
            and reread_length is None
            and limit is None,
            "wrong_subdivision_scope",
        )
    if limit is not None:
        require(type(limit) is int and limit > 0 and through == "I02" and send, "wrong_batch_limit")
    require(
        config.model_plan == "deepseek"
        and (
            config.space == "replay"
            and permit is None
            and replay is not None
            or config.space == "live"
            and replay is None
            and permit
            and permit.config == config
            and meter.flash_window.opened
        ),
        "wrong_scope",
    )
    # Scope-only callers can lack billing privileges. Never infer permission.
    replacement = getattr(meter, "replace_unknown", False)
    if expired_review is not None or replacement:
        require(
            type(expired_review) is str
            and len(expired_review) == 64
            and replacement is True
            and send
            and through == "D06"
            and book_id is not None,
            "recovery_scope",
        )
    chapters = through in ("E14", "E12", "N12")
    require(
        bind_study is None or book_id is not None and (chapters or through in PLAN_STAGES),
        "wrong_study_stage",
    )
    with _book(config, meter, single, book_id, chapters) as (service, store, original, outline):
        if named_live:
            _check_release(
                config.book_dir(service.book) / "commission.toml",
                release,
                book=service.book,
                subject=config.subject,
                manifest=original[1],
                permit=permit.proof,
            )
        if through == "E12":
            require(
                service.db.read(lambda c: read_spec(c, service.book).get("form")) == STORY_UNIT,
                "named_unit_required",
            )
        if chapters or through in PLAN_STAGES:
            from . import story_chapter

            require(reread_length is None, "wrong_recovery_batch")
            args = config, meter, service, store, original
            options = dict(send=send, permit=permit, replay=replay)
            if send and bind_study is not None:
                head = original[2]
                # Replaying an acknowledged operation needs no access to the study library.
                pending = (
                    through in ("N12", "E12") or chapter > head.last_chapter
                    if chapters
                    else head.memory and head.plan == PLAN_STAGES.index(through)
                )
                if pending:
                    binding = bind_study(service, store, through)
                    if isinstance(binding, Comparison):
                        options["comparison"] = binding
                    else:
                        require(
                            chapters
                            and isinstance(binding, story_chapter.WriterStudy)
                            or through in ("D09", "D10")
                            and isinstance(binding, PlanStudy),
                            "wrong_study_stage",
                        )
                        options["study"] = binding
            try:
                if through == "N12":
                    info = story_chapter.run_prefix(*args, target=prefix_target, **options)
                elif through == "E12":
                    from .story_closing import finish_unit

                    info = finish_unit(*args, **options)
                elif chapters:
                    info = story_chapter.resume(*args, chapter, **options)
                else:
                    info = resume(*args, through, **options)
            except story_titles.Hold as stop:
                info = stop.status
            return dict(book=service.book, outline=outline, **info)
        source, pin, head = original
        require(not head.last_chapter and not head.plan, "outside_opening")
        if head.memory:
            require(upgrade is None and reread_extract is None, "wrong_recovery_batch")
            first = service.db.read(lambda c: planning(c, head))
            return dict(
                book=service.book, stage="D06", records=len(first.records), receipt=first.receipt
            )
        auth, access = road._rights(
            service,
            store,
            source,
            pin,
            head,
            subdivide=subdivide,
            compact_extract=compact_extract,
            extend_extract=extend_extract,
        )
        scope = road.ROLES if through == "D06" else {"I01"}
        if through == "I02":
            scope = {"I01", "I02"}
        extended = compact.active(service)
        roles = tuple(
            r
            for r in standard_roles(
                road.RECEIVER, extended_extract=bool(extended or extend_extract)
            )
            if r.receiver.role in scope
        )
        story = assemble(config, service, auth, meter, roles, permit=permit, replay=replay)
        extract = Extraction(
            story.gateway,
            store,
            road.RECEIVER,
            profile=story.profiles["I01"],
            extended_profile=story.profiles.get(EXTENDED_EXTRACT),
            guided=True,
            story_context=book_id is not None,
            batch_budget=None
            if book_id is not None
            else road.SINGLE_BUDGET
            if single
            else road.BATCH_BUDGET,
        )
        if upgrade is not None:
            pending = extract.pending()
            require(pending and pending[0] == upgrade, "wrong_recovery_batch")
            require(not meter.ledger.balance(service.book).held, "unreconciled")
            if extend_extract is not None:
                extract.extend(extend_extract)
            else:
                extract.reanalyze(compact_extract)
        else:
            pending = extract.schedule()
        if reread_extract is not None:
            require(
                pending and pending[0] == reread_extract and extract.can_reassess(reread_extract),
                "wrong_recovery_batch",
            )
        if through in ("I02", "D06"):
            resolver = Resolution(
                story.gateway, store, story.receivers["I02"], profile=story.profiles["I02"]
            )
        if through == "I02":
            require(not pending, "incomplete_extraction")
            info = {}
            if subdivide is not None:
                info["children"] = resolver.subdivide(subdivide, recompose=recompose is not None)
            parts = resolver.schedule()
            exhausted = _exhausted(service, parts)
            if only is not None:
                # Distinct connected components have no ordering dependency.
                # Selection never authorizes a retry, nor does it change the join.
                require(only in parts, "wrong_independent_batch")
                task = service.db.read(
                    lambda c: c.execute(
                        "SELECT task_id FROM resolve_batches WHERE book_id=? AND part=?",
                        (service.book, only),
                    ).fetchone()[0]
                )
                require(service.latest(task) is None, "already_dispatched")
                parts = (only,)
            recovery = reread_resolution if reread_resolution is not None else reread_length
            if recovery is not None:
                require(
                    send and scoped and type(recovery) is int and recovery in parts,
                    "wrong_recovery_batch",
                )
                # Explicit recovery never extends to another component, even if an
                # earlier leaf is waiting for an unrelated identity decision.
                parts = (recovery,)
            if send and parts:
                require(not meter.ledger.balance(service.book).held, "unreconciled")
                # Avoid even a paid capability probe for an exhausted first leaf.
                require(parts[0] not in exhausted, "reread_exhausted")
                story.probe("I02", send=True)
                for part in parts[:limit]:
                    if part in exhausted:
                        break
                    resolver.execute(
                        part,
                        reread_length=part == reread_length,
                        reread_resolution=part == reread_resolution,
                    )
            remaining = resolver.schedule() if send and parts else parts
            if exhausted:
                info["reread_exhausted"] = exhausted
            return dict(stage="D03_pending" if remaining else "D03", remaining=remaining, **info)
        if reread_length is not None:
            require(
                send
                and scoped
                and through == "I01"
                and not extended
                and pending
                and type(reread_length) is int
                and reread_length == pending[0],
                "wrong_recovery_batch",
            )
        if through == "D06" and not pending:
            # Opening requires every leaf. Read the existing queue without enrolling
            # new work or closing parent batches just to report the stopping point.
            parts = resolver.pending()
            exhausted = _exhausted(service, parts)
            if parts and not send:
                status = dict(
                    book=service.book, outline=outline, stage="D03_pending", remaining=parts
                )
                if exhausted:
                    status["reread_exhausted"] = exhausted
                return status
            require(not exhausted, "reread_exhausted")
            if not send:

                def checkpoint(c):
                    if not c.execute(
                        "SELECT 1 FROM resolve_batches WHERE book_id=?", (service.book,)
                    ).fetchone():
                        return None
                    data = resolved(c, service.book)
                    return dict(
                        book=service.book,
                        outline=outline,
                        stage="D03",
                        remaining=(),
                        candidates=len(data.candidates),
                        receipts=len(data.receipts),
                        **_verification(c, service.book),
                    )

                # Empty queues alone do not certify the parent receipts.
                if status := service.db.read(checkpoint):
                    return status
        if through == "D06" and send:
            require(not pending, "incomplete_extraction")
            recovering = check_holds(service, meter, replacing=expired_review, restore=True)
            if recovering:
                from novel.book.verify import Verification

                audit = Verification(story.gateway, store, story.receivers, profiles=story.profiles)
                (step,) = audit.pending()
                pinned = audit._lookup(step)
                require(pinned["task_id"] == recovering, "recovery_scope")
                story.probe(story.profiles["I03", "compare"], send=True)
                audit.execute(step, expired=expired_review)
                return dict(book=service.book, outline=outline, stage="D04", recovered=step)
            for role in roles:
                if role.receiver.role in {"I02", "I03", "I04"}:
                    story.probe(story.profiles[role.schema.key], send=True)
            current = road.opening(
                story.gateway,
                store,
                story.receivers,
                profiles=story.profiles,
                intent_profiles=story.for_host("I04"),
                broker=road._Reread(story, store, access),
            )
            first = service.db.read(lambda c: planning(c, current))
            return dict(
                book=service.book, stage="D06", records=len(first.records), receipt=first.receipt
            )
        if send and pending:
            require(not meter.ledger.balance(service.book).held, "unreconciled")
            todo = tuple(n for n in pending if through == "I01" or n == 1)
            if reread_extract is not None:
                todo = (reread_extract,)
            if todo:
                require(not extended or pending == extended, "incomplete_upgrade")
                story.probe(EXTENDED_EXTRACT if extended else "I01", send=True)
                for n in todo:
                    extract.execute(
                        n, reread_length=n == reread_length, reread_extract=n == reread_extract
                    )
        remaining = extract.pending()
        require(service.db.read(lambda c: graph.head(c, service.book)) == head, "changed_head")
        return dict(
            book=service.book,
            stage="D02" if not remaining else "D02_pending",
            outline=outline,
            remaining=remaining,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--single", action="store_true")
    p.add_argument("--book-id", help="已受理并独立放行的长篇或独立故事单元书号")
    p.add_argument(
        "--release", choices=("synthetic", "confirmed"), help="自拟试写或已确认开写的正式委托"
    )
    p.add_argument("--send", action="store_true")
    p.add_argument(
        "--through",
        choices=_STAGES,
        default="first",
        help="D06 后按 D09、D10、D12 依次规划，E14 接写普通章。E12 仅供已登记的独立故事单元收束。省略 --send 只查询。",
    )
    p.add_argument(
        "--chapter",
        type=int,
        metavar="N",
        help="E14 显式执行时指定绝对章号，限已绑定书号或自拟单段分批委托，可查询或续写紧邻一章。",
    )
    p.add_argument(
        "--prefix-target",
        type=int,
        metavar="N",
        help="N12 仅限已锁首章且已获准的长篇。首次 --send 指定累计正文参考，重开沿用原目标。省略 --send 只查询。",
    )
    p.add_argument("--reread-length", type=int, metavar="BATCH")
    p.add_argument(
        "--reread-extract",
        type=int,
        metavar="BATCH",
        help="仅重读一个已结算且结构校验失败的 I01 扩容批，须 --send，不继续后批",
    )
    p.add_argument(
        "--extend-extract",
        type=int,
        metavar="BATCH",
        help="精简批再次截断并核销后，显式升级该批及尚未发送的尾批，不可与 --send 合用",
    )
    p.add_argument(
        "--compact-extract",
        type=int,
        metavar="BATCH",
        help="本地重编一次已核销且两次截断的 I01 整批提取，不可与 --send 合用",
    )
    p.add_argument(
        "--reread-resolution",
        type=int,
        metavar="BATCH",
        help="仅重读一次已核销但未通过校验的 I02 批次，须 --limit 1",
    )
    p.add_argument(
        "--subdivide",
        type=int,
        metavar="BATCH",
        help="本地细分一个已冻结的 I02 批次，不可与 --send 合用",
    )
    p.add_argument(
        "--recompose",
        type=int,
        metavar="BATCH",
        help="将旧版 I02 叶批按新材料布局等员重编一次，不可与 --send 合用",
    )
    p.add_argument(
        "--only", type=int, metavar="BATCH", help="只实发指定的未发送 I02 叶批，须 --limit 1"
    )
    p.add_argument("--limit", type=int, metavar="N", help="本次最多执行 N 个 I02 待办批次")
    args = p.parse_args()
    with session() as (permit, meter):
        try:
            print(json.dumps(run(permit.config, meter, permit=permit, **vars(args))))
        except DispatchError as exc:
            print(json.dumps(dict(error=str(exc), diagnostic=exc.diagnostic)))
            raise SystemExit(1) from None
        finally:
            print(json.dumps(BudgetNotice.current(permit.window).totals(meter.ledger)))


if __name__ == "__main__":
    main()
