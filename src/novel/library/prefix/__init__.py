"""G11. Finish and commit the prefix-only call before building its independent comparison."""

import json
import re
from dataclasses import dataclass, field
from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.rights import Selection, Window, authorize
from novel.core.rights.policy import fingerprint, require
from novel.gateway.dispatch import Job
from novel.gateway.providers import matches_messages
from novel.library.evidence.checks import excerpts
from novel.library.selection.delivery import send
from novel.library.selection.review import bounds
from novel.prompts.compile import Block, CompileError, External, compile_prompt
from novel.prompts.compile.model import canonical

from .protocol import Check, First, Follow


@dataclass(frozen=True, slots=True)
class Comparison:
    prefix: Window
    first: First = field(repr=False)
    follow: Follow = field(repr=False)
    visible_digest: str


def _clip(owner, grant, catalog, window, stop):
    n, end = stop
    if not end:
        n -= 1
        while n >= window.first and not catalog.lines[n - 1].length:
            n -= 1
        if n < window.first:
            return None
        end = catalog.lines[n - 1].length
    before = Window(window.first, window.start, n, end)
    require(window.covers(before), "outside_prefix")
    read = owner.reader.prepare(owner.use, (Selection(grant, before),))
    # Never look at the next character in the original to decide where the first call ends.
    text = excerpts(read.citations[0])
    for para, (start, line) in reversed(text.items()):
        marks = list(
            re.finditer(r'(?:[。！？!?]+|…{2,}|\.{3,}|(?<!\d)\.(?!\d))[」』”’）】》"\]]*', line)
        )
        if marks:
            return Window(before.first, before.start, para, start + marks[-1].end())
    return None


def _visible(job, packet):
    """Check the exact provider-visible bytes against a fresh rendering of the allowed blocks."""
    clean = compile_prompt(
        job.request,
        job.schema.key,
        job.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=0,
        moment=0,
        external=job.external,
        budget=job.budget,
        output_format=job.schema.output_format,
        route=job.schema.route,
    )
    return (
        clean == packet.compiled
        and not clean.tools
        and json.loads(packet.frozen.data)["body"].encode() == packet.wire.body
        and matches_messages(packet.wire, clean)
    )


def _call(owner, grant, check, historical):
    first = check.first
    mode = "contrast" if first else "stop"
    schema, profile = owner.protocol(mode, Follow if first else First)
    book = owner.selector.book
    ref = check.ref
    # One stable stop slot per approved request. Only comparisons may see the rest of the directory.
    code = fingerprint(
        [mode, ref.request] + ([bounds(check.window), bounds(check.prefix)] if first else [])
    )
    task = (2 << 60) + int(code[:15], 16)
    head = owner.gateway.committer.current()
    req = Request(book, "L05", task, "prefix_" + code, head, {"reading": code})
    rows = [
        ("问题", "只按当前原文核对还成立的选择和限制。段号从1起，段内码点从0起含起不含止。"),
        ("已读范围", "初读可见边界" + canonical(bounds(check.prefix))),
        ("未解处", "依据号从1起，引用当轮原句编号。限制填已证事实号，不能确认的选项留空。"),
    ]
    if first:
        frozen = first.model_dump(exclude={"原句"})
        frozen["原句位置"] = [bounds(q.window()) for q in first.原句]
        rows[2] = (
            "未解处",
            "去向号及关联去向对应初读可选去向，初读未列的变化可不填关联编号。依据号从1起，对应截点后新增依据。证据不明则保留疑问。",
        )
        rows.append(("初读结果", canonical(frozen)))
    blocks = tuple(
        Block(slot, text, RecordRef(book, "停读", task, i), "anonymous")
        for i, (slot, text) in enumerate(rows, 1)
    )
    external = External(owner.reader, owner.use, (Selection(grant, check.window),))
    job = Job(
        req,
        schema,
        blocks,
        owner.use.receiver,
        "summary",
        "原作连读",
        0,
        0,
        external=external,
        budget=owner.budget,
        profile=profile,
        optional=True,
    )
    require(owner.display(ref.request, ref) == grant, "reading_permission")
    packet = owner.gateway.prepare(job)
    if not _visible(job, packet):
        return None
    if not first:
        prior = owner.selector.db.read(
            lambda c: c.execute(
                "SELECT scope FROM tasks WHERE book_id=? AND task_id=?", (book, task)
            ).fetchone()
        )
        if prior and prior["scope"] != packet.frozen.fingerprint:
            return None
        if not prior and owner.selector.db.read(
            lambda c: c.execute(
                """SELECT 1 FROM learning_windows WHERE book_id=? AND candidate=? AND role='L06'
                   AND mode IN ('batch','merge','contrast') LIMIT 1""",
                (book, ref.number),
            ).fetchone()
        ):
            # Re-entering after an ordinary reading cannot manufacture a new first impression.
            return None
    value = send(owner.gateway, job, check, historical=historical, packet=packet)
    # G13 keeps only the verified first message's hash, never the later reading.
    return value, sha256(packet.compiled.user.encode()).hexdigest()


def compare(owner, ref, windows, stop, catalog, grant, historical):
    """Unprovable context downgrades to ordinary selection. Authority failures still propagate."""
    if len(windows) != 1:
        return None
    full = windows[0]
    if catalog.lines[full.first - 1].gap_before:
        return None
    authorize(grant, owner.use, full, owner.reader.now())
    owner.reader.authority.require_active((grant,))
    prefix = _clip(owner, grant, catalog, full, stop)
    if not prefix:
        return None
    try:
        initial = _call(owner, grant, Check(ref, catalog, prefix, prefix), historical)
        if not initial:
            return None
        first, visible_digest = initial
        later = _call(owner, grant, Check(ref, catalog, full, prefix, first), historical)
    except CompileError as err:
        if str(err) != "split_required":
            raise
        return None
    return Comparison(prefix, first, later[0], visible_digest) if later else None
