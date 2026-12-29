"""L05 selects. Book-side grants, not selection notes, authorize W04 and independent comparison."""

import json
from dataclasses import dataclass, replace
from hashlib import sha256

from pydantic import TypeAdapter

from novel.core.material.model import check
from novel.core.rights import Grant, Window
from novel.learning.compose import Composer, Link, Offer, Target, receipts
from novel.learning.receipts import Context, Ledger, Provenance
from novel.library.reading import Outcome
from novel.library.selection import Selector
from novel.library.selection.delivery import events
from novel.writing.receive import Draft

WRITER_LIMITS = (
    "只看本场获准材料。先看本书已有的口吻、人物处境和接缝。若已够用，直接继续。"
    "需要借读时，只选有助于眼前行文的完整单场对话或动作往返。"
    "同题材也要看人物与语境是否合拍，跨题材也可借读。"
    "在回避条件中点明容易带偏声口、时代或节奏的具体差异。不得外送专名、独有设定或本书计划。"
)
WRITER_GUIDE = (
    "范例不作前情。读后回到本书的口吻和接缝，依本书的世情、人物称呼和视角所知接写。"
    "让人物按自己的经历作出选择。范例的声口、设定或节奏与此处不合就放下。"
)


@dataclass(frozen=True, slots=True, repr=False)
class Access:
    example: Grant
    comparison: Grant
    compact: Window | None = None
    prohibited: tuple[str, ...] = ()


def _target(service, gateway, job, identity, ref, access, *, guided):
    if guided:
        rule = next(b for b in job.blocks if b.slot == "规则")
        job = replace(job, blocks=(*job.blocks, replace(rule, text=WRITER_GUIDE)))
    if service.profile:
        check(
            job.schema.route == gateway.route_for(job.schema.key, service.profile), "changed_writer"
        )
        job = replace(job, profile=service.profile)
    return Target(
        job,
        identity,
        (Offer(ref, access.example),),
        focus=service.focus,
        prohibited=access.prohibited,
    )


def prepare(service, run, base, topic, record):
    """Restore the original scoped question. No new selection from a changed grant."""
    desk = service.desk
    permit = desk.access(topic)
    check(
        permit and topic.scope(permit) == record["scope"] and topic.scope() == record["topic"],
        "stale_question",
    )
    raw = desk.release(topic)
    check(raw, "unapproved_question")
    identity = sha256(raw).hexdigest()
    selector = service.selector(raw)
    check(
        isinstance(selector, Selector)
        and selector.db is not run.db
        and selector.reads.identity == identity,
        "wrong_selection",
    )
    if record["packet"]:
        # A new empty anonymous store is not a recovery of the previous selection.
        check(
            any(i.mode == "select" and i.status == "accepted" for i in events(selector.db)),
            "missing_selection",
        )
    result = selector.run()
    if len(result.parts) != 1 or result.parts[0].long:
        return None
    part = result.parts[0]
    ref = part.ref
    access = service.rights(ref)
    if not access:
        return None
    gateway = run.writing
    job = base.job
    target = _target(
        service, gateway, job, identity, ref, access, guided=topic.limits.text == WRITER_LIMITS
    )

    def learned(key):
        check(
            key == identity and selector.display(key, ref) == part.reading.selections[0].grant,
            "changed_display",
        )
        selector.reader.recheck(part.reading, part.reading.fingerprint, selector.use)
        short = Outcome(part, "可用", part.windows, part.reading)
        return receipts((short,), compact={ref: access.compact} if access.compact else None)

    def context(_):
        check(desk.access(topic) == permit and service.rights(ref) == access, "changed_access")
        page = next((p for p in selector.reads.current().pages if p.ref == ref), None)
        check(page, "changed_selection")
        search = page.reading.selections[0].grant.fingerprint
        edition = selector.reads.resolve(identity, ref.version, search)
        source = Provenance(ref, page.group, edition.batch, search, access.comparison)
        return Context(topic, permit, base.scene.revision, topic.decision, (source,))

    compiler = Composer(gateway.authority, resolve=lambda *_: target, learned=learned)
    package = compiler.prepare(job.request, job.schema.key)
    if not package.links:
        return None
    packet = gateway.prepare(package.job)
    package.verify(packet)
    check(not record["packet"] or record["packet"] == packet.frozen.fingerprint, "changed_example")
    ledger = Ledger(gateway, compiler, context=context, comparison_reader=service.comparison_reader)
    pin = ledger.stage(package)
    check(pin == packet.frozen.fingerprint, "changed_example")
    service.ledger, service.package = ledger, package
    return Draft(base.scene, package.job, pin)


_link = TypeAdapter(Link)


def restore(run, base, received):
    """E05 after handoff. Rebuild the reviewed W04 disclosure, never reopen a search."""
    from novel.learning.receipts import _sources, _stops, _use

    service, gateway = run.examples, run.writing
    job = base.job
    packet = received["packet"]

    def frozen(c):
        key = (run.book, packet)
        use = _use(c, *key)
        check(
            use["task_id"] == received["task"] == job.request.task_id
            and use["attempt"] == received["attempt"] == job.attempt
            and all(reason == "index" for _, reason in _stops(c, *key)),
            "changed_writer_call",
        )
        (source,) = _sources(c, *key)
        return json.loads(use["manifest"]), source

    manifest, source = run.db.read(frozen)
    link = _link.validate_python(json.loads(source["evidence"])["link"])
    ref = link.ref
    check(service.desk.service is run.service and service.rights, "missing_study")
    access = service.rights(ref)
    check(
        access
        and link.stamp == source["display"]
        and ref.version == source["version"]
        and access.example.fingerprint == source["example"]
        and access.comparison.fingerprint == source["comparison"]
        and manifest["reading"] == received["origins"]["reading"],
        "changed_access",
    )
    # The received manifest selects the original rule set. The full package and packet
    # fingerprints below must still match, so this never grants a new disclosure.
    stamp = sha256(WRITER_GUIDE.encode()).hexdigest()
    guided = any(slot == "规则" and pin == stamp for slot, _, pin in received["origins"]["blocks"])
    target = _target(service, gateway, job, manifest["identity"], ref, access, guided=guided)
    compiler = Composer(gateway.authority, resolve=lambda *_: target, learned=lambda _: (link,))
    package = compiler.prepare(job.request, job.schema.key, approved=manifest["package"])
    draft = Draft(base.scene, package.job, packet)
    package.verify(draft._packet(gateway))
    return draft
