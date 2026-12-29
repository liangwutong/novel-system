"""One-time Flash connection checks. No arbitrary outbound text and no automatic retry."""

import argparse
import json
import os
import re
from dataclasses import asdict
from hashlib import sha256

from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, Permit, config, require, tariff
from novel.bootstrap.flash_session import BudgetNotice, session
from novel.bootstrap.runtime import build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.budget import Accounting, Ledger, flash_estimate
from novel.gateway.budget.window import PROBE
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import FLASH_P07, W04_BLOCKS, ChapterProbe
from novel.gateway.profiles.registry import Profile, Registry
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

RUN = "FlashCheck"
ORIGIN = Versions(PROBE, "origin", 0, 0, 0, 0, 0, 0, 0)
BASIS = Versions(PROBE, "connection", 1, 0, 1, 1, 1, 1, 1)


def build(scope, n):
    require(n in (1, 2), "probe_number")
    card, values, model = ("W04", W04_BLOCKS, None) if n == 1 else ("P07", FLASH_P07, ChapterProbe)
    key = RoundKey(card)
    schema = ReplySchema(key, model)
    template = load_registry(key).resolve(key)
    receiver = Receiver(card, "deepseek", "cn", 0, False, False)
    profile = Profile(
        scope,
        PROBE,
        key,
        schema.route,
        receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        template.digest,
        sha256(schema.output_format.encode()).hexdigest(),
        FLASH,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )
    blocks = tuple(
        Block(slot, text, RecordRef(PROBE, "自拟", i, 1))
        for i, (slot, text) in enumerate(values, 1)
    )
    request = Request(PROBE, RUN, n, card, BASIS, dict(synthetic=values))
    return Job(request, schema, blocks, receiver, "probe", "当场", 0, 0, profile=profile)


def permit_block(job, pin):
    def check(request, block, receiver, purpose):
        if (
            request == job.request
            and block in job.blocks
            and receiver == job.receiver
            and purpose == "probe"
        ):
            return pin
        return None

    return check


def _initialize(c, versions):
    graph.create(c, PROBE, RUN, BASIS.snapshot_id)
    graph.add(
        c,
        PROBE,
        RUN,
        (
            graph.Task(1, "check", "connection", "自拟", "W04"),
            graph.Task(2, "verify", "connection", "自拟", "P07"),
        ),
        (graph.Edge(2, 1),),
    )
    return Change(BASIS, (RecordRef(PROBE, "自拟", 1, 1),), successors=(1, 2))


def _answer(n, value):
    return (
        value == "春雨"
        if n == 1
        else value == ChapterProbe(章号=1, 行动="沈禾亲手将原账册交给许川。")
    )


def _proof(service, n, packet):
    call = service.latest(n)
    require(
        call
        and call.attempt == 1
        and call.state == "complete"
        and call.input_sha256 == packet.frozen.fingerprint,
        "probe_incomplete",
    )
    saved = journal.load(service.db, call)
    require(
        saved
        and saved.status == "accepted"
        and saved.key == packet.wire.key
        and saved.fingerprint == packet.compiled.fingerprint,
        "probe_unverified",
    )
    result = saved.result
    require(
        result.model == FLASH and result.usage and result.request_id and result.status == "ok",
        "probe_metadata",
    )
    require(n == 1 or result.usage.reasoning_tokens, "thinking_unconfirmed")
    receipt = service.db.read(
        lambda c: c.execute(
            """SELECT r.receipt_id, r.committed_utc FROM receipts r
        JOIN profile_capabilities a USING(book_id,receipt_id)
        JOIN tasks t USING(book_id,task_id)
        WHERE r.book_id=? AND r.task_id=? AND r.operation='dispatch'
        AND a.packet=? AND t.state='done' AND t.result_ref=?""",
            (PROBE, n, packet.frozen.fingerprint, call.result_ref),
        ).fetchone()
    )
    require(receipt, "probe_receipt")
    return dict(
        card=saved.key.card,
        receipt=receipt[0],
        utc=receipt[1],
        model=result.model,
        backend=result.system_fingerprint,
        usage=asdict(result.usage),
        elapsed_ms=result.elapsed_ns // 1000000,
        packet=call.input_sha256,
    )


def _run(cfg, permit, registry, meter, n, send):
    service = registry.service
    job = build(service.runtime.scope, n)
    p = job.profile
    policy = meter.policies[0]
    grant = permit.grant(p, policy)
    auth = Authority(permit_block(job, grant.evidence))
    registry.freeze(p, 1)
    gw = live_gateway(
        cfg, service, auth, registry=registry, grant=grant, active=permit.active, accounting=meter
    )
    packet = gw.prepare(job)
    wire = packet.wire
    maximum = flash_estimate(wire.input_bound, wire.route.max_output)[1]
    require(
        wire.input_bound <= 12000 and wire.route.max_output <= 16000 and not wire.stream,
        "probe_limits",
    )
    print(
        json.dumps(
            dict(
                probe=n,
                card=p.key.card,
                input_bound=wire.input_bound,
                thinking=wire.route.reasoning,
                output_limit=wire.route.max_output,
                upper_nanoyuan=maximum,
            )
        ),
        flush=True,
    )
    current = meter.ledger.flash_balance(permit.window)
    if current.probe_count < n:
        if not send:
            return
        require(current.probe_count == n - 1 and service.latest(n) is None, "no_retry")
        lease = service.claim(
            n, "Flash", LogicalKey("FlashProbe.task", RUN, "root", "probe", "main", n)
        )

        def consume(c, versions, accepted, ref):
            require(
                graph.current(c, PROBE, n)["result_ref"] == ref and _answer(n, accepted.value),
                "probe_content",
            )
            return Change(
                versions, (RecordRef(PROBE, "核收", n, 1),), successors=(2,) if n == 1 else ()
            )

        delivery = gw.dispatch(
            job,
            lease,
            expected=packet.frozen.fingerprint,
            check=lambda v: _answer(n, v),
            write=consume,
        )
        registry.issue(p, packet, delivery)
    proof = _proof(service, n, packet)
    row = meter.ledger.db.read(
        lambda c: c.execute(
            "SELECT charged,usage,policy FROM model_attempts WHERE book=? AND call_id=? AND state='settled'",
            (PROBE, proof["packet"]),
        ).fetchone()
    )
    require(row and json.loads(row["usage"]) == proof["usage"], "unreconciled")
    proof.update(charged_nanoyuan=row["charged"], period=json.loads(row["policy"])["period"])
    print(json.dumps(proof), flush=True)
    return proof


def run(send):
    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = config()
    permit = Permit.read(cfg)
    runtime = build_runtime(cfg)
    with catalog_database(cfg) as catalog, book_database(cfg, PROBE) as db:
        Committer(db, runtime).accept(
            Request(PROBE, RUN, 1, "setup", ORIGIN, {}), reserved_book=PROBE, write=_initialize
        )
        registry = Registry(LeaseService(db, runtime))
        meter = Accounting(Ledger(catalog, runtime), (tariff(),), flash_window=permit.window)
        try:
            for n in (1, 2):
                _run(cfg, permit, registry, meter, n, send)
        finally:
            print(json.dumps(BudgetNotice.current(permit.window).totals(meter.ledger)), flush=True)


def main():
    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--send", action="store_true")
    action.add_argument(
        "--ack-budget-report", metavar="WARNING_ID", help="只在已向授权人转报后登记"
    )
    args = parser.parse_args()
    try:
        if args.ack_budget_report is not None:
            with session() as (permit, meter):
                BudgetNotice.current(permit.window).acknowledge(
                    meter.ledger, args.ack_budget_report
                )
        else:
            run(args.send)
    except Exception as exc:
        value = exc.args[0] if exc.args else ""
        code = (
            value if isinstance(value, str) and re.fullmatch("[a-z_]{2,45}", value) else "blocked"
        )
        print(json.dumps({"error": type(exc).__name__, "code": code}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
