"""R03. Rebuild the six actual packets and check the sealed blind reading."""

import json
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from novel.bootstrap.dispatch import live_gateway
from novel.bootstrap.flash import require
from novel.core.rights.policy import fingerprint
from novel.gateway.approval.document import verified
from novel.gateway.dispatch import journal
from novel.gateway.profiles.registry import _answer
from novel.gateway.schema import Accepted
from novel.prompts.compile.model import canonical

from . import flash_receipts as flash
from . import flash_voice as voice
from .voice_samples import readers


def observe(gateway, job, packet):
    service = gateway.service
    p = job.profile
    if job.purpose == "probe":
        return flash._probe(
            gateway,
            job,
            lambda x: _answer(p.key, x if isinstance(x, str) else x.model_dump_json()),
            capability=True,
        )
    cap = gateway.registry.require(p, 1)
    done = voice.saved_delivery(gateway, job, packet)
    require(done and done.receipt.actual == job.request.expected, "unselected_voice")
    call = service.latest(job.request.task_id)
    saved = journal.load(service.db, call)
    result = saved.result
    require(
        result.request_id
        and result.status == "ok"
        and not result.reply.refusal
        and not result.reply.tool_calls,
        "incomplete_voice",
    )
    require(
        (result.usage.reasoning_tokens or 0) > 0
        if p.route.reasoning != "off"
        else not result.usage.reasoning_tokens,
        "wrong_voice_mode",
    )
    if job.purpose == "review":
        accepted = packet.decode(job, result.reply, lambda x: verified(job, x))
        require(
            isinstance(accepted, Accepted) and accepted.value.条目[0].决定 == "可发送", "unapproved"
        )
    amount, period, started = flash._cost(gateway, job, packet, result.usage)
    require(cap.issued <= started < cap.expires, "unproved_mode")
    return dict(
        space=p.scope.space,
        receipt=done.receipt.receipt_id,
        profile=p.fingerprint,
        template=p.template,
        role=p.key.card,
        variant=p.key.mode,
        mode=p.route.reasoning,
        model=result.model,
        output_limit=p.route.max_output,
        stream=p.stream,
        request_hash=sha256(packet.wire.body).hexdigest(),
        response_hash=sha256(result.request_id.encode()).hexdigest(),
        result_ref=saved.result_ref,
        packet=packet.frozen.fingerprint,
        utc=started.isoformat(),
        until=cap.expires.isoformat(),
        finish=result.reply.finish_reason,
        period=period,
        usage=asdict(result.usage),
        charged_nanoyuan=amount,
    )


def _archive(cfg, entries):
    group = sorted(entries, key=lambda e: (e.book, e.receipt))
    packets = [
        dict(book=e.book, task=e.task, receipt=e.receipt, packet=e.packet, review=e.review_request)
        for e in group
    ]
    path = cfg.book_dir(entries[0].book) / "voice" / fingerprint(packets)
    raw = (path / "映射.json").read_bytes()
    order = json.loads(raw)["order"]
    require(raw == canonical(dict(order=order, packets=packets)).encode(), "changed_mapping")
    drafts = [(e.key, e.thinking, f"{e.book}/{e.receipt}", e.text) for e in group]
    text, _, _ = readers(drafts, mapping=order)
    content = text.encode()
    require((path / "阅读" / "读本.txt").read_bytes() == content, "changed_manuscript")
    return sha256(content).hexdigest()


def read_trial():
    entries = []
    rows = []
    samples = {}
    with flash.reading() as (permit, meter, service_for, _):

        def connect(p, svc, auth, registry, approver, writer):
            grant = permit.grant(p, meter.policies[0])
            return live_gateway(
                permit.config,
                svc,
                auth,
                registry=registry,
                grant=grant,
                active=permit.active,
                accounting=meter,
                approval=approver,
                writer_gateway=writer,
            ), grant.evidence

        for name, (sample, high) in voice.CURRENT.items():
            second = name == "contest_flow"
            with ExitStack() as stack:
                original = (
                    stack.enter_context(service_for(voice.book_name(name))) if second else None
                )
                svc = stack.enter_context(service_for(voice.book_name(name, resample=second)))

                def check(gw, job, packet, name=name):
                    rows.append(
                        dict(
                            case=f"{name}_{job.purpose}_{job.schema.key.card}",
                            **observe(gw, job, packet),
                        )
                    )

                entry = voice.exercise(
                    name,
                    svc,
                    connect,
                    send=False,
                    resample=second,
                    repair_source=original,
                    observe=check,
                )
                require(entry and entry.thinking == high, "missing_voice")
                entries.append(entry)
                samples[name] = dict(
                    assignment=fingerprint(asdict(sample)),
                    manuscript=entry.text_sha256,
                    context=fingerprint([(b.slot, b.text) for b in sample.blocks(entry.book)]),
                    thinking=high,
                    chars=len(entry.text),
                )
        reading = _archive(permit.config, entries)
        notes = Path(__file__).resolve().parents[1] / "contracts/voice-current.md"
        report = notes.read_text()
        require(
            reading in report and all(f"稿件 {i:02}" in report for i in range(1, len(entries) + 1)),
            "missing_reading",
        )
        require(len({r["response_hash"] for r in rows}) == len(rows), "reused_response")
        return dict(
            flash.summary("R03", permit, meter, rows),
            business=dict(
                samples=samples, reading=reading, analysis=sha256(report.encode()).hexdigest()
            ),
        )
