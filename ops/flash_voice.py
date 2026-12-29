"""Run only the R03 original exercises. No book, file, message or endpoint arguments."""

import argparse
import json
import re
from contextlib import ExitStack
from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import ACCOUNT, ENDPOINT, require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.approval import Approvals, _empty
from novel.gateway.approval.document import Verdicts, envelope
from novel.gateway.dispatch import Delivery, DispatchError, Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import W01_BLOCKS, W04_BLOCKS
from novel.gateway.profiles.registry import Profile, Registry, _answer
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.prompts.routes import FLASH, flash
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from novel.writing import receive

from .voice_archive import collect, publish, single
from .voice_samples import RUNS, SEQUENCES, STUDIES, SequenceSample


def names(runs, suffix):
    return {s.key + ("_high" if high else "") + suffix: (s, high) for s, high in runs}


BASELINE = names(RUNS, "")
SEQUENCE = names(SEQUENCES, "_flow")
# Five completed trials predate the flexible T12 assignment. The repaired contest
# was already approved and written under the current one. Reuse its exact packet.
CURRENT = {("contest_flow" if k == "contest_flow" else k + "_flex"): v for k, v in SEQUENCE.items()}
BATCHES = (BASELINE, SEQUENCE, CURRENT, *(names(group, "") for group in STUDIES))
NAMES = {key: value for batch in BATCHES for key, value in batch.items()}


def digest(s):
    return sha256(s.encode()).hexdigest()


def profile(scope, book, key, purpose, thinking=None):
    stream = key.card == "W04"
    model = None if stream else Verdicts
    route = flash(key, thinking=thinking)
    template = load_registry(key).resolve(key, route=route)
    return Profile(
        scope,
        book,
        key,
        route,
        Receiver(key.card, "deepseek", "cn", 0, False, False),
        ENDPOINT,
        ACCOUNT,
        purpose,
        template.digest,
        digest(ReplySchema(key, model, route=route).output_format),
        FLASH,
        stream,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )


GATE_RULE = (
    "审阅的是给主笔的写作任务，区分要求写出的现场结果与视角人物当下已知事实。"
    "范围只能是件1两个字符，决定按独立判断选择。"
    "顶层只有条目数组。若可发送，条目中只有范围和决定，不能再填解释或其他字段，哪怕是空值。"
    "若需补证或需改写，另附原句、依据、最小处置、复查条件。逐条引用原句和依据，"
    "引证对象内分写材料别号、段号、引句。材料别号不要拼入段号。"
    "件1消息按原始换行计段，含【任务】等区块标题行。只提交规定字段。"
)


def review_rule(sample):
    rule = GATE_RULE
    if isinstance(sample, SequenceSample):
        rule += (
            "需要引用时，原句只能取自实际拟发件，材料别号限件1系统、件1消息、件1工具。"
            "现场、叙述、规则、本书原段、接缝都是件1消息中的区块，不能充当材料别号。"
            "依据可另用限制或私有依据。缺项没有原句时写空数组并指明缺在哪个区块。"
        )
    if not sample.previous:
        return rule
    return rule + (
        "这是截取前文的独立续写。既发材料只指这次试稿分支已经发送的材料。"
        "所给前文是本次首次提供。时点0就是接缝当下。"
        "区分视角人物亲历或听说的事、要在本场才发生的事和作者可自由设计的事。"
        "仍须按视角、证据和停点分别核对。引文须取所标行的一段连续原字，标点也照原样。"
    )


def review_basis(sample, packet):
    if not sample.previous:
        return sample.basis
    lines = packet.compiled.user.splitlines()
    # These coordinates accompany the actual unaltered message. Never sent to W04.
    index = "、".join(f"{n} {line[:9]}" for n, line in enumerate(lines, 1))
    return sample.basis + "\n件1消息行号索引（只定位，不作引文）\n" + index


def book_name(name, *, resample=False):
    sample, high = NAMES[name]
    material = [asdict(sample), sample.narration, review_rule(sample), W01_BLOCKS, W04_BLOCKS]
    if name.endswith("_flex"):
        material.extend(
            [
                sample.scene.instruction(sample.viewpoint),
                sample.basis,
                [(b.slot, b.text) for b in sample.blocks("sample")],
            ]
        )
    return (
        "FlashVoice_" + name + ("_second_" if resample else "_") + digest(canonical(material))[:12]
    )


def setup(service, sample, *, reading=False):
    book = service.book
    snap = Versions(book, "voice", 1, 0, 1, 1, 1, 1, 1)
    start = Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0)

    def create(c, _):
        graph.create(c, book, "R03", "voice")
        tasks = (
            graph.Task(1, "check", "voice", "自拟", "W01"),
            graph.Task(2, "check", "voice", "自拟", "W04"),
            graph.Task(3, "check", "voice", "审件", "W01"),
            graph.Task(4, "trial", "voice", "试稿", "W04", chapter=sample.scene.chapter),
        )
        graph.add(c, book, "R03", tasks)
        return Change(snap, (RecordRef(book, "自拟", 1, 1),), successors=(1, 2, 3, 4))

    initial = Request(book, "R03", 1, "setup", start, asdict(sample))
    committer = Committer(service.db, service.runtime)
    if reading:
        proof = committer.lookup("accept", initial)
        require(proof and proof.actual == snap, "changed_voice_source")
    else:
        committer.accept(initial, reserved_book=book, write=create)
    return snap


def lease(svc, n):
    return svc.claim(n, "Voice", LogicalKey("R03.task", "R03", "root", "voice", "main", n))


def closed_probe(req, p):
    w = p.key.card == "W04"
    fixed = W04_BLOCKS if w else W01_BLOCKS
    blocks = tuple(
        Block(k, v, RecordRef(req.book_id, "自拟", i, 1)) for i, (k, v) in enumerate(fixed, 1)
    )
    schema = ReplySchema(p.key, None if w else Verdicts, route=p.route)
    return Job(req, schema, blocks, p.receiver, "probe", "当场", 0, 0, stream=w, profile=p)


def saved_delivery(gw, job, packet):
    """Return a completed write or stop. No automatically repeated paid work."""
    req = job.request
    call = gw.service.latest(req.task_id)
    if call is None:
        return None
    fp = packet.frozen.fingerprint
    require(
        call.attempt == job.attempt == 1
        and call.state in ("complete", "unknown")
        and call.input_sha256 == fp,
        "trial_pending",
    )
    row = journal.load(gw.service.db, call)
    require(row, "trial_pending")
    require(
        row.status == "accepted"
        and row.key == job.schema.key
        and row.result.reply
        and row.fingerprint == packet.compiled.fingerprint
        and row.result.model == job.schema.route.model
        and row.result.usage
        and row.result.reply.finish_reason == "stop",
        "trial_unaccepted",
    )
    if call.state == "unknown":
        # Crash between journal.store and lease.receive. The same attempt must
        # re-enter Gateway._restore for metering, authorization and reconciliation.
        require(call.result_ref is None, "trial_pending")
        return None
    require(row.result_ref == call.result_ref, "trial_unaccepted")
    bound = replace(req, payload={"request": req.fingerprint, "packet": fp})
    proof = gw.committer.lookup("dispatch", bound)
    if not proof:
        # Same fingerprint and accepted journal. Gateway._restore never posts this attempt again.
        return None
    return Delivery(proof, row.fingerprint, fp)


def report(gw, job, packet):
    n = job.request.task_id
    data = dict(stage=n, packet=packet.frozen.fingerprint)
    if gw.accounting:
        call = gw.service.latest(n)
        if call is None:
            data.update(
                upper_nanoyuan=gw.accounting.policies[0].price.estimate(
                    packet.wire.input_bound, packet.wire.route.max_output
                )
            )
        else:
            usage = journal.load(gw.service.db, call).result.usage
            data.update(
                charged_nanoyuan=settled(
                    gw.accounting.ledger, gw.service.book, call.input_sha256, usage
                )
            )
    print(json.dumps(data), flush=True)


def _contest_probe(gw, source, job, packet, *, send):
    """A single new probe on the same supplement. Never reopen an approval or a writer."""
    service = gw.service
    require(
        source.book == book_name("contest_flow")
        and source.runtime is service.runtime
        and gw.accounting is not None
        and service.book == book_name("contest_flow", resample=True)
        and job.profile.purpose == "probe"
        and job.schema.key == RoundKey("W01"),
        "contest_source",
    )
    origin, usage = rejected_draft(source)
    meter = gw.accounting
    settled(meter.ledger, source.book, origin, usage)
    call = service.latest(1)
    require(
        call
        and call.state == "complete"
        and call.attempt == 1
        and call.input_sha256 == packet.frozen.fingerprint,
        "contest_probe",
    )
    failed = journal.load(service.db, call)
    require(
        failed
        and failed.key == job.schema.key
        and failed.result_ref == call.result_ref
        and failed.fingerprint == packet.compiled.fingerprint
        and failed.status == "schema_error"
        and failed.result.status == "ok"
        and failed.result.reply is None
        and failed.result.model == FLASH
        and failed.result.request_id
        and failed.result.usage
        and not gw.committer.lookup(
            "dispatch",
            replace(
                job.request, payload=dict(request=job.request.fingerprint, packet=call.input_sha256)
            ),
        ),
        "contest_probe",
    )
    settled(meter.ledger, service.book, call.input_sha256, failed.result.usage)
    for book, fp in ((source.book, origin), (service.book, call.input_sha256)):
        row = meter.ledger.db.read(
            lambda c, book=book, fp=fp: c.execute(
                "SELECT held,policy FROM model_attempts WHERE book=? AND call_id=? AND attempt=1",
                (book, fp),
            ).fetchone()
        )
        require(
            row
            and not row["held"]
            and (
                service.runtime.scope.space != "live"
                or json.loads(row["policy"])["window"] == meter.flash_window.dates
            ),
            "contest_accounting",
        )

    req = replace(
        job.request,
        task_id=5,
        request_id="step5",
        payload=dict(trial="contest_flow", rejected_draft=origin, rejected_probe=call.result_ref),
    )

    def schedule(c):
        prior = c.execute(
            "SELECT scope FROM tasks WHERE book_id=? AND run_id='R03' AND task_id=5",
            (service.book,),
        ).fetchone()
        if prior:
            require(prior[0] == req.fingerprint, "contest_changed")
        else:
            require(
                not c.execute(
                    "SELECT 1 FROM task_calls WHERE task_id<>1 UNION ALL SELECT 1 FROM send_reviews UNION ALL SELECT 1 FROM writing_candidates LIMIT 1"
                ).fetchone(),
                "contest_started",
            )
            if send:
                graph.add(
                    c,
                    service.book,
                    req.run_id,
                    (graph.Task(5, "check", req.expected.snapshot_id, req.fingerprint, "W01"),),
                )

    (service.db.write if send else service.db.read)(schedule)
    return closed_probe(req, job.profile)


def exercise(name, service, connect, *, send, resample=False, repair_source=None, observe=None):
    sample, high = NAMES[name]
    book = service.book
    require(book == book_name(name, resample=resample), "trial_source")
    if repair_source is not None:
        require(name == "contest_flow" and resample, "contest_scope")
    scope = service.runtime.scope
    require(not send or observe is None, "voice_read_only")
    snap = setup(service, sample, reading=observe is not None)
    registry = Registry(service)
    approver = Approvals(service)
    allowed = {}

    def lookup(req, block, who, purpose):
        item = allowed.get((req.task_id, who.role))
        if item:
            source, blocks, receiver, role, pin = item
            if req == source and block in blocks and who == receiver and purpose == role:
                return pin
        return None

    auth = Authority(lookup)

    def bind(p, writer=None):
        gw, pin = connect(p, service, auth, registry, approver, writer)
        authorization = None if p.purpose == "probe" else pin
        if observe is None:
            registry.freeze(p, 1, authorization=authorization)
        else:
            binding = service.db.read(lambda c: registry._binding(c, p, 1))
            require(binding and binding["authorization"] == authorization, "changed_voice_role")
        return gw, pin

    def request(n, *, branch=None):
        return Request(book, "R03", n, "step" + str(n), snap, dict(trial=name), branch=branch)

    for n, card in enumerate(("W01", "W04"), 1):
        p = profile(scope, book, RoundKey(card), "probe", high if n == 2 else None)
        gw, pin = bind(p)
        job = closed_probe(request(n), p)
        allowed[n, card] = (job.request, job.blocks, p.receiver, "probe", pin)
        packet = gw.prepare(job)
        if n == 1 and repair_source is not None:
            job = _contest_probe(gw, repair_source, job, packet, send=send)
            n = job.request.task_id
            allowed[n, card] = (job.request, job.blocks, p.receiver, "probe", pin)
            packet = gw.prepare(job)
        delivery = saved_delivery(gw, job, packet)
        if delivery is None and send:
            category = None

            def valid(value, key=p.key):
                nonlocal category
                if isinstance(value, Verdicts):
                    if len(value.条目) != 1:
                        category = "probe_count"
                    elif value.条目[0].范围 != "件1":
                        category = "probe_scope"
                    elif value.条目[0].决定 != "可发送":
                        category = "probe_review_refused"
                return _answer(key, value if isinstance(value, str) else value.model_dump_json())

            def save(c, v, accepted, ref, n=n):
                return Change(v, (RecordRef(book, "探测", n, 1),))

            with service.heartbeat(lease(service, n)) as owner:
                try:
                    delivery = gw.dispatch(
                        job, owner, expected=packet.frozen.fingerprint, check=valid, write=save
                    )
                except DispatchError as error:
                    if category and error.diagnostic == "semantic_rejection":
                        error.diagnostic = category
                    raise
        if delivery and send and service.latest(4) is None:
            # Idempotent and dated from the original receipt, even after a restart.
            registry.issue(p, packet, delivery)
        (observe or report)(gw, job, packet)

    w = profile(scope, book, sample.scene.key, "writer", high)
    r = profile(scope, book, RoundKey("W01"), "review")
    writer, wpin = bind(w)
    review, rpin = bind(r, writer)
    wr = request(4, branch="trial")
    rr = request(3)
    source = replace(wr, payload={"source": wr.fingerprint, "draft": asdict(sample.scene)})
    for dest, pin in ((w.receiver, wpin), (r.receiver, rpin)):
        allowed[4, dest.role] = (source, sample.job_blocks(wr), dest, "writer", pin)
    draft = receive.prepare(
        writer,
        wr,
        sample.scene,
        blocks=sample.blocks(book),
        receiver=w.receiver,
        reviewer=r.receiver,
        viewpoint=sample.viewpoint,
        cutoff=0,
        moment=0,
        profile=w,
    )
    packet = writer.prepare(draft.job)
    limits = Block(
        "限制", sample.limits + "\n" + review_rule(sample), RecordRef(book, "限制", 1, 1)
    )
    basis = Block(
        "私有依据", review_basis(sample, packet), RecordRef(book, "审件依据", 1, 1), "private"
    )
    blocks = (*envelope(rr, ((draft.job, packet),)), limits, basis, _empty(rr))
    allowed[3, r.receiver.role] = (rr, blocks, r.receiver, "review", rpin)
    delivered = saved_delivery(writer, draft.job, packet)
    if observe is not None:
        require(delivered, "missing_writer_receipt")
        # Recompile only the original W01 envelope. Never schedule another approval.
        prior = Job(
            rr,
            ReplySchema(r.key, Verdicts, route=r.route),
            blocks,
            r.receiver,
            "review",
            "审核",
            0,
            0,
            chapter=draft.job.chapter,
            profile=r,
            review_items=((draft.job, packet),),
        )
        observe(review, prior, review.prepare(prior))
    elif service.latest(4) is None:
        gate = approver.prepare(review, rr, (draft.job,), limits=limits, basis=basis, profile=r)
        review_packet = review.prepare(gate.job)
        verdict = saved_delivery(review, gate.job, review_packet)
        if not verdict and send:
            with service.heartbeat(lease(service, 3)) as owner:
                verdict = gate.submit(review, owner)
        report(review, gate.job, review_packet)
        if not verdict:
            report(writer, draft.job, packet)
            return None
    elif review.accounting:
        # On re-opening a completed manuscript verify the metering of the actual review too.
        call = service.latest(3)
        saved = journal.load(service.db, call)
        require(saved and saved.status == "accepted" and saved.key == r.key, "trial_review_missing")
        settled(review.accounting.ledger, book, call.input_sha256, saved.result.usage)
    # A journaled W04 has already disclosed this packet. Recheck the original
    # review receipt, never prepare another review with an empty history.
    approver.require_packet(
        draft.job.request, draft.job.chapter, draft.fingerprint, review_request=rr.request_id
    )
    if delivered is None and send:
        with service.heartbeat(lease(service, 4)) as owner:
            delivered = draft.submit(writer, owner)
    (observe or report)(writer, draft.job, packet)
    if delivered:
        return collect(writer, draft, delivered, sample, high, rr.request_id)


def rejected_draft(service):
    """Only a metered, terminal W04 rejection qualifies. Never substitute a successful trial."""
    call = service.latest(4)
    require(call and call.attempt == 1 and call.state == "complete", "no_rejected_draft")
    row = journal.load(service.db, call)
    require(
        row
        and row.key == RoundKey("W04", "trial")
        and row.status == "schema_error"
        and row.result_ref == call.result_ref
        and not row.result.reply
        and row.result.model == FLASH
        and row.result.usage
        and not service.db.read(lambda c: c.execute("SELECT 1 FROM writing_candidates").fetchone()),
        "no_rejected_draft",
    )
    Approvals(service).require_packet(
        call,
        service.db.read(lambda c: graph.current(c, service.book, 4)["chapter"]),
        call.input_sha256,
        review_request="step3",
    )
    return call.input_sha256, row.result.usage


def rejected_probe(service):
    """A failed synthetic writer probe cannot grant writer capability or approve a scene."""
    first, call = service.latest(1), service.latest(2)
    require(first and call and not service.latest(3) and not service.latest(4), "no_rejected_probe")
    for attempt, card, status in ((first, "W01", "accepted"), (call, "W04", "schema_error")):
        require(attempt.attempt == 1 and attempt.state == "complete", "no_rejected_probe")
        row = journal.load(service.db, attempt)
        require(
            row
            and row.key == RoundKey(card)
            and row.status == status
            and row.result_ref == attempt.result_ref
            and row.result.model == FLASH
            and row.result.usage
            and bool(row.result.reply) == (status == "accepted"),
            "no_rejected_probe",
        )
    require(
        not service.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM send_reviews UNION ALL SELECT 1 FROM writing_candidates LIMIT 1"
            ).fetchone()
        ),
        "no_rejected_probe",
    )
    return tuple((t.input_sha256, journal.load(service.db, t).result.usage) for t in (first, call))


def run(names, send, *, resample=(), repair_contest=False):
    if repair_contest:
        require(
            "contest_flow" in resample and (not send or list(names) == ["contest_flow"]),
            "contest_scope",
        )
    require(len(names) == len(set(names)), "duplicate_exercise")
    require(set(resample) <= set(names), "unknown_resample")
    batch = next((group for group in BATCHES if set(names) <= group.keys()), BASELINE)
    require(set(names) <= batch.keys(), "mixed_trial_versions")
    if send:
        require(not any(n.startswith("harbor_") for n in names), "archived_trial")
    with session() as (permit, meter):

        def connect(p, svc, auth, registry, approver, writer):
            grant = permit.grant(p, meter.policies[0])
            gw = live_gateway(
                permit.config,
                svc,
                auth,
                registry=registry,
                grant=grant,
                active=permit.active,
                accounting=meter,
                approval=approver,
                writer_gateway=writer,
            )
            return gw, grant.evidence

        entries = []
        for name in names:
            second = name in resample
            repair = repair_contest and name == "contest_flow"
            with ExitStack() as stack:
                source = None
                if second:
                    original = book_name(name)
                    require(
                        (permit.config.book_dir(original) / "book.sqlite3").is_file(),
                        "no_rejected_draft",
                    )
                    previous = stack.enter_context(book_database(permit.config, original))
                    source = LeaseService(previous, meter.ledger.runtime)
                    if not repair:
                        failed = (
                            (rejected_draft(source),)
                            if source.latest(4)
                            else rejected_probe(source)
                        )
                        for packet, usage in failed:
                            settled(meter.ledger, original, packet, usage)
                target = book_name(name, resample=second)
                if repair:
                    require(
                        (permit.config.book_dir(target) / "book.sqlite3").is_file(),
                        "contest_source",
                    )
                db = stack.enter_context(book_database(permit.config, target))
                svc = LeaseService(db, meter.ledger.runtime)
                entry = exercise(
                    name,
                    svc,
                    connect,
                    send=send,
                    resample=second,
                    repair_source=source if repair else None,
                )
                if entry:
                    entries.append(entry)
                    if len(names) == 1 and not send:
                        print(single(permit.config, entry), flush=True)
        if batch in (BASELINE, SEQUENCE, CURRENT) and len(entries) == len(batch):
            by_name = dict(zip(names, entries, strict=True))
            ordered = [by_name[name] for name in batch]
            print(publish(permit.config, ordered[0].book, ordered), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="+", choices=NAMES)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--repair-contest", action="store_true")
    parser.add_argument("--resample", action="append", choices=NAMES, default=[])
    args = parser.parse_args()
    try:
        run(args.names, args.send, resample=args.resample, repair_contest=args.repair_contest)
    except Exception as error:
        message = error.args[0] if error.args else None
        code = (
            message
            if isinstance(message, str) and re.fullmatch("[a-z_]{2,45}", message)
            else "blocked"
        )
        print(
            json.dumps(
                dict(
                    error=type(error).__name__, code=code, detail=getattr(error, "diagnostic", None)
                )
            )
        )
        raise SystemExit(1) from None
