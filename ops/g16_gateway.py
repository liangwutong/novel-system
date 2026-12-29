"""G16. Fixed in-project sample only, one book per layout. No default send or sign-off."""

import argparse
import json
from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import Gateways, live_gateway, replay_gateway
from novel.bootstrap.flash import ENDPOINT, require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import RecordRef, Request
from novel.core.rights import Action, Selection, Use, authorize
from novel.core.rights.policy import internal_annotation
from novel.core.runtime import LogicalKey
from novel.gateway.approval.document import Verdicts
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import FLASH_P07, W01_BLOCKS, ChapterProbe
from novel.gateway.profiles.registry import Profile, Registry, _answer
from novel.gateway.profiles.story import CASES
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.expansion import Decline, Expand, Proceed
from novel.library.processes import Processes
from novel.library.processes.protocol import Sequence, Summary
from novel.library.scenes import Answer, _blocks
from novel.library.verify import Decision, Initial, Verifier
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, External
from novel.prompts.routes import FLASH, flash
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import LeaseService

from .flash_voice import saved_delivery
from .g16_sample import RECEIVERS, prepare, workbook

_L01 = RoundKey("L01")
_STAGES = {
    "L01": {_L01: Answer},
    "L03": {RoundKey("L03", "initial"): Initial, RoundKey("L03", "verify"): Decision},
    "L02": {RoundKey("L02"): Sequence, RoundKey("L02", "merge"): Summary},
}
_PROBES = {
    "P04": (1003, *CASES[RoundKey("P04"), ()], "L01"),
    "W01": (1001, W01_BLOCKS, Verdicts, "L01"),
    "P07": (1002, FLASH_P07, ChapterProbe, "L02"),
}


def _profile(service, account, key, model, *, tools=()):
    role = key.card
    probe = role in _PROBES
    host = _PROBES[role][-1] if probe else role
    receiver = replace(RECEIVERS[key.mode if role == "B03" else host], role=role)
    route = flash(key)
    schema = ReplySchema(key, model, route=route)
    scope = service.runtime.scope
    return Profile(
        scope,
        service.book,
        key,
        route,
        receiver,
        ENDPOINT,
        account,
        "probe" if probe else "summary",
        load_registry(key).resolve(key, route=route).digest,
        sha256(schema.output_format.encode()).hexdigest(),
        FLASH,
        tools=tools,
        credential_ref="novel/live/gateway/deepseek" if scope.space == "live" else None,
    )


def _probe_job(profile, head, accepted):
    book = head.book_id
    role = profile.key.card
    task, blocks, model, _ = _PROBES[role]
    run_id = "T10_" + profile.mode if role == "P04" else "G16_probes"
    req = Request(
        book, run_id, task, run_id if role == "P04" else role, head, {"mode": profile.mode}
    )
    job = Job(
        req,
        ReplySchema(profile.key, model, route=profile.route),
        tuple(Block(k, v, RecordRef(book, "自拟", n, 1)) for n, (k, v) in enumerate(blocks, 1)),
        profile.receiver,
        "probe",
        "当场",
        0,
        0,
        profile=profile,
    )
    accepted[req.fingerprint] = job
    return job


def _probe(gateways, profile, head, accepted):
    job = _probe_job(profile, head, accepted)
    req, service = job.request, gateways.service
    book, task, role = req.book_id, req.task_id, profile.key.card
    packet = gateways.prepare(job)
    fp = packet.frozen.fingerprint

    def initialize(c):
        require(graph.head(c, book) == head, "changed_edition")
        if not c.execute(
            "SELECT 1 FROM runs WHERE book_id=? AND run_id=?", (book, req.run_id)
        ).fetchone():
            graph.create(c, book, req.run_id, head.snapshot_id)
        prior = c.execute(
            "SELECT run_id,scope FROM tasks WHERE book_id=? AND task_id=?", (book, task)
        ).fetchone()
        if prior:
            require(tuple(prior) == (req.run_id, fp), "changed_probe")
        else:
            graph.add(c, book, req.run_id, (graph.Task(task, "check", head.snapshot_id, fp, role),))

    service.db.write(initialize)
    delivery = saved_delivery(gateways, job, packet)
    if delivery is None:
        key = LogicalKey(f"{book}.task", req.run_id, "source", "probe", "main", task)
        with service.heartbeat(service.claim(task, "探测", key)) as lease:
            delivery = gateways.dispatch(
                job,
                lease,
                expected=fp,
                check=lambda value: _answer(profile.key, value.model_dump_json(), book),
                write=lambda c, h, value, ref: Change(h, (RecordRef(book, "探测", task, 1),)),
            )
    meter, _ = gateways.billing(profile.key, profile)
    saved = journal.load(service.db, service.latest(task))
    settled(meter.ledger, book, fp, saved.result.usage)
    gateways.registry.issue(profile, packet, delivery)


def _preflight(scenes, sample, root):
    # Compile the actual first source batch through the production gateway before
    # spending on probes. No dispatch, leases, capability or coverage receipt.
    first = sample.batches[0]
    task = 2 * first.number
    req = replace(
        root,
        task_id=task,
        parent=1,
        request_id=f"L01_{task}",
        payload={"batch": asdict(first), "issue": ""},
    )
    selection = Selection(sample.grant, first.readable)
    job = Job(
        req,
        scenes.schema,
        _blocks(sample.book, task, first, None, ""),
        scenes.use.receiver,
        "summary",
        "原作标注",
        first.readable.last,
        0,
        chapter=first.chapter,
        scene=first.number,
        external=External(sample.reader, scenes.use, (selection,)),
        profile=scenes.profile,
    )
    return scenes.gw.prepare(job).frozen.fingerprint


def material_lookup(sample, receivers, roles, decisions, current_head):
    def lookup(req, block, who, purpose):
        if req.book_id != sample.book:
            return None
        host = req.run_id.split("_", 1)[0]
        if (
            purpose != "summary"
            or host not in receivers
            or req.expected != current_head()
            or who.role not in (host, "B03")
            or who != replace(receivers[host], role=who.role)
        ):
            return None
        src = block.source
        # Only system-built, anonymous task material from this fixed book.
        # B04 is rebuilt from the original committed attempt by Gateway._correction.
        if block.scope == "tools":
            if src != RoundKey("B03", host) or src not in decisions or who.role != "B03":
                return None
        elif block.scope == "repair":
            if (
                (src not in roles and src not in decisions)
                or src.card != who.role
                or not block.reason
            ):
                return None
        elif not (
            block.scope == "anonymous"
            and type(src) is RecordRef
            and src.book_id == sample.book
            and src.local_id == req.task_id
            and src.category
            == {"L01": "原作标注", "L03": "核验", "L02": "过程", "B03": "补读"}[who.role]
        ):
            return None
        return sample.grant.fingerprint

    return lookup


def _wire(sample, service, config, meter, permit, replay, through):
    registry = Registry(service)
    probes, roles, decisions = {}, {}, {}
    account = meter.policies[0].account
    for stage, tasks in _STAGES.items():
        for key, model in tasks.items():
            roles[key] = _profile(service, account, key, model)
        if stage != "L01":
            key = RoundKey("B03", stage)
            decisions[key] = (
                _profile(service, account, key, (Proceed, Decline)),
                _profile(service, account, key, (Proceed, Decline, Expand), tools=("扩读原作",)),
            )
        if stage == through:
            break
    for role, (_, _, model, _) in _PROBES.items():
        if (role == "W01" and through == "L01") or (role == "P07" and through != "L02"):
            continue
        key = RoundKey(role)
        probes[key] = _profile(service, account, key, model)
    accepted = {}
    pins = {}

    def lookup(req, block, who, purpose):
        if req.book_id != sample.book:
            return None
        if purpose == "probe":
            job = accepted.get(req.fingerprint)
            if job and job.receiver == who and block in job.blocks:
                return pins[job.profile]
            return None
        return material(req, block, who, purpose)

    material = material_lookup(sample, RECEIVERS, roles, decisions, lambda: head)
    authority = Authority(lookup, sample.reader)
    bindings = []
    extra = [p for pair in decisions.values() for p in pair]
    for p in (*probes.values(), *roles.values(), *extra):
        if replay is not None:
            gw = replay_gateway(
                config, service, authority, replay=replay, registry=registry, accounting=meter
            )
            pins[p] = p.fingerprint
        else:
            grant = permit.grant(p, meter.policies[0])
            gw = live_gateway(
                config,
                service,
                authority,
                registry=registry,
                grant=grant,
                active=permit.active,
                accounting=meter,
            )
            pins[p] = grant.evidence
        bindings.append((p, gw))
    gateways = Gateways(bindings)
    scenes = sample.scenes(gateways, roles[_L01])
    root = scenes._accept(sample.batches)
    head = root.expected
    return scenes, root, roles, decisions, probes, accepted, pins


def _exercise(sample, service, config, meter, permit, replay, through):
    scenes, root, roles, decisions, probes, accepted, pins = _wire(
        sample, service, config, meter, permit, replay, through
    )
    gateways, head = scenes.gw, root.expected
    registry = gateways.registry
    first = _preflight(scenes, sample, root)
    for p in pins:
        registry.freeze(p, 0, authorization=None if p.purpose == "probe" else pins[p])
    for p in probes.values():
        _probe(gateways, p, head, accepted)
    for p in roles.values():
        registry.require(p, 0)

    # B03 uses distinct modes. T10 checks their capability if expansion is requested.
    profiles = roles | decisions
    report = scenes.run()
    require(service.attempt(2, 1).input_sha256 == first, "changed_preflight")
    result = dict(
        version=sample.prepared.version,
        chapters=len(report.chapters),
        batches=len(report.annotations),
        open_actions=len(report.open),
        gaps=[(g.batch, g.reason) for g in report.gaps],
    )
    if not report.gaps and through != "L01":
        verifier = Verifier(scenes, RECEIVERS["L03"], profiles=profiles)
        audit = verifier.run(verifier.candidates())
        result.update(approved=len(audit.approved), pending=len(audit.pending))
        if through == "L02":
            paths = Processes(verifier, RECEIVERS["L02"], profiles=profiles).run()
            result.update(paths=len(paths.paths), pending_paths=len(paths.pending))
    return result


def run(cfg, window, meter, *, permit=None, replay=None, send=False, seam=False, through="L01"):
    require(type(send) is bool and type(seam) is bool and through in _STAGES, "unknown_job")
    require(
        (cfg.space == "replay" and replay is not None and permit is None)
        or (
            cfg.space == "live"
            and replay is None
            and permit is not None
            and permit.config == cfg
            and permit.window == window
            and meter.flash_window.opened
        ),
        "wrong_scope",
    )
    book = workbook(seam)
    info = {"space": cfg.space, "book": book}
    if send:
        rt = meter.ledger.runtime
        sample = prepare(cfg, window, rt.clock.utc_now, seam=seam)
        require(sample.book == book, "sample_book")
        for role in _STAGES:
            receiver = RECEIVERS[role]
            use = Use(cfg.subject, book, "summary", Action.ANNOTATE, receiver)
            if cfg.space == "live":
                if receiver.retention_seconds is None:
                    require(internal_annotation(sample.grant, use), "external_retention")
                else:
                    require(receiver.cache and receiver.retention_seconds > 0, "external_retention")
            authorize(sample.grant, use, sample.prepared.sections[0], rt.clock.utc_now())
            if role == through:
                break
        with book_database(cfg, book) as db:
            service = LeaseService(db, rt)
            info.update(_exercise(sample, service, cfg, meter, permit, replay, through))
    info["calls"] = meter.ledger.db.read(
        lambda c: [
            dict(r)
            for r in c.execute(
                """SELECT call_id,attempt,state,consumed,charged,held FROM model_attempts
            WHERE book=? ORDER BY started,call_id""",
                (book,),
            )
        ]
    )
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--seam", action="store_true")
    parser.add_argument("--through", choices=tuple(_STAGES), default="L01")
    args = parser.parse_args()
    with session() as (permit, meter):
        result = run(permit.config, permit.window, meter, permit=permit, **vars(args))
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if result.get("gaps"):
            raise SystemExit("incomplete_scenes")


if __name__ == "__main__":
    main()
