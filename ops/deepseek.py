"""Two fixed synthetic connection requests. Dry-run unless --send is explicit."""

import argparse
import json
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.deepseek import metered
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, require
from novel.bootstrap.flash_session import BudgetNotice
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.approval.document import Verdicts
from novel.gateway.budget import Price, deepseek_estimate
from novel.gateway.budget.window import DUAL_PROBE as BOOK
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import W04_BLOCKS, writer_probe
from novel.gateway.profiles.registry import Profile, Registry, _answer
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO, streaming
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import permit_block
from .flash_voice import saved_delivery

RUN = "DeepSeekCheck"
ORIGIN = Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0)
BASIS = Versions(BOOK, "connection", 1, 0, 1, 1, 1, 1, 1)


def _initialize(c, versions):
    graph.create(c, BOOK, RUN, BASIS.snapshot_id)
    graph.add(
        c,
        BOOK,
        RUN,
        (
            graph.Task(1, "verify", "connection", "自拟", "W01"),
            graph.Task(2, "check", "connection", "自拟", "W04"),
        ),
        (graph.Edge(2, 1),),
    )
    return Change(BASIS, (RecordRef(BOOK, "自拟", 1, 1),), successors=(1, 2))


def build(scope, n):
    require(n in (1, 2), "probe_number")
    card, values, model = ("W01", writer_probe(), Verdicts) if n == 1 else ("W04", W04_BLOCKS, None)
    key = RoundKey(card)
    schema = ReplySchema(key, model)
    route = schema.route
    require(
        (route.model, route.reasoning) == ((FLASH, "high") if n == 1 else (PRO, "off")),
        "probe_route",
    )
    receiver = Receiver(card, "deepseek", "cn", None, True, True)
    profile = Profile(
        scope,
        BOOK,
        key,
        route,
        receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        load_registry(key).resolve(key).digest,
        sha256(schema.output_format.encode()).hexdigest(),
        route.model,
        stream=streaming(key),
        credential_ref="novel/live/gateway/deepseek",
    )
    blocks = tuple(Block(s, t, RecordRef(BOOK, "自拟", i, 1)) for i, (s, t) in enumerate(values, 1))
    req = Request(BOOK, RUN, n, card, BASIS, dict(synthetic=values))
    return Job(
        req, schema, blocks, receiver, "probe", "当场", 0, 0, profile=profile, stream=profile.stream
    )


def _proof(service, job, meter, packet):
    p = job.profile
    n = job.request.task_id
    call = service.latest(n)
    require(
        call
        and call.attempt == 1
        and call.state == "complete"
        and call.input_sha256 == packet.frozen.fingerprint,
        "probe_pending",
    )
    saved = journal.load(service.db, call)
    require(
        saved
        and saved.status == "accepted"
        and saved.key == p.key
        and saved.fingerprint == packet.compiled.fingerprint,
        "probe_receipt",
    )
    r = saved.result
    u = r.usage
    require(
        r.status == "ok"
        and r.model == p.version
        and r.request_id
        and u
        and r.reply
        and r.reply.finish_reason == "stop"
        and _answer(p.key, r.reply.content, BOOK)
        and (u.reasoning_tokens if n == 1 else not u.reasoning_tokens),
        "probe_metadata",
    )
    proof = service.db.read(
        lambda c: c.execute(
            """
        SELECT r.receipt_id FROM receipts r
        JOIN profile_capabilities a USING(book_id,receipt_id)
        JOIN tasks t USING(book_id,task_id)
        WHERE r.book_id=? AND r.task_id=? AND r.operation='dispatch'
          AND r.config_fingerprint=? AND a.packet=? AND a.profile=?
          AND t.state='done' AND t.result_ref=?""",
            (
                BOOK,
                n,
                p.scope.config_fingerprint,
                call.input_sha256,
                p.fingerprint,
                call.result_ref,
            ),
        ).fetchone()
    )
    require(proof, "probe_receipt")
    row = meter.ledger.db.read(
        lambda c: c.execute(
            "SELECT charged,usage,policy FROM model_attempts WHERE book=? AND call_id=? AND state='settled'",
            (BOOK, call.input_sha256),
        ).fetchone()
    )
    require(row and json.loads(row[1]) == asdict(u), "unreconciled")
    plan = json.loads(row[2])
    band = plan["period"]
    require(
        plan["model"] == r.model
        and band in ("peak", "off_peak")
        and plan["window"] == meter.flash_window.dates
        and row[0] == Price(**plan[band]).cost(u),
        "unconfirmed_rate",
    )
    return dict(
        model=r.model,
        thinking=p.route.reasoning,
        stream=p.stream,
        usage=asdict(u),
        charged_nanoyuan=row[0],
        period=band,
        elapsed_ms=r.elapsed_ns // 1000000,
        response=sha256(r.request_id.encode()).hexdigest(),
        receipt=proof[0],
    )


def _run(permit, meter, registry, n, send, *, audit=False):
    service = registry.service
    job = build(service.runtime.scope, n)
    p = job.profile
    grant = permit.grant(p, meter.policy_for(p.route))
    if not audit:
        registry.freeze(p, 1)
    gateway = live_gateway(
        permit.config,
        service,
        Authority(permit_block(job, grant.evidence)),
        registry=registry,
        grant=grant,
        active=permit.active,
        accounting=meter,
    )
    packet = gateway.prepare(job)
    if audit:
        return _proof(service, job, meter, packet)
    wire = packet.wire
    require(
        wire.input_bound <= 12000 and wire.route.max_output <= (12288 if n == 1 else 16384),
        "probe_limits",
    )
    upper = deepseek_estimate(p.version, wire.input_bound, wire.route.max_output)[1]
    state = meter.ledger.flash_balance(permit.window)
    if service.latest(n) is None:
        require(state.probe_count < n, "probe_pending")
        if not send:
            return dict(
                pending=n, model=p.version, input_bound=wire.input_bound, upper_nanoyuan=upper
            )
        require(
            state.probe_count == state.probe_settled == n - 1 and upper <= state.remaining,
            "probe_budget",
        )
    delivery = saved_delivery(gateway, job, packet)
    if delivery is None:
        require(send, "probe_pending")
        key = LogicalKey(BOOK + ".task", RUN, "root", "probe", "main", n)
        with service.heartbeat(service.claim(n, "探针", key)) as lease:
            delivery = gateway.dispatch(
                job,
                lease,
                expected=packet.frozen.fingerprint,
                check=lambda v: _answer(
                    p.key, v if isinstance(v, str) else v.model_dump_json(), BOOK
                ),
                write=lambda c, h, value, ref: Change(
                    h, (RecordRef(BOOK, "核收", n, 1),), successors=(2,) if n == 1 else ()
                ),
            )
    exists = service.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM profile_capabilities WHERE book_id=? AND packet=? AND profile=?",
            (BOOK, packet.frozen.fingerprint, p.fingerprint),
        ).fetchone()
    )
    if not exists:
        registry.issue(p, packet, delivery)
    return _proof(service, job, meter, packet)


def verify(permit, meter, *, send=False):
    require(type(send) is bool, "invalid_send")
    runtime = meter.ledger.runtime
    with book_database(permit.config, BOOK) as db:
        Committer(db, runtime).accept(
            Request(BOOK, RUN, 1, "setup", ORIGIN, {}), reserved_book=BOOK, write=_initialize
        )
        registry = Registry(LeaseService(db, runtime))
        reports = [_run(permit, meter, registry, n, send) for n in (1, 2)]
    if not any("pending" in r for r in reports):
        require(reports[0]["response"] != reports[1]["response"], "reused_response")
        return reports, replace(meter, flash_window=replace(permit.window, opened=True))
    return reports, None


def _confirmed(permit, meter):
    """Only committed probes can open billing for business requests."""
    from .flash_receipts import readonly

    state = meter.ledger.flash_balance(permit.window)
    require(state.probe_count == state.probe_settled == 2, "connection_incomplete")
    require(state.remaining > 0, "flash_budget_exhausted")
    cfg = permit.config
    with readonly(cfg.book_dir(BOOK) / "book.sqlite3", cfg.subject, BOOK) as db:
        registry = Registry(LeaseService(db, meter.ledger.runtime))
        reports = [_run(permit, meter, registry, n, False, audit=True) for n in (1, 2)]
    require(reports[0]["response"] != reports[1]["response"], "reused_response")
    return replace(meter, flash_window=replace(permit.window, opened=True))


def readiness():
    """Read-only; no enrollment, repair, credentials or network on a resource check."""
    import os

    from novel.bootstrap.deepseek import Permit, _history, config, tariff
    from novel.bootstrap.runtime import build_runtime
    from novel.gateway.budget import Accounting, Ledger

    from .flash_receipts import readonly

    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = config()
    permit = Permit.read(cfg)
    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        ledger = Ledger(catalog, build_runtime(cfg))
        _history(ledger, permit.window)
        _confirmed(
            permit,
            Accounting(ledger, tuple(tariff(m) for m in (FLASH, PRO)), flash_window=permit.window),
        )
    return permit.proof


@contextmanager
def session():
    """Explicit live session; never sends or automatically fixes the connection checks."""
    from .context_counter import capacity

    with metered() as (permit, meter), capacity():
        yield permit, _confirmed(permit, meter)


def run(send=False):
    with metered() as (permit, meter):
        notice = BudgetNotice.current(permit.window)
        try:
            reports, ready = verify(permit, meter, send=send)
            print(json.dumps(dict(probes=reports, verified=ready is not None)))
            return reports
        finally:
            print(json.dumps(notice.totals(meter.ledger)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true")
    run(parser.parse_args().send)
