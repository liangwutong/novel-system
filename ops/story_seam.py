"""R03/R04. Independent continuation, optionally with one licensed scene. CLI stays unassisted."""

import argparse
import json
from dataclasses import asdict, replace

from novel.bootstrap.database import book_database
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import BudgetNotice
from novel.core.material import RecordRef, Request
from novel.core.rights import Action, Receiver, Selection, Use
from novel.core.rights.policy import fingerprint
from novel.gateway.approval import _empty
from novel.gateway.approval.document import envelope
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.planning import scale
from novel.prompts import load_registry
from novel.prompts.compile import Block, External
from novel.workflow.lease import LeaseService
from novel.writing import receive
from novel.writing.examples.selection import WRITER_GUIDE

from .deepseek import session
from .flash_voice import lease, review_basis, review_rule, saved_delivery, setup
from .story_gateway import assemble, voice_roles
from .study_packages import Source
from .voice_samples import Sample

SAMPLE = Sample(
    "ferry",
    "过河",
    "沈禾",
    "长篇市井悬疑的前段，第三人称限知，跟随沈禾。接上一章最后的话意写。故事结果是约束，措辞、动作、详略和章尾写法由你决定。",
    "渡口，掌柜许川在关账，沈禾来替妹妹讨个过河的办法。两人相识多年。沈禾先前亲耳听许川答应过“我带你妹妹渡河”。"
    "黄昏时他听见船工喊“今夜开船”。刚才又听到渡口管事传来更正“渡船临时停运，客人请走东门”。",
    "消息只证明沈禾听见了，停运缘由尚不明。妹妹未在场。许川是否也听到了更正，沈禾还不知道。",
    "沈禾把原账册合上。第一条船午后就靠了岸，船钱那一格却是空的。\n许川捻着灯芯，问：“你是来讨钱的，还是来讨人的？”\n水面上，只剩下一圈一圈的涟漪。",
    receive.Scene(
        2,
        1,
        1,
        500,
        900,
        "许川等沈禾答话",
        "沈禾和许川走到东门，尚未出门",
        "沈禾回应许川，设法让他一起去东门，旧日那句承诺影响两人此刻的选择",
        "如何答话、如何周旋、两人各肯付出什么都由现场决定。人物不必复述通知或解释来历",
        trial=True,
    ),
    "人物是否从各自的消息出发做出了选择，问话和余韵是否自然接住？",
)


def exercise(carry, *, guided=False):
    sample = replace(SAMPLE, voice=SAMPLE.voice + scale.SCENE_STATE) if carry else SAMPLE
    return replace(sample, rule=sample.rule + "\n" + WRITER_GUIDE) if guided else sample


def trial(
    config,
    service,
    meter,
    *,
    permit=None,
    replay=None,
    high=False,
    carry=False,
    send=False,
    read=False,
    example: Source | None = None,
    guided=False,
):
    require(type(high) is bool and not (read and send), "trial_mode")
    sample = exercise(carry, guided=guided)
    book = service.book
    who = Receiver("W04", "deepseek", "cn", None, True, True)
    key = None
    external = None
    if example is not None:
        item = example.selection
        key = item.grant.catalog, item.bounds
        use = Use(config.subject, book, "writer", Action.EXAMPLE, who, replace(who, role="W01"))
        require(example.uses == (use,), "trial_scope")
        external = External(example.reader, use, (item,))
    require(book == identity(high, carry, example=key, guided=guided), "trial_scope")
    if external:
        # Reject inactive/partial rights before spending even a synthetic probe.
        external.reader.prepare(external.use, external.selections)
    head = setup(service, sample, reading=read)
    allowed = {}

    def lookup(req, block, who, purpose):
        bound = allowed.get((req.task_id, who.role))
        if bound:
            source, blocks, dest, role, pin = bound
            if req == source and block in blocks and who == dest and role == purpose:
                return pin
        return None

    story = assemble(
        config,
        service,
        Authority(lookup, external.reader if external else None),
        meter,
        voice_roles(who, high=high, example=external is not None),
        permit=permit,
        replay=replay,
    )
    gw = story.gateway
    w, r = story.profiles[sample.scene.key], story.profiles["W01"]

    if external:
        variant = load_registry().resolve(sample.scene.key, route=w.route, external=True)
        w = story.profiles[sample.scene.key, variant.digest]

    def pin(p):
        if permit is None:
            return p.fingerprint
        return permit.grant(p, meter.policy_for(p.route)).evidence

    # A completed R04 receipt must not trigger a fresh charge when a mode expires.
    # Any pending dispatch still passes the gateway's own capability check.
    if not external or service.latest(4) is None:
        for profile in (r, w):
            story.probe(profile, send=send)
    wr = Request(book, "R03", 4, "write", head, {}, branch="trial")
    rr = Request(book, "R03", 3, "review", head, {})
    source = replace(wr, payload={"source": wr.fingerprint, "draft": asdict(sample.scene)})
    for profile in (w, r):
        allowed[4, profile.receiver.role] = (
            source,
            sample.job_blocks(wr),
            profile.receiver,
            "writer",
            pin(profile),
        )

    draft = receive.prepare(
        gw,
        wr,
        sample.scene,
        blocks=sample.blocks(book),
        receiver=w.receiver,
        reviewer=r.receiver,
        viewpoint=sample.viewpoint,
        cutoff=0,
        moment=0,
        external=external,
        profile=w,
    )
    packet = gw.prepare(draft.job)
    require(
        all(
            part in packet.compiled.user
            for part in (sample.rule, sample.place, *sample.previous.splitlines())
        ),
        "different_trial",
    )
    used = packet.compiled.reading
    if external:
        require(
            used
            and used.selections == external.selections
            and "L08" in packet.compiled.template.parts
            and used.citations[0].quote in packet.compiled.user,
            "trial_example_changed",
        )
    limits = Block(
        "限制", sample.limits + "\n" + review_rule(sample), RecordRef(book, "限制", 1, 1)
    )
    basis = Block(
        "私有依据",
        sample.basis + "\n原作是独立范例，仅供参考写法，不属于本书事实或视角信息。"
        if external
        else review_basis(sample, packet),
        RecordRef(book, "审件依据", 1, 1),
        "private",
    )
    blocks = (*envelope(rr, ((draft.job, packet),)), limits, basis, _empty(rr))
    allowed[3, "W01"] = (rr, blocks, r.receiver, "review", pin(r))
    sent = saved_delivery(gw, draft.job, packet)
    if read:
        require(sent is not None, "trial_pending")
    if service.latest(4) is None:
        gate = gw.approval.prepare(gw, rr, (draft.job,), limits=limits, basis=basis, profile=r)
        frozen = gw.prepare(gate.job)
        verdict = saved_delivery(gw, gate.job, frozen)
        if not verdict and send:
            with service.heartbeat(lease(service, 3)) as owner:
                verdict = gate.submit(gw, owner)
        if not verdict:
            return {"state": "review_required"}
    gw.approval.require_packet(
        draft.job.request, draft.job.chapter, draft.fingerprint, review_request=rr.request_id
    )
    if sent is None and send:
        with service.heartbeat(lease(service, 4)) as owner:
            sent = draft.submit(gw, owner)
    if sent is None:
        return {"state": "writer_required"}
    text = draft.read_trial(gw, sent)
    if used:
        # T12 persists the approved reading digest in the candidate's origins.
        origins = service.db.read(
            lambda c: c.execute(
                "SELECT origins FROM writing_candidates WHERE book_id=? AND task_id=4 AND mode='trial' AND attempt=1",
                (book,),
            ).fetchone()
        )
        require(
            origins and json.loads(origins[0])["reading"] == used.fingerprint,
            "trial_example_changed",
        )
    if read:
        return text
    result = {
        "state": "accepted",
        "mode": w.route.reasoning,
        "chars": len(text),
        "packet": draft.fingerprint,
    }

    if used:
        result["source"] = dict(
            catalog=item.grant.catalog,
            bounds=asdict(item.bounds),
            grant=item.grant.fingerprint,
            reading=used.fingerprint,
            sha256=used.citations[0].sha256,
            block=next(
                i for i, b in enumerate(packet.compiled.manifest, 1) if b.scope == "external"
            ),
            status="pending",
        )
    return result


def identity(high, carry=False, *, example=None, guided=False):
    # The optional H15 instruction is part of the sample hash, never an edit to a prior trial.
    require(type(guided) is bool and (not guided or example is not None), "trial_scope")
    material = [asdict(exercise(carry, guided=guided)), high]
    if example is not None:
        catalog, bounds = example
        material.extend(["R04", catalog, asdict(bounds)])
    return "DeepSeekVoice_" + fingerprint(material)[:32]


def compare_trial(
    config,
    service,
    meter,
    *,
    prepared,
    comparison: Source,
    example: Source,
    guided=False,
    high=False,
    carry=False,
    permit=None,
    replay=None,
):
    """Reopen the exact T12 draft. C05 leads are not a C08 clearance or a quality score."""
    from novel.core.material import Domain, Kind, TextVersion
    from novel.core.material import Source as Origin
    from novel.library.fingerprint import compare
    from novel.storage.material import LocalMaterialStore

    shown = example.selection
    other = comparison.selection
    grant = other.grant
    use = Use(config.subject, service.book, grant.purpose, Action.COMPARE)
    require(
        use in comparison.uses
        and grant.catalog == prepared.version == shown.grant.catalog
        and grant.evidence == prepared.manifest.evidence == shown.grant.evidence
        and other.bounds.covers(shown.bounds),
        "trial_comparison",
    )
    selected = Selection(grant, shown.bounds)
    comparison.reader.prepare(use, (selected,))
    text = trial(
        config,
        service,
        meter,
        example=example,
        guided=guided,
        high=high,
        carry=carry,
        permit=permit,
        replay=replay,
        read=True,
    )
    store = LocalMaterialStore(config.book_dir(service.book), service.book)
    origin = Origin(
        Domain.CANDIDATE, service.book, 4, exercise(carry, guided=guided).scene.revision, "trial"
    )
    draft = TextVersion.load(
        store, *(store.put(origin, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    return tuple(
        dict(
            kind=h.kind,
            size=h.size,
            trial=[asdict(s) for s in h.local[0].spans],
            source=[asdict(s) for s in h.external.spans],
        )
        for h in compare(draft, prepared, comparison.reader, use, selected)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--high", action="store_true")
    parser.add_argument("--carry", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--send", action="store_true")
    mode.add_argument("--read", action="store_true")
    args = parser.parse_args()
    with session() as (permit, meter):
        try:
            with book_database(permit.config, identity(args.high, args.carry)) as db:
                svc = LeaseService(db, meter.ledger.runtime)
                result = trial(permit.config, svc, meter, permit=permit, **vars(args))
                print(result if args.read else json.dumps(result))
        except DispatchError as exc:
            print(json.dumps({"error": str(exc), "diagnostic": exc.diagnostic}))
            raise SystemExit(1) from None
        finally:
            print(json.dumps(BudgetNotice.current(permit.window).totals(meter.ledger)))


if __name__ == "__main__":
    main()
