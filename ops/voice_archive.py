"""R03. Read back isolated W04 trials and publish only a private, local reading set."""

import json
import os
import tempfile
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from novel.bootstrap.config._paths import checked_path
from novel.core.rights.policy import fingerprint
from novel.delivery.export import bundle
from novel.gateway.dispatch import journal, require
from novel.gateway.providers.response import Usage
from novel.prompts.compile.model import canonical
from novel.prompts.routes import flash

from .voice_samples import RUNS, SEQUENCES, STUDIES, readers


@dataclass(frozen=True, slots=True)
class Entry:
    book: str
    key: str
    thinking: bool
    receipt: str
    text: str = field(repr=False)
    text_sha256: str
    packet: str
    review_request: str
    model: str
    usage: Usage
    task: int


def collect(gateway, draft, delivery, sample, thinking, review_request):
    """No transport. The selected reply must still match this exact W01 and T12 pair."""
    job = draft.job
    req = job.request
    require(
        any((sample, thinking) in group for group in (RUNS, SEQUENCES, *STUDIES))
        and draft.scene == sample.scene
        and job.viewpoint == sample.viewpoint
        and job.blocks == sample.job_blocks(req)
        and job.external is None
        and job.purpose == "writer"
        and not job.tools
        and job.schema.route == flash(sample.scene.key, thinking=thinking)
        and review_request
        and gateway.approval,
        "wrong_voice_trial",
    )
    gateway.approval.require_packet(
        req, job.chapter, draft.fingerprint, review_request=review_request
    )
    text = draft.read_trial(gateway, delivery)
    saved = journal.load(gateway.service.db, gateway.service.attempt(req.task_id, job.attempt))
    result = saved.result
    require(
        result.model == job.schema.route.model
        and result.usage
        and result.reply.finish_reason == "stop"
        and result.reply.content == text,
        "unverified_voice_reply",
    )
    return Entry(
        req.book_id,
        sample.key,
        thinking,
        delivery.receipt.receipt_id,
        text,
        sha256(text.encode()).hexdigest(),
        draft.fingerprint,
        review_request,
        result.model,
        result.usage,
        req.task_id,
    )


def single(config, entry):
    """Read-only manuscript copy. A partial set never produces a blind-comparison manifest."""
    parent = config.book_dir(entry.book)
    raw = entry.text.encode()
    if sha256(raw).hexdigest() != entry.text_sha256:
        raise ValueError("changed_voice_trial")
    folder = checked_path(parent, parent / "voice" / "single" / entry.packet)
    parts = (("正文.txt", raw),)
    if not folder.exists():
        bundle.publish(folder, parts)
        (folder / "正文.txt").chmod(0o400)
    if not bundle.same(folder, parts) or (folder / "正文.txt").stat().st_mode & 0o777 != 0o400:
        raise ValueError("changed_voice_trial")
    return folder / "正文.txt"


def publish(config, book, entries):
    """Seal one complete local reading set. The task and approval ledgers remain authoritative."""
    group = sorted(entries, key=lambda e: (e.book, e.receipt))
    if book not in {e.book for e in group} or any(
        e.text_sha256 != sha256(e.text.encode()).hexdigest() for e in group
    ):
        raise ValueError("changed_voice_trials")
    drafts = [(e.key, e.thinking, f"{e.book}/{e.receipt}", e.text) for e in group]
    packets = [
        dict(book=e.book, task=e.task, receipt=e.receipt, packet=e.packet, review=e.review_request)
        for e in group
    ]
    parent = config.book_dir(book)
    folder = checked_path(parent, parent / "voice" / fingerprint(packets))
    index = checked_path(parent, folder / "映射.json", file=True)
    public = checked_path(parent, folder / "阅读")
    order = None
    if folder.exists():
        try:
            order = json.loads(index.read_bytes())["order"]
        except (OSError, KeyError, ValueError, TypeError) as error:
            raise ValueError("changed_voice_archive") from error
    text, form, order = readers(drafts, mapping=order)
    parts = (("读本.txt", text.encode()), ("记录模板.md", form.encode()))
    raw = canonical(dict(order=order, packets=packets)).encode()
    if not folder.exists():
        folder.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
            staging = Path(temp)
            bundle.publish(staging / public.name, parts)
            for name, _ in parts:
                (staging / public.name / name).chmod(0o400)
            with (staging / index.name).open("xb") as file:
                file.write(raw)
                file.flush()
                os.fchmod(file.fileno(), 0o400)
                os.fsync(file.fileno())
            bundle._sync(staging)
            staging.rename(folder)
            bundle._sync(folder.parent)
    if (
        index.read_bytes() != raw
        or not bundle.same(public, parts)
        or any(p.stat().st_mode & 0o777 != 0o400 for p in (index, *public.iterdir()))
    ):
        raise ValueError("changed_voice_archive")
    return public
