"""Active DeepSeek annotation. CLI limited to the fixed synthetic two-volume sample."""

import argparse
import json
import shutil
from dataclasses import replace
from time import monotonic_ns

from novel.bootstrap.database import book_database
from novel.bootstrap.flash import require
from novel.core.rights import Action, Use, authorize
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.expansion import Decline, Expand, Proceed
from novel.library.processes import Processes
from novel.library.verify import Verifier
from novel.prompts import RoundKey
from novel.workflow.lease import LeaseService

from .deepseek import session
from .g16_gateway import _L01, _STAGES, _preflight, material_lookup
from .g16_sample import RECEIVERS, prepare
from .story_gateway import Role, assemble


def _jobs(through, receivers):
    for stage, contracts in _STAGES.items():
        receiver = receivers[stage]
        for key, model in contracts.items():
            yield Role(ReplySchema(key, model), "summary", receiver)
        if stage != "L01":
            key = RoundKey("B03", stage)
            for tools, model in [
                ((), (Proceed, Decline)),
                (("扩读原作",), (Proceed, Decline, Expand)),
            ]:
                yield Role(
                    ReplySchema(key, model), "summary", replace(receiver, role="B03"), tools=tools
                )
        if stage == through:
            break


def sample_from_txt(item, prepared, *, first, last, limit=320, neighbor=16):
    """One pinned TXT, one explicit continuous range, no automatic transport or new grant."""
    from .g16_sample import Sample
    from .study_txt import annotation_batches, annotation_book

    view = prepared.for_chapters(first, last)
    batches = annotation_batches(item, view, limit=limit, neighbor=neighbor)
    return Sample(
        annotation_book(view),
        item.reader.package.root,
        view,
        item.selection.grant,
        item.reader,
        limit,
        neighbor,
        batches,
    )


def annotate(
    sample,
    config,
    meter,
    *,
    receivers,
    permit=None,
    replay=None,
    send=False,
    through="L01",
    stop_after=None,
):
    """Use an already authorised single-edition package. Return G03 Result separately for G04."""
    require(
        type(send) is bool and through in _STAGES and sample.book == sample.grant.project,
        "annotation_scope",
    )
    require(
        sample.prepared.sections and not sample.prepared.gaps and sample.batches,
        "incomplete_sample",
    )
    require(
        stop_after is None or (through == "L01" and type(stop_after) is int and stop_after > 0),
        "invalid_batch_limit",
    )
    jobs = tuple(_jobs(through, receivers))
    keys = {job.schema.key for job in jobs}
    decisions = {k for k in keys if k.card == "B03"}
    rt = meter.ledger.runtime
    for key in keys - decisions:
        receiver = receivers[key.card]
        if config.space == "live":
            require(
                receiver.retention_seconds is None and receiver.cache and receiver.logs,
                "recipient_mismatch",
            )
        use = Use(config.subject, sample.book, "summary", Action.ANNOTATE, receiver)
        sample.reader.authority.require_active((sample.grant,))
        for section in sample.prepared.sections:
            authorize(sample.grant, use, section, rt.clock.utc_now())
    with book_database(config, sample.book) as db:
        service = LeaseService(db, rt)
        lookup = material_lookup(
            sample, receivers, keys - decisions, decisions, lambda: root.expected
        )
        story = assemble(
            config,
            service,
            Authority(lookup, sample.reader),
            meter,
            jobs,
            permit=permit,
            replay=replay,
        )
        profiles = {k: story.profiles[k] for k in keys}
        scenes = sample.scenes(story.gateway, profiles[_L01])
        root = scenes._accept(sample.batches)
        first = _preflight(scenes, sample, root)
        modes = {}
        for job in jobs:
            for p in (
                profiles[job.schema.key]
                if job.schema.key in decisions
                else (profiles[job.schema.key],)
            ):
                modes[p.mode] = p
        require(modes.keys() <= story._probes.keys(), "unsupported_probe")
        result = dict(
            version=sample.prepared.version,
            batches=len(sample.batches),
            modes=len(modes),
            characters=sum(
                line.length
                for i, line in enumerate(sample.prepared.edition.catalog.lines, 1)
                if sample.prepared.includes(i)
            ),
            chapter_range=sample.prepared.chapter_range or (1, sample.prepared.manifest.total),
            partial=sample.prepared.chapter_range is not None,
        )
        if not send:
            return result, None
        for p in modes.values():
            story.probe(p, send=True)
        report = scenes.run(stop_after=stop_after)
        require(service.attempt(2, 1).input_sha256 == first, "changed_preflight")
        result.update(
            paused=report.paused,
            processed_characters=sum(
                w.end - w.start for b, _ in report.annotations for w in b.slices
            ),
            chapters=len(report.chapters),
            covered=len(report.annotations),
            open_actions=len(report.open),
            gaps=[(g.batch, g.reason) for g in report.gaps],
        )
        if report.gaps or through == "L01":
            return result, None
        verifier = Verifier(scenes, receivers["L03"], profiles=profiles)
        candidates = verifier.candidates()
        audit = verifier.run(candidates)
        result.update(
            candidates=len(candidates), approved=len(audit.approved), pending=len(audit.pending)
        )
        if through == "L03":
            return result, None
        paths = Processes(verifier, receivers["L02"], profiles=profiles).run()
        result.update(
            paths=len(paths.paths),
            pending_paths=len(paths.pending),
            descriptions=len(paths.descriptions),
        )
        return result, paths


def usage(meter, book):
    rows = meter.ledger.db.read(
        lambda c: c.execute(
            """SELECT state,held,charged,usage,attempt,policy
        FROM model_attempts WHERE book=? ORDER BY started""",
            (book,),
        ).fetchall()
    )
    groups = {}
    for row in rows:
        model = json.loads(row["policy"])["model"]
        group = groups.setdefault(model, dict(calls=0, retries=0, charged=0, held=0, unsettled=0))
        group["calls"] += 1
        group["retries"] += int(row["attempt"] > 1)
        group["charged"] += row["charged"] or 0
        group["held"] += row["held"]
        group["unsettled"] += int(row["state"] != "settled")
        if row["usage"]:
            for k, v in json.loads(row["usage"]).items():
                if v is not None:
                    group[k] = group.get(k, 0) + v
    return groups


def run(*, send=False, seam=False, through="L01", pilot=False):
    from novel.bootstrap.flash_session import BudgetNotice

    start = monotonic_ns()
    with session() as (permit, meter):
        cfg = permit.config
        require(not pilot or not seam and through == "L01", "pilot_scope")
        sample = prepare(
            cfg,
            permit.window,
            meter.ledger.runtime.clock.utc_now,
            edition="night-pilot" if pilot else "night",
            seam=seam,
        )
        folder = cfg.book_dir(sample.book)
        try:
            report, _ = annotate(
                sample,
                cfg,
                meter,
                receivers=RECEIVERS,
                permit=permit,
                send=send,
                through=through,
                stop_after=1 if pilot else None,
            )
            print(json.dumps(report), flush=True)
            return report
        finally:
            print(
                json.dumps(
                    dict(
                        elapsed_ms=(monotonic_ns() - start) // 1000000,
                        bytes=sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()),
                        free=shutil.disk_usage(folder).free,
                        usage=usage(meter, sample.book),
                        balance=BudgetNotice.current(permit.window).totals(meter.ledger),
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true")
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="only the first 180-character batch of the synthetic edition",
    )
    parser.add_argument("--seam", action="store_true")
    parser.add_argument("--through", choices=tuple(_STAGES), default="L01")
    if run(**vars(parser.parse_args())).get("gaps"):
        raise SystemExit("incomplete_scenes")
