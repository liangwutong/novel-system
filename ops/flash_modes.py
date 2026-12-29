"""Q01. Fixed synthetic W04 stream probes. Cannot accept book text or switch endpoints."""

import argparse
import json
import re
from dataclasses import asdict, replace

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef, Request
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.registry import Registry
from novel.gateway.schema import ReplySchema
from novel.prompts import load_registry
from novel.prompts.routes import flash
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import BASIS, ORIGIN, build, permit_block

BOOK = "FlashStream"
RUN = "Q01"
SNAP = replace(BASIS, book_id=BOOK)


def stream_job(scope, n):
    require(n in (1, 2), "mode")
    base = build(scope, 1)
    key = base.schema.key
    route = flash(key, thinking=n == 2)
    template = load_registry().resolve(key, route=route)
    profile = replace(
        base.profile, book_id=BOOK, stream=True, route=route, template=template.digest
    )
    blocks = tuple(
        replace(b, source=RecordRef(BOOK, "自拟", i, 1)) for i, b in enumerate(base.blocks, 1)
    )
    return replace(
        base,
        request=Request(BOOK, RUN, n, f"stream{n}", SNAP, dict(mode=route.reasoning)),
        schema=ReplySchema(key, route=route),
        profile=profile,
        stream=True,
        blocks=blocks,
    )


def _initialize(c, versions):
    graph.create(c, BOOK, RUN, SNAP.snapshot_id)
    graph.add(
        c,
        BOOK,
        RUN,
        tuple(graph.Task(i, "check", SNAP.snapshot_id, "自拟", "W04") for i in (1, 2)),
        (graph.Edge(2, 1),),
    )
    return Change(SNAP, (RecordRef(BOOK, "自拟", 1, 1),), successors=(1, 2))


def run(send):
    with session() as (permit, meter), book_database(permit.config, BOOK) as db:
        runtime = meter.ledger.runtime
        service = LeaseService(db, runtime)
        Committer(db, runtime).accept(
            Request(BOOK, RUN, 1, "setup", replace(ORIGIN, book_id=BOOK), {}),
            reserved_book=BOOK,
            write=_initialize,
        )
        registry = Registry(service)
        for n in (1, 2):
            job = stream_job(runtime.scope, n)
            p = job.profile
            grant = permit.grant(p, meter.policies[0])
            gw = live_gateway(
                permit.config,
                service,
                Authority(permit_block(job, grant.evidence)),
                registry=registry,
                grant=grant,
                active=permit.active,
                accounting=meter,
            )
            registry.freeze(p, 1)
            packet = gw.prepare(job)
            fp = packet.frozen.fingerprint
            call = service.latest(n)
            if call is None:
                print(
                    json.dumps(
                        dict(
                            stream=True,
                            mode=p.route.reasoning,
                            upper_nanoyuan=grant.policy.price.estimate(
                                packet.wire.input_bound, p.route.max_output
                            ),
                        )
                    ),
                    flush=True,
                )
                if not send:
                    continue
                lease = service.claim(
                    n, "Q01", LogicalKey("Q01.task", RUN, "root", "stream", "main", n)
                )

                def consume(c, versions, accepted, ref, n=n):
                    require(
                        accepted.value == "春雨" and graph.current(c, BOOK, n)["result_ref"] == ref
                    )
                    return Change(
                        versions,
                        (RecordRef(BOOK, "流式", n, 1),),
                        successors=(2,) if n == 1 else (),
                    )

                delivery = gw.dispatch(
                    job, lease, expected=fp, check=lambda text: text == "春雨", write=consume
                )
                registry.issue(p, packet, delivery)
                call = service.latest(n)
            require(
                call and call.state == "complete" and call.input_sha256 == fp, "stream_incomplete"
            )
            saved = journal.load(db, call)
            require(
                saved
                and saved.status == "accepted"
                and saved.result.model == p.route.model
                and saved.result.reply.content == "春雨"
                and saved.result.reply.finish_reason == "stop",
                "stream_reply",
            )
            row = db.read(
                lambda c, fp=fp, p=p: c.execute(
                    "SELECT receipt_id FROM profile_capabilities WHERE book_id=? AND packet=? AND profile=?",
                    (BOOK, fp, p.fingerprint),
                ).fetchone()
            )
            require(row, "stream_receipt")
            usage = saved.result.usage
            amount = settled(meter.ledger, BOOK, fp, usage)
            print(
                json.dumps(
                    dict(
                        probe=n,
                        mode=p.route.reasoning,
                        stream=True,
                        receipt=row[0],
                        packet=fp,
                        usage=asdict(usage),
                        model=saved.result.model,
                        backend=saved.result.system_fingerprint,
                        charged_nanoyuan=amount,
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true")
    try:
        run(parser.parse_args().send)
    except Exception as exc:
        value = exc.args[0] if exc.args else ""
        code = (
            value if isinstance(value, str) and re.fullmatch("[a-z_]{2,45}", value) else "blocked"
        )
        print(json.dumps({"error": type(exc).__name__, "code": code}))
        raise SystemExit(1) from None
