"""Q02. Three separately metered requests, bound to a finite read-only lookup."""

import argparse
import json
import os
import re
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import lookup, tools
from novel.gateway.profiles.registry import Profile, Registry
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import permit_block

RUN = "Q02"


def setup(service):
    b = service.book
    snap = Versions(b, "tools", 1, 0, 1, 1, 1, 1, 1)
    origin = Versions(b, "origin", 0, 0, 0, 0, 0, 0, 0)

    def create(c, versions):
        graph.create(c, b, RUN, snap.snapshot_id)
        graph.add(
            c,
            b,
            RUN,
            tuple(graph.Task(i, "check", snap.snapshot_id, "只读", "Q02") for i in (1, 2, 3)),
            (graph.Edge(2, 1), graph.Edge(3, 2)),
        )
        return Change(snap, (RecordRef(b, "自拟", 1, 1),), successors=(1, 2, 3))

    Committer(service.db, service.runtime).accept(
        Request(b, RUN, 1, "setup", origin, {}), reserved_book=b, write=create
    )
    return snap


def plan(service, snap, scenario, n):
    history = lookup.committed(service, scenario, n - 1)
    turn = lookup.Turn(scenario, history)
    receiver = Receiver("Q02", "deepseek", "cn", 0, False, False)
    scope = service.runtime.scope
    p = Profile(
        scope,
        service.book,
        turn.key,
        turn.route,
        receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        turn.template.digest,
        sha256(b"").hexdigest(),
        turn.route.model,
        tools=lookup.PERMITTED,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )
    req = Request(service.book, RUN, n, f"tool{n}", snap, dict(body=sha256(turn.body).hexdigest()))
    return Job(
        req,
        turn,
        turn.blocks(service.book),
        receiver,
        "probe",
        "自拟",
        0,
        0,
        tools=p.tools,
        profile=p,
    )


def execute(gw, job, *, send):
    service = gw.service
    book = service.book
    n = job.request.task_id
    gw.registry.freeze(job.profile, 1)
    packet = gw.prepare(job)
    fp = packet.frozen.fingerprint
    call = service.latest(n)
    if call is None:
        if not send:
            return None
        lease = service.claim(n, "Q02", LogicalKey(book + ".task", RUN, "root", "tools", "main", n))

        def consume(c, versions, accepted, ref):
            require(
                graph.current(c, book, n)["result_ref"] == ref
                and accepted.kind == ("tool" if n < 3 else "text"),
                "lookup_outcome",
            )
            return Change(
                versions, (RecordRef(book, "工具", n, 1),), successors=(n + 1,) if n < 3 else ()
            )

        gw.dispatch(job, lease, expected=fp, check=None, write=consume)
        call = service.latest(n)
    require(call and call.input_sha256 == fp, "tool_changed")
    result = lookup.committed(service, job.schema.scenario, n)[-1]
    if gw.accounting:
        fee = settled(gw.accounting.ledger, book, fp, result.usage)
        print(
            json.dumps(
                dict(
                    scenario=job.schema.scenario,
                    step=n,
                    packet=fp,
                    finish=result.reply.finish_reason,
                    input=result.usage.prompt_tokens,
                    output=result.usage.completion_tokens,
                    hit=result.usage.cached_tokens,
                    charged_nanoyuan=fee,
                )
            ),
            flush=True,
        )
    return result


def run(scenario, send):
    require(scenario in tools.SCENARIOS and os.environ.get("NOVEL_EXECUTION") == "live")
    with session() as (permit, meter), book_database(permit.config, lookup.book(scenario)) as db:
        service = LeaseService(db, meter.ledger.runtime)
        snap = setup(service)
        registry = Registry(service)
        for n in (1, 2, 3):
            job = plan(service, snap, scenario, n)
            grant = permit.grant(job.profile, meter.policies[0])
            gw = live_gateway(
                permit.config,
                service,
                Authority(permit_block(job, grant.evidence)),
                registry=registry,
                grant=grant,
                active=permit.active,
                accounting=meter,
            )
            if execute(gw, job, send=send) is None:
                return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=tools.SCENARIOS)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    try:
        run(args.scenario, args.send)
    except Exception as exc:
        value = exc.args[0] if exc.args else ""
        code = (
            value if isinstance(value, str) and re.fullmatch("[a-z_]{2,45}", value) else "blocked"
        )
        print(json.dumps({"error": type(exc).__name__, "code": code}))
        raise SystemExit(1) from None
