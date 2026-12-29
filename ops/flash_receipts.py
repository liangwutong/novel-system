"""Read existing Q01–Q03 evidence only. No dispatch, profile issuance, receipt creation or live sign-off."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import Permit, config, require, tariff
from novel.bootstrap.flash_session import initial, settled
from novel.bootstrap.runtime import build_runtime
from novel.core.material import Versions
from novel.gateway.budget import PROBE, Accounting, Ledger, flash_estimate
from novel.gateway.budget.ledger import _channel
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import lookup, objects, repair, seam, tools
from novel.gateway.profiles.registry import Registry
from novel.gateway.schema import Accepted
from novel.prompts.routes import NOTICE, REFERENCE
from novel.storage.sqlite import migration
from novel.workflow.lease import LeaseService

from . import flash_modes, flash_objects, flash_repair, flash_seam, flash_tools
from .flash import permit_block


@dataclass(frozen=True)
class _Reader:
    path: Path
    identity: migration.Identity
    connection: sqlite3.Connection

    def read(self, fn):
        return fn(self.connection)


def _closed(path):
    migration.check_path(path)
    # Immutable SQLite must never be used if there are outstanding WAL or rollback frames.
    # A read-only U04 reader can leave an empty WAL and a shared-memory index.
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        require(not sidecar.exists() or sidecar.stat().st_size == 0, "database_busy")
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@contextmanager
def readonly(path, subject, book=""):
    """Quiescent book or catalog only. Never migrate, replay journals or create sidecars."""
    before = _closed(path)
    ident = migration.Identity(subject, book)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA trusted_schema=OFF")
        c.execute("PRAGMA foreign_keys=ON")
        require(migration.validate(c, ident, migration.scripts(ident.kind)), "empty_database")
        yield _Reader(path, ident, c)
    require(_closed(path) == before, "database_changed")


def _cost(gateway, job, packet, usage):
    meter = gateway.accounting
    req = meter.request(job, packet, gateway.budget)
    amount = settled(meter.ledger, req.book, req.call_id, usage)
    row = meter.ledger.db.read(
        lambda c: c.execute(
            """SELECT policy,consumed,held,started FROM model_attempts WHERE book=? AND call_id=?
           AND logical=? AND attempt=? AND channel=? AND state='settled'""",
            (req.book, req.call_id, req.logical, req.attempt, _channel(meter.policies[0])),
        ).fetchone()
    )
    require(row and row["consumed"] == usage.total_tokens and not row["held"], "unreconciled")
    rate = json.loads(row["policy"])
    started = datetime.fromtimestamp(row["started"] / 1_000_000, UTC)
    if job.profile.scope.space == "live":
        window = meter.flash_window
        require(
            rate.get("window") == window.dates and window.start <= started < window.end,
            "wrong_window",
        )
    require(usage.uncached_tokens is not None and usage.cached_tokens is not None, "missing_usage")
    off_peak, peak = flash_estimate(
        usage.prompt_tokens, usage.completion_tokens, cached=usage.cached_tokens
    )
    require(
        usage.cached_tokens + usage.uncached_tokens == usage.prompt_tokens
        and usage.total_tokens == usage.prompt_tokens + usage.completion_tokens
        and amount == (peak if rate["period"] == "peak" else off_peak),
        "wrong_charge",
    )
    return amount, rate["period"], started


def _probe(gateway, job, check, *, capability):
    """Verify a settled probe. Only the Q01 length exercise must be an uncommitted fragment."""
    service, req, p = gateway.service, job.request, job.profile
    require(p.purpose == job.purpose == "probe" and p.scope == service.runtime.scope, "probe_scope")
    packet = gateway.prepare(job)
    fp = packet.frozen.fingerprint
    cut = p.key == seam.CUT
    call = service.latest(req.task_id)
    require(
        call
        and call.state == ("fragment" if cut else "complete")
        and call.attempt == 1
        and call.input_sha256 == fp,
        "wrong_attempt",
    )
    saved = seam.retained(service, call.result_ref) if cut else journal.load(service.db, call)
    require(
        saved
        and saved.result_ref == call.result_ref
        and saved.status == ("truncated" if cut else "accepted")
        and saved.key == p.key
        and saved.fingerprint == packet.compiled.fingerprint,
        "wrong_reply",
    )
    result = saved.result
    require(
        result.model == p.version
        and result.request_id
        and result.usage
        and result.reply
        and not result.reply.refusal,
        "missing_reply",
    )
    require(
        (result.usage.reasoning_tokens or 0) > 0
        if p.route.reasoning != "off"
        else not result.usage.reasoning_tokens,
        "thinking_unconfirmed",
    )
    if p.key == lookup.KEY:
        accepted = lookup.decode(job, packet, result)
        require(accepted.kind == ("tool" if req.task_id < 3 else "text"), "lookup_outcome")
        if req.task_id == 3:
            require(
                result.reply.finish_reason == "stop" and not result.reply.tool_calls, "lookup_stop"
            )
    elif not cut:
        require(
            result.status == "ok"
            and result.reply.finish_reason == "stop"
            and not result.reply.tool_calls,
            "missing_reply",
        )
        require(isinstance(packet.decode(job, result.reply, check), Accepted), "unverified_answer")
    receipt = gateway.committer.lookup(
        "dispatch", replace(req, payload=dict(request=req.fingerprint, packet=fp))
    )
    amount, period, started = _cost(gateway, job, packet, result.usage)

    def link(c):
        registry = gateway.registry
        floor = registry._active(c, p, 0)
        if cut:
            require(not receipt and not floor and not result.reply.tool_calls, "cut_received")
            return started
        require(receipt and receipt.actual == req.expected, "missing_receipt")
        row = c.execute(
            """SELECT r.committed_utc FROM receipts r JOIN tasks t USING(book_id,task_id)
              WHERE r.book_id=? AND r.receipt_id=? AND r.task_id=? AND t.state='done'
              AND t.result_ref=?""",
            (service.book, receipt.receipt_id, req.task_id, call.result_ref),
        ).fetchone()
        require(row, "unselected_reply")
        require(int(receipt.receipt_id) > floor, "probe_retired")
        if capability:
            cap = registry._cap(c, p, floor)
            require(
                (cap.profile, cap.packet, cap.receipt_id)
                == (p.fingerprint, fp, receipt.receipt_id),
                "probe_superseded",
            )
        return datetime.fromisoformat(row[0])

    issued = service.db.read(link)
    expires = issued + timedelta(days=1)
    require(started <= issued <= service.runtime.clock.utc_now() < expires, "probe_expired")
    return dict(
        space=p.scope.space,
        receipt=receipt.receipt_id if receipt else None,
        packet=fp,
        profile=p.fingerprint,
        request_hash=sha256(packet.wire.body).hexdigest(),
        contract=p.contract,
        template=p.template,
        output_limit=p.route.max_output,
        stream=p.stream,
        response_hash=sha256(result.request_id.encode()).hexdigest(),
        result_ref=saved.result_ref,
        utc=issued.isoformat(),
        until=expires.isoformat(),
        model=result.model,
        mode=p.route.reasoning,
        role=p.key.card,
        variant=p.key.mode,
        backend=result.system_fingerprint,
        finish=result.reply.finish_reason,
        usage=asdict(result.usage),
        period=period,
        charged_nanoyuan=amount,
    )


def cases(key):
    if key == "Q01":
        return ("stream_off", "stream_on", *seam.CASES, "format")
    if key == "Q02":
        return (*objects.Q02, "format", *(f"{s}_{n}" for s in tools.SCENARIOS for n in (1, 2, 3)))
    if key == "Q03":
        return (*objects.Q03, "format")
    raise ValueError("unknown_trial")


def _collect(key, scope, service_for, connect):
    rows = []

    def record(case, job, check, *, capability=False):
        with service_for(job.request.book_id) as service:
            row = _probe(connect(service, job), job, check, capability=capability)
        rows.append(dict(case=case, **row))
        return row["result_ref"]

    expected = cases(key)
    if key == "Q01":
        for n, mode in enumerate(expected[:2], 1):
            record(
                mode,
                flash_modes.stream_job(scope, n),
                lambda value: value == "春雨",
                capability=True,
            )
        prior = None
        for case in seam.CASES:
            job = flash_seam.build(scope, case, prior if case == "resume" else None)
            if case == "resume":
                with service_for(job.request.book_id) as svc:
                    if svc.latest(3):
                        job = flash_seam.revised(svc, connect, prior)
            prior = record(case, job, lambda value, case=case: seam.check(case, value))
    else:
        for case in objects.Q02 if key == "Q02" else objects.Q03:
            record(
                case,
                flash_objects.build(scope, case),
                lambda value, case=case: objects.check(case, value),
                capability=True,
            )

    record("format", flash_repair.build(scope, key), lambda value: repair.check(key, value))
    if key == "Q02":
        for scenario in tools.SCENARIOS:
            with service_for(lookup.book(scenario)) as service:
                # Recompile each turn from the preceding committed, selected reply, never setup().
                snap = Versions(service.book, "tools", 1, 0, 1, 1, 1, 1, 1)
                for n in (1, 2, 3):
                    job = flash_tools.plan(service, snap, scenario, n)
                    row = _probe(connect(service, job), job, None, capability=False)
                    rows.append(dict(case=f"{scenario}_{n}", **row))
    require(tuple(r["case"] for r in rows) == expected, "incomplete_trial")
    require(len({r["response_hash"] for r in rows}) == len(rows), "reused_response")
    return tuple(rows)


def q03():
    return read_trial("Q03")


@contextmanager
def reading():
    """Read a sealed local ledger. No proposal, transport invocation or receipt creation."""
    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = config()
    permit = Permit.read(cfg)
    runtime = build_runtime(cfg)
    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        ledger = Ledger(catalog, runtime)
        with readonly(cfg.book_dir(PROBE) / "book.sqlite3", cfg.subject, PROBE) as db:
            window = initial(ledger, permit, LeaseService(db, runtime))
        policy = tariff()
        meter = Accounting(ledger, (policy,), flash_window=window)

        @contextmanager
        def service_for(book):
            with readonly(cfg.book_dir(book) / "book.sqlite3", cfg.subject, book) as db:
                yield LeaseService(db, runtime)

        def connect(service, job):
            grant = permit.grant(job.profile, policy)
            return live_gateway(
                cfg,
                service,
                Authority(permit_block(job, grant.evidence)),
                registry=Registry(service),
                grant=grant,
                active=permit.active,
                accounting=meter,
            )

        yield permit, meter, service_for, connect
    require(Permit.read(config()) == permit, "changed_grant")


def read_trial(key):
    cases(key)
    with reading() as (permit, meter, service_for, connect):
        rows = _collect(key, meter.ledger.runtime.scope, service_for, connect)
        return summary(key, permit, meter, rows)


def summary(key, permit, meter, rows):
    cfg = permit.config
    runtime = meter.ledger.runtime
    window = meter.flash_window
    require(rows and all(r["space"] == "live" for r in rows), "wrong_scope")
    until = min(window.end, *(datetime.fromisoformat(r["until"]) for r in rows))
    require(runtime.clock.utc_now() < until, "probe_expired")
    return dict(
        task=key,
        window=permit.proof,
        receipts=rows,
        until=until.isoformat(),
        config=cfg.fingerprint,
        release=REFERENCE,
        source=NOTICE,
        snapshot=False,
    )
