"""R01. Test only fixed synthetic readings. Do not grant a writing capability."""

import argparse
import json
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import session
from novel.core.material import RecordRef
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import context
from novel.gateway.profiles.registry import Registry
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from . import flash_objects, flash_receipts
from .flash import permit_block


def build(scope, case):
    return flash_objects.bind(scope, context.sample(case))


def observe(gateway, job):
    case = job.request.request_id
    require(context.matches(job), "wrong_context")
    packet = gateway.prepare(job)
    user = json.loads(packet.wire.body)["messages"][-1]["content"]
    positions = context.locate(case, user)
    row = flash_receipts._probe(
        gateway, job, lambda value: context.check(case, value), capability=False
    )
    return dict(
        case=case,
        **row,
        positions=positions,
        user_chars=len(user),
        material=sha256(user.encode()).hexdigest(),
        input_bound=packet.wire.input_bound,
        window=job.profile.route.window,
    )


def exercise(gateway, job, send):
    service = gateway.service
    case = job.request.request_id
    require(context.matches(job), "wrong_context")
    gateway.registry.freeze(job.profile, 1)
    packet = gateway.prepare(job)
    context.locate(case, json.loads(packet.wire.body)["messages"][-1]["content"])
    if service.latest(1) is None:
        if not send:
            return dict(
                case=case,
                input_bound=packet.wire.input_bound,
                max_output=job.profile.route.max_output,
                upper_nanoyuan=gateway.accounting.policies[0].price.estimate(
                    packet.wire.input_bound, job.profile.route.max_output
                ),
            )

        def consume(c, version, accepted, ref):
            require(
                graph.current(c, service.book, 1)["result_ref"] == ref
                and context.check(case, accepted.value),
                "context_fact",
            )
            return Change(version, (RecordRef(service.book, "核收", 1, 1),))

        lease = service.claim(1, "R01", LogicalKey("R01.task", "R01", "root", "object", "main", 1))

        def verify(value):
            matched = context.check(case, value)
            if not matched:
                # A diagnostic category only. Rejected output stays outside all records.
                print(
                    json.dumps({"case": case, "mismatch": context.mismatch(case, value)}),
                    flush=True,
                )
            return matched

        with service.heartbeat(lease) as owner:
            gateway.dispatch(
                job,
                owner,
                expected=packet.frozen.fingerprint,
                check=verify,
                write=consume,
            )
    row = observe(gateway, job)
    return {k: row[k] for k in ("case", "mode", "usage", "charged_nanoyuan", "positions")}


def run(cases, send):
    require(
        cases and len(set(cases)) == len(cases) and set(cases) <= set(context.CASES), "bad_batch"
    )
    with session() as (permit, meter):
        for case in cases:
            job = build(meter.ledger.runtime.scope, case)
            grant = permit.grant(job.profile, meter.policies[0])
            with book_database(permit.config, job.request.book_id) as db:
                service = LeaseService(db, meter.ledger.runtime)
                flash_objects.init(service, job)
                gateway = live_gateway(
                    permit.config,
                    service,
                    Authority(permit_block(job, grant.evidence)),
                    registry=Registry(service),
                    grant=grant,
                    active=permit.active,
                    accounting=meter,
                )
                print(json.dumps(exercise(gateway, job, send)), flush=True)


def _tier(mode, attempted):
    # A shorter round, even a failed or partial one, precludes certification at a larger size.
    for tier in reversed(context.TIERS):
        if tier == "long" or any(
            attempted(c)
            for c in context.CASES
            if c.startswith(mode + "_") and c.endswith("_" + tier)
        ):
            return tier


def read_trial():
    with flash_receipts.reading() as (permit, meter, service_for, connect):
        scope = meter.ledger.runtime.scope
        # Re-use original Q receipts. Their costs are not additional R01 spend.
        source = {
            k: flash_receipts._collect(k, scope, service_for, connect)
            for k in ("Q01", "Q02", "Q03")
        }
        rows = []
        for mode in ("write", "think", "extract", "audit"):

            def attempted(c):
                book = context.book(c)
                if not (permit.config.book_dir(book) / "book.sqlite3").is_file():
                    return False
                with service_for(book) as svc:
                    return svc.latest(1) is not None

            tier = _tier(mode, attempted)
            for case in context.CASES:
                if case.startswith(mode + "_") and case.endswith("_" + tier):
                    job = build(scope, case)
                    with service_for(job.request.book_id) as service:
                        rows.append(observe(connect(service, job), job))
        all_rows = [*rows, *(r for group in source.values() for r in group)]
        require(len({r["response_hash"] for r in all_rows}) == len(all_rows), "reused_response")
        trial = flash_receipts.summary("R01", permit, meter, all_rows)
        trial["receipts"] = rows
        trial["business"] = summarize(rows, source)
        return trial


def summarize(rows, source):
    from .tasks.manifest import digest

    result = {}
    for mode in ("write", "think", "extract", "audit"):
        group = [r for r in rows if r["case"].startswith(mode + "_")]
        tiers = {r["case"].split("_")[-1] for r in group}
        require(len(tiers) == 1 and tiers <= context.TIERS.keys(), "mixed_tiers")
        tier = next(iter(tiers))
        expected = [c for c in context.CASES if c.startswith(mode + "_") and c.endswith("_" + tier)]
        require(
            [r["case"] for r in group] == expected
            and len(
                {
                    (
                        r["role"],
                        r["mode"],
                        r["contract"],
                        r["template"],
                        r["stream"],
                        r["model"],
                        r["output_limit"],
                        r["window"],
                    )
                    for r in group
                }
            )
            == 1,
            "incomplete_context",
        )
        sizes = [r["usage"]["prompt_tokens"] for r in group]
        result[mode] = dict(
            tier=tier,
            tested_input=min(sizes),
            largest_observed=max(sizes),
            output_limit=group[0]["output_limit"],
            route_window=group[0]["window"],
        )
    return dict(configurations=result, prior={k: digest(rows) for k, rows in source.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=context.CASES)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    try:
        run(args.cases, args.send)
    except Exception as exc:
        code = exc.args[0] if exc.args else None
        print(
            json.dumps(
                dict(
                    error=type(exc).__name__,
                    code=code
                    if isinstance(code, str) and code.isascii() and code.isidentifier()
                    else "blocked",
                    detail=getattr(exc, "diagnostic", None),
                )
            )
        )
        raise SystemExit(1) from None
