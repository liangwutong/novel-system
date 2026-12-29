"""Q01 isolated synthetic probes. Reopen by default, never retry an attempted request."""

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
from novel.gateway.dispatch import DispatchError, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import seam
from novel.gateway.probes.seam import book
from novel.gateway.profiles.registry import Profile, Registry
from novel.prompts import load_registry
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash import permit_block


def build(scope, case, prior=None):
    job = seam.sample(case, prior)
    s = job.schema
    template = (
        seam.cut_packet().template
        if case == "cut"
        else load_registry(s.key).resolve(s.key, route=s.route)
    )
    profile = Profile(
        scope,
        book(case),
        s.key,
        s.route,
        job.receiver,
        ENDPOINT,
        ACCOUNT,
        "probe",
        template.digest,
        sha256(s.output_format.encode()).hexdigest(),
        s.route.model,
        job.stream,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )
    return replace(job, profile=profile)


def _init(service, job):
    req = job.request
    b = req.book_id

    def create(c, _):
        graph.create(c, b, "Q01", "object")
        tasks = [graph.Task(1, "check", "object", "自拟", job.schema.key.card)]
        if job.schema.key == seam.CUT:
            # The length-limited attempt is never a successful task. A separate
            # request may use only its authenticated, complete sentence prefix.
            tasks.append(graph.Task(2, "check", "object", "续句", "W04"))
        graph.add(c, b, "Q01", tuple(tasks))
        return Change(
            req.expected, (RecordRef(b, "自拟", 1, 1),), successors=tuple(t.id for t in tasks)
        )

    start = Versions(b, "origin", 0, 0, 0, 0, 0, 0, 0)
    Committer(service.db, service.runtime).accept(
        Request(b, "Q01", 1, "setup", start, {}), reserved_book=b, write=create
    )


def _attempt(service, connect, job, send, *, report=True):
    req = job.request
    case, n = req.request_id, req.task_id
    gw = connect(service, job)
    gw.registry.freeze(job.profile, 1)
    packet = gw.prepare(job)
    fp = packet.frozen.fingerprint
    base = dict(
        case=case,
        packet=fp,
        mode=job.profile.route.reasoning,
        max_tokens=job.profile.route.max_output,
    )
    call = service.latest(n)
    if call is None:
        if not send:
            if gw.accounting and report:
                price = gw.accounting.policies[0].price
                print(
                    json.dumps(
                        dict(
                            base,
                            upper_nanoyuan=price.estimate(
                                packet.wire.input_bound, packet.wire.route.max_output
                            ),
                        )
                    )
                )
            return None
        lease = service.claim(
            n, "FlashSeam", LogicalKey(service.book + ".task", "Q01", "root", "seam", case, n)
        )

        def accept(c, current, accepted, ref):
            require(
                case != "cut"
                and graph.current(c, service.book, n)["result_ref"] == ref
                and seam.check(case, accepted.value),
                "seam_reply",
            )
            return Change(current, (RecordRef(service.book, "探测", n, 1),))

        try:
            with service.heartbeat(lease) as owner:
                gw.dispatch(
                    job,
                    owner,
                    expected=fp,
                    check=lambda value: seam.check(case, value),
                    write=accept,
                )
        except DispatchError as err:
            if case != "cut" or err.args != ("truncated",):
                raise
        call = service.latest(n)
    require(call and call.attempt == 1 and call.input_sha256 == fp, "seam_attempt")
    receipt = gw.committer.lookup(
        "dispatch", replace(req, payload=dict(request=req.fingerprint, packet=fp))
    )
    if case == "cut":
        require(not receipt, "cut_received")
        saved = seam.retained(service, call.result_ref)
    else:
        require(call.state == "complete" and receipt, "seam_incomplete")
        saved = journal.load(service.db, call)
        require(
            saved
            and saved.status == "accepted"
            and saved.key == job.schema.key
            and saved.fingerprint == packet.compiled.fingerprint
            and saved.result_ref == call.result_ref
            and saved.result.request_id
            and saved.result.model == job.profile.version
            and saved.result.usage
            and saved.result.reply
            and saved.result.reply.finish_reason == "stop",
            "seam_receipt",
        )
        packet.decode(job, saved.result.reply, lambda value: seam.check(case, value))
    if gw.accounting:
        result = saved.result
        amount = settled(gw.accounting.ledger, service.book, fp, result.usage)
    if gw.accounting and report:
        print(
            json.dumps(
                dict(
                    base,
                    receipt=receipt.receipt_id if receipt else None,
                    status=saved.status,
                    model=result.model,
                    backend=result.system_fingerprint,
                    finish=result.reply.finish_reason,
                    usage=asdict(result.usage),
                    charged_nanoyuan=amount,
                )
            ),
            flush=True,
        )
    return fp


def revised(service, connect, prior):
    """A new fixed continuation after a settled rejection, never a resend or reselection."""
    call, saved = seam.failed_resume(service)
    original = build(service.runtime.scope, "resume", prior)
    gateway = connect(service, original)
    packet = gateway.prepare(original)
    require(
        call.input_sha256 == packet.frozen.fingerprint
        and saved.fingerprint == packet.compiled.fingerprint
        and not gateway.committer.lookup(
            "dispatch",
            replace(
                original.request,
                payload=dict(request=original.request.fingerprint, packet=call.input_sha256),
            ),
        ),
        "resume_changed",
    )
    if gateway.accounting:
        settled(gateway.accounting.ledger, service.book, call.input_sha256, saved.result.usage)
    return build(service.runtime.scope, "resume2", prior)


def _schedule(service, job):
    req = job.request

    def create(c):
        require(graph.head(c, service.book) == req.expected, "seam_snapshot")
        old = c.execute(
            "SELECT run_id,scope FROM tasks WHERE book_id=? AND task_id=?",
            (service.book, req.task_id),
        ).fetchone()
        if old:
            require(tuple(old) == (req.run_id, req.fingerprint), "seam_changed")
        else:
            graph.add(
                c,
                service.book,
                req.run_id,
                (
                    graph.Task(
                        req.task_id, "check", req.expected.snapshot_id, req.fingerprint, "W04"
                    ),
                ),
            )

    service.db.write(create)


def exercise(case, service, connect, *, send):
    require(service.book == book(case), "seam_book")
    scope = service.runtime.scope
    start = build(scope, "cut" if case in seam.RESUMES else case)
    _init(service, start)
    if case in seam.RESUMES:
        if not _attempt(service, connect, start, False, report=False):
            require(not send, "seam_predecessor")
            print(json.dumps(dict(case=case, status="awaiting_fragment")))
            return None
        prior = service.latest(1).result_ref
        if case == "resume2":
            start = revised(service, connect, prior)
            if send:
                _schedule(service, start)
        else:
            start = build(scope, case, prior)
    return _attempt(service, connect, start, send)


def run(cases, send):
    require(len(cases) == len(set(cases)), "duplicate_exercise")
    with session() as (permit, meter):

        def connect(service, job):
            grant = permit.grant(job.profile, meter.policies[0])
            return live_gateway(
                permit.config,
                service,
                Authority(permit_block(job, grant.evidence)),
                registry=Registry(service),
                grant=grant,
                active=permit.active,
                accounting=meter,
            )

        for case in cases:
            with book_database(permit.config, book(case)) as db:
                exercise(case, LeaseService(db, meter.ledger.runtime), connect, send=send)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=(*seam.CASES, "resume2"))
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    try:
        run(args.cases, args.send)
    except Exception as exc:
        value = exc.args[0] if exc.args else ""
        code = (
            value if isinstance(value, str) and re.fullmatch("[a-z_]{2,45}", value) else "blocked"
        )
        print(json.dumps(dict(error=type(exc).__name__, code=code)))
        raise SystemExit(1) from None
