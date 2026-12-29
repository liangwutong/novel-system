"""Single independent synthetic object. No source path, arbitrary text or fallback model."""

import argparse
import json
import re
from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef, Request, Versions
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import objects
from novel.gateway.profiles.registry import Profile, Registry
from novel.prompts import load_registry
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import permit_block


def build(scope, case):
    b = objects.book(case)
    run = "Q02" if case in objects.Q02 else "Q03"
    snap = Versions(b, "object", 1, 0, 1, 1, 1, 1, 1)
    base = objects.job(case, Request(b, run, 1, "probe", snap, dict(case=case)))
    return bind(scope, base)


def bind(scope, base):
    b = base.request.book_id
    key = base.schema.key
    route = base.schema.route
    template = load_registry(key).resolve(key, route=route)
    p = Profile(
        scope,
        b,
        key,
        route,
        base.receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        template.digest,
        sha256(base.schema.output_format.encode()).hexdigest(),
        route.model,
        stream=base.stream,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )
    return replace(base, profile=p)


def init(service, job):
    req = job.request
    b, run = req.book_id, req.run_id

    def attach(c, v):
        graph.create(c, b, run, req.expected.snapshot_id)
        graph.add(c, b, run, (graph.Task(1, "check", "object", "自拟", job.schema.key.card),))
        return Change(req.expected, (RecordRef(b, "自拟", 1, 1),), successors=(1,))

    origin = Versions(b, "origin", 0, 0, 0, 0, 0, 0, 0)
    Committer(service.db, service.runtime).accept(
        Request(b, run, 1, "setup", origin, {}), reserved_book=b, write=attach
    )


def exercise(gw, job, case, send):
    service = gw.service
    book = service.book
    p = job.profile
    gw.registry.freeze(p, 1)
    packet = gw.prepare(job)
    fp = packet.frozen.fingerprint
    call = service.latest(1)
    if call is None:
        if gw.accounting:
            amount = gw.accounting.policies[0].price.estimate(
                packet.wire.input_bound, p.route.max_output
            )
            print(
                json.dumps(
                    dict(
                        case=case,
                        input_bound=packet.wire.input_bound,
                        mode=p.route.reasoning,
                        upper_nanoyuan=amount,
                    )
                ),
                flush=True,
            )
        if not send:
            return
        lease = service.claim(
            1,
            "FlashObject",
            LogicalKey(book + ".task", job.request.run_id, "root", "object", "main", 1),
        )

        def consume(c, versions, accepted, ref):
            require(
                graph.current(c, book, 1)["result_ref"] == ref
                and objects.check(case, accepted.value),
                "object_content",
            )
            return Change(versions, (RecordRef(book, "核收", 1, 1),))

        def valid(value):
            return objects.check(case, value)

        delivery = gw.dispatch(job, lease, expected=fp, check=valid, write=consume)
        gw.registry.issue(p, packet, delivery)
        call = service.latest(1)
    require(call and call.state == "complete" and call.input_sha256 == fp, "object_incomplete")
    saved = journal.load(service.db, call)
    require(
        saved
        and saved.status == "accepted"
        and saved.result.model == p.route.model
        and saved.fingerprint == packet.compiled.fingerprint
        and objects.answer(case, saved.result.reply.content),
        "object_answer",
    )
    row = service.db.read(
        lambda c: c.execute(
            "SELECT receipt_id FROM profile_capabilities WHERE book_id=? AND packet=? AND profile=?",
            (book, fp, p.fingerprint),
        ).fetchone()
    )
    require(row, "object_receipt")
    if gw.accounting:
        usage = saved.result.usage
        amount = settled(gw.accounting.ledger, book, fp, usage)
        print(
            json.dumps(
                dict(
                    case=case,
                    packet=fp,
                    receipt=row[0],
                    usage=asdict(usage),
                    charged_nanoyuan=amount,
                )
            ),
            flush=True,
        )
    return fp


def run(cases, send):
    with session() as (permit, meter):
        for case in cases:
            job = build(meter.ledger.runtime.scope, case)
            with book_database(permit.config, job.request.book_id) as db:
                service = LeaseService(db, meter.ledger.runtime)
                init(service, job)
                grant = permit.grant(job.profile, meter.policies[0])
                gw = live_gateway(
                    permit.config,
                    service,
                    Authority(permit_block(job, grant.evidence)),
                    registry=Registry(service),
                    grant=grant,
                    active=permit.active,
                    accounting=meter,
                )
                exercise(gw, job, case, send)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=objects.CASES)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    try:
        run(args.cases, args.send)
    except Exception as exc:
        value = exc.args[0] if exc.args else ""
        code = (
            value if isinstance(value, str) and re.fullmatch("[a-z_]{2,45}", value) else "blocked"
        )
        print(json.dumps({"error": type(exc).__name__, "code": code}))
        raise SystemExit(1) from None
