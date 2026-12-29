"""One synthetic B04 object per role. No induced failure, retry or role authorization."""

import argparse
import json
import re
from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import repair
from novel.gateway.profiles.registry import Profile, Registry
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import permit_block
from .flash_objects import init


def build(scope, case):
    job, fix = repair.sample(case)
    schema = job.schema
    profile = Profile(
        scope,
        job.request.book_id,
        schema.key,
        schema.route,
        job.receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        fix.prompt.template.digest,
        sha256(schema.output_format.encode()).hexdigest(),
        schema.route.model,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )
    return replace(job, profile=profile)


def execute(gw, job, *, send):
    req, service = job.request, gw.service
    book, case = req.book_id, req.run_id
    require(book.startswith(repair.PREFIX), "format_scope")
    gw.registry.freeze(job.profile, 1)
    packet = gw.prepare(job)
    fp = packet.frozen.fingerprint
    call = service.latest(1)

    def valid(value):
        return repair.check(case, value)

    if call is None:
        if not send:
            if gw.accounting:
                amount = gw.accounting.policies[0].price.estimate(
                    packet.wire.input_bound, job.profile.route.max_output
                )
                print(json.dumps(dict(case=case, synthetic=True, packet=fp, upper_nanoyuan=amount)))
            return None
        lease = service.claim(
            1, "FlashFormat", LogicalKey(book + ".task", case, "root", "format", "main", 1)
        )

        def consume(c, versions, accepted, ref):
            require(
                graph.current(c, book, 1)["result_ref"] == ref and valid(accepted.value),
                "format_value",
            )
            return Change(versions, (RecordRef(book, "格式核收", 1, 1),))

        with service.heartbeat(lease):
            gw.dispatch(job, lease, expected=fp, check=valid, write=consume)
        call = service.latest(1)
    require(
        call and call.attempt == 1 and call.state == "complete" and call.input_sha256 == fp,
        "format_incomplete",
    )
    receipt = gw.committer.lookup(
        "dispatch", replace(req, payload={"request": req.fingerprint, "packet": fp})
    )
    saved = journal.load(service.db, call)
    require(
        receipt
        and saved
        and saved.key == job.schema.key
        and saved.status == "accepted"
        and saved.result_ref == call.result_ref
        and saved.fingerprint == packet.compiled.fingerprint
        and saved.result.status == "ok"
        and saved.result.request_id
        and saved.result.model == job.profile.version
        and saved.result.reply
        and saved.result.usage,
        "format_receipt",
    )
    # Validate the provider's actual saved answer again, including each original quotation.
    packet.decode(job, saved.result.reply, valid)
    if gw.accounting:
        fee = settled(gw.accounting.ledger, book, fp, saved.result.usage)
        print(
            json.dumps(
                dict(
                    case=case,
                    synthetic=True,
                    role=job.schema.key.card,
                    packet=fp,
                    receipt=receipt.receipt_id,
                    model=saved.result.model,
                    mode=job.profile.route.reasoning,
                    finish=saved.result.reply.finish_reason,
                    usage=asdict(saved.result.usage),
                    charged_nanoyuan=fee,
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
                execute(gw, job, send=send)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=repair.CASES)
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
