"""Serial book bindings. No CLI, material grant, automatic send or authorization fallback."""

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256

from novel.bootstrap.deepseek import Permit
from novel.bootstrap.dispatch import Gateways, live_gateway, replay_gateway
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import settled
from novel.core.material import RecordRef, Request
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey
from novel.gateway.approval import Approvals
from novel.gateway.approval.document import Verdicts
from novel.gateway.budget import Price
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import (
    FLASH_P07,
    W01_BLOCKS,
    W04_BLOCKS,
    ChapterProbe,
    writer_probe,
)
from novel.gateway.profiles.registry import Profile, ProfileError, Registry, _answer, voice_book
from novel.gateway.profiles.story import ACTIVE_CASES, probe_scope
from novel.gateway.profiles.story import CASES as STORY_PROBES
from novel.gateway.schema import ReplySchema
from novel.gateway.tools.protocol import Proceed, Read, Return
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.registry import EXTENDED_EXTRACT, OPENING_REVIEW
from novel.prompts.routes import allows, archived, current_plan, primary, streaming
from novel.storage.commit import Change
from novel.workflow import graph

from .flash_voice import saved_delivery


@dataclass(frozen=True)
class Role:
    schema: ReplySchema
    purpose: str
    receiver: Receiver
    stream: bool = False
    tools: tuple[str, ...] = ()
    external: bool = False
    addons: tuple[str, ...] = ()
    focus: str | None = None

    def profile(self, service, account, endpoint):
        key = self.schema.key
        require(
            self.receiver.role == key.card
            and (
                self.schema.route == primary(key)
                or (
                    key == RoundKey("W04", "trial")
                    and voice_book(service.book)
                    and current_plan() == "deepseek"
                    and not archived()
                    and allows(key, self.schema.route)
                )
            )
            and endpoint.provider == self.receiver.provider,
            "role_route",
        )
        template = load_registry(key).resolve(
            key,
            route=self.schema.route,
            external=self.external,
            addons=self.addons,
            focus=self.focus,
        )
        scope = service.runtime.scope
        return Profile(
            scope,
            service.book,
            key,
            self.schema.route,
            self.receiver,
            endpoint.base_url,
            account,
            self.purpose,
            template.digest,
            sha256(self.schema.output_format.encode()).hexdigest(),
            self.schema.route.model,
            stream=self.stream,
            tools=self.tools,
            credential_ref=endpoint.credential_ref,
        )


def check_holds(service, meter, *, replacing=None, restore=False):
    """An expired I03 transport remains fully reserved even after a successor wins."""
    book = service.book
    ledger = meter.ledger
    balance = ledger.balance(book)
    if not balance.held:
        require(replacing is None, "recovery_scope")
        return
    holds = ledger.db.read(
        lambda c: c.execute(
            """SELECT a.call_id,a.held,a.attempt,a.state,a.usage,b.call_id,b.state
        FROM model_attempts a LEFT JOIN model_attempts b
        ON b.book=a.book AND b.logical=a.logical AND b.attempt=a.attempt+1
        WHERE a.book=? AND a.held>0""",
            (book,),
        ).fetchall()
    )
    require(sum(v[1] for v in holds) == balance.held, "unreconciled")
    found = None
    # A reply may have been journaled just before settlement. Account for
    # every such hold only via its exact predecessor and the saved reply.
    unpaid = {
        p for p, _, n, s, u, _, _ in holds if n == 3 and s in ("active", "unknown") and u is None
    }
    restored = set()
    for pin, held, attempt, status, usage, successor, billed in holds:
        if pin in unpaid:
            continue
        require(status == "unknown" and usage is None and attempt == 2 and held > 0, "unreconciled")
        row = service.db.read(
            lambda c, pin=pin: c.execute(
                """SELECT t.task_id, v.result_ref, s.state FROM task_calls t
               JOIN verify_steps k USING(book_id,task_id)
               JOIN tasks s USING(book_id,task_id)
               LEFT JOIN verify_outputs v USING(book_id,task_id,step)
               WHERE t.book_id=? AND t.call_id=? AND k.mode='compare'""",
                (book, pin),
            ).fetchone()
        )
        require(row, "unreconciled")
        old = service.attempt(row[0], 2)
        last = service.latest(row[0])
        require(
            old
            and old.state == "unknown"
            and old.input_sha256 == old.reservation == pin
            and service.runtime.clock.utc_now() >= old.deadline
            and journal.load(service.db, old) is None,
            "unreconciled",
        )
        if pin == replacing:
            require(
                meter.replace_unknown and last == old and not row[1] and not successor,
                "recovery_scope",
            )
            found = row[0]
            continue
        require(
            successor
            and (billed == "settled" or successor in unpaid)
            and last
            and last.attempt == 3
            and last.call_id == last.reservation == last.input_sha256 == successor
            and last.state in ("complete", "unknown"),
            "unreconciled",
        )
        saved = journal.load(service.db, last)
        require(
            saved
            and saved.key == RoundKey("I03", "compare")
            and saved.status == "accepted"
            and saved.result.usage is not None
            and (
                last.state == "complete"
                and saved.result_ref == last.result_ref
                or last.state == "unknown"
                and last.result_ref is None
            ),
            "unreconciled",
        )
        if row[1] is None:
            require(restore and not replacing and not found, "unreconciled")
            found = row[0]
        else:
            require(
                row[2] == "done" and row[1] == last.result_ref and billed == "settled",
                "unreconciled",
            )
        if successor in unpaid:
            restored.add(successor)
    require(restored == unpaid, "unreconciled")
    require(replacing is None or found, "recovery_scope")
    return found


def voice_roles(receiver, *, high, example):
    """Bind one explicit Pro mode for the whole independent trial, including the probe."""
    require(
        not archived()
        and current_plan() == "deepseek"
        and receiver.provider == "deepseek"
        and type(high) is bool
        and type(example) is bool,
        "trial_scope",
    )
    key = RoundKey("W04", "trial")
    route = replace(primary(key), reasoning="high" if high else "off")
    writer = Role(
        ReplySchema(key, route=route), "writer", replace(receiver, role="W04"), stream=True
    )
    review = Role(ReplySchema(RoundKey("W01"), Verdicts), "review", replace(receiver, role="W01"))
    return (review, writer, replace(writer, external=True)) if example else (review, writer)


def standard_roles(receiver, *, alternatives=False, extended_extract=False):
    """Models and output contracts are imported from their owners, never inferred from replies."""
    from novel.book import extract, intent, resolve, verify
    from novel.delivery.check.protocol import Report
    from novel.library.review import Decision
    from novel.memory.correction.protocol import Answer as Correction
    from novel.planning import book, chapter, ending, volume
    from novel.planning.split.protocol import Direct, Divide, Need, Reuse, options
    from novel.verify.ending.protocol import CASES
    from novel.verify.extract import Extract
    from novel.verify.reading.protocol import MODELS
    from novel.verify.review.protocol import Comparison, Reading
    from novel.verify.semantic.protocol import Answer as Semantic
    from novel.writing.questions import ANSWERS
    from novel.writing.release import Assignment, Missing

    roles = []

    def add(purpose, card, model, modes="main", *, selector="决定", tools=(), external=False):
        for mode in modes.split():
            key = RoundKey(card, mode)
            schema = ReplySchema(key, model, selector=selector)
            endpoint = (
                receiver[schema.route.provider] if isinstance(receiver, Mapping) else receiver
            )
            roles.append(
                Role(
                    schema,
                    purpose,
                    replace(endpoint, role=card),
                    streaming(key),
                    tools,
                    external=external,
                )
            )
            if not archived() and (card == "W04" or key == RoundKey("P07", "merge")):
                roles.append(replace(roles[-1], external=True))

    add("summary", "I01", extract.Extract)
    if extended_extract:
        require(current_plan() == "deepseek" and not archived(), "unsupported_extraction")
        roles.append(replace(roles[-1], schema=ReplySchema(EXTENDED_EXTRACT, extract.Extract)))
    add("summary", "I02", resolve.Proposal)
    add("summary", "I03", verify.Independent, "independent")
    add("summary", "I03", verify.Comparison, "compare")
    if not archived() and current_plan() == "deepseek":
        roles.append(
            replace(roles[-1], schema=ReplySchema(OPENING_REVIEW, verify.semantic.Projection))
        )
    add("summary", "I04", intent.Direction, "main batch merge")
    for host in ("I03", "I04"):
        add("summary", "B03", (Proceed, Return), host)
        add("summary", "B03", (Proceed, Return, Read), host, tools=("回读原段",))
    if not archived() and current_plan() == "deepseek":
        from novel.learning.question.protocol import Continue, Example, Lookup

        add("planning", "L04", (Continue, Lookup, Example))
    add("planning", "P01", book.Proposal, "main merge replan")
    add("planning", "P02", book.Review, "book volume closing chapter")
    add("planning", "P03", volume.Proposal, "main rolling replan")
    if alternatives:
        from novel.planning.alternatives.protocol import Verdict

        # H06 is opt-in. The two alternate rounds require L08 and have no plain profile.
        require(
            alternatives is True and not archived() and current_plan() == "deepseek",
            "alternatives_scope",
        )
        add("planning", "P01", book.Proposal, "alternate", external=True)
        add("planning", "P03", volume.Proposal, "alternate", external=True)
        add("planning", "P09", Verdict)
    add("planning", "P04", (Reuse, Need, Direct, Divide))
    if not archived() and current_plan() == "deepseek":
        from novel.planning.handoff.protocol import Answer as Handoff

        add("planning", "F02", Handoff, "main batch merge")
    add("planning", "F03", ending.CASES)
    add("planning", "P07", chapter.Proposal, "main merge")
    add("planning", "P08", (Assignment, Missing), selector=None)
    add("review", "W01", Verdicts, "main combined title")
    add("writer", "W03", ANSWERS, "main revision")
    add("writer", "W04", None, "main continue")
    add("summary", "V01", Extract, "main scene merge")
    add("review", "V02", Reading, "independent")
    add("review", "V02", Comparison, "compare")
    add("review", "V03", Correction)
    add("writer", "V04", None)
    add("writer", "V05", None, "volume chapter")
    add("review", "V06", Semantic, "main review")
    for tools in (("查本书",), ("查本书", "回读原段")):
        add("review", "B03", options(tools), "V03 V06", tools=tools)
    add("review", "W06", MODELS["W06"])
    add("review", "W05", MODELS["W05"], "revision")
    add("review", "L07", Decision, "main plan book")
    add("review", "F04", CASES)
    add("review", "F05", Report)
    return tuple(roles)


_ARCHIVED = {
    **STORY_PROBES,
    (RoundKey("W01"), ()): (W01_BLOCKS, Verdicts),
    (RoundKey("P07"), ()): (FLASH_P07, ChapterProbe),
    (RoundKey("W04"), ()): (W04_BLOCKS, None),
}


def _vectors():
    if archived():
        return _ARCHIVED
    # A shared physical mode keeps its original, narrowly scoped probe card.
    return {
        (RoundKey("W01"), ()): (writer_probe(), Verdicts),
        (RoundKey("P07"), ()): (FLASH_P07, ChapterProbe),
        (RoundKey("W04"), ()): (W04_BLOCKS, None),
        (RoundKey("W04", "trial"), ()): (W04_BLOCKS, None),
        **ACTIVE_CASES,
        **STORY_PROBES,
    }


def _root(service, head, mode, floor):
    # A separate root stays clear of the intake parent's fixed low batch numbers.
    book = service.book
    run = "T10_" + sha256(f"{mode}/{floor}/{head.snapshot_id}".encode()).hexdigest()

    def create(c):
        require(graph.head(c, book) == head, "stale_probe")
        row = c.execute(
            "SELECT task_id FROM tasks WHERE book_id=? AND run_id=?", (book, run)
        ).fetchone()
        if row:
            return row[0]
        n = c.execute(
            "SELECT coalesce(max(task_id),0)+1 FROM tasks WHERE book_id=?", (book,)
        ).fetchone()[0]
        task = max(n, 1 << 32)
        graph.create(c, book, run, head.snapshot_id)
        graph.add(c, book, run, (graph.Task(task, "check", head.snapshot_id, mode, "T10"),))
        return task

    return Request(book, run, service.db.write(create), run, head, {"mode": mode})


@dataclass(frozen=True)
class Story:
    gateway: Gateways
    profiles: dict
    receivers: dict
    registry: Registry
    _probes: dict = field(repr=False)
    _active: dict = field(repr=False)

    def for_host(self, host):
        return dict(self.profiles, B03=self.profiles["B03", host])

    def bind(self, job):
        """Attach only the unique preapproved profile matching this business job."""
        key = job.schema.key
        options = self.profiles.get(key, ())
        if job.external is not None or job.addons or job.focus:
            from novel.learning.compose import compile_material

            require(
                job.external is None or job.external.reader is self.gateway.authority.reader,
                "reader_scope",
            )
            compiled = compile_material(job, job.external)
            options = self.profiles.get((key, compiled.template.digest), ())
            if job.external is not None:
                # A trimmed offer cannot be read again on the way to W01.
                job = job.with_selection(job.external, compiled)
        if not isinstance(options, tuple):
            options = (options,)
        matches = [
            p
            for p in options
            if (
                job.request.book_id == p.book_id
                and job.schema.route == p.route
                and job.purpose == p.purpose
                and job.receiver == p.receiver
                and job.stream == p.stream
                and job.tools == p.tools
                and sha256(job.schema.output_format.encode()).hexdigest() == p.contract
                and (job.profile is None or job.profile == p)
            )
        ]
        require(len(matches) == 1, "unbound_profile")
        self.registry._scope(matches[0])
        return replace(job, profile=matches[0])

    def probe(self, role, *, send=False):
        """Check first. Only an explicit send may acquire or renew a fixed-mode probe."""
        require(type(send) is bool, "invalid_send")
        profile = role if isinstance(role, Profile) else self.profiles[role]
        require(type(profile) is Profile and profile.purpose != "probe", "pick_exact_profile")
        head = self.gateway.committer.current()
        chapter = head.last_chapter + 1
        try:
            return self.registry.require(profile, chapter)
        except ProfileError as exc:
            if not send or str(exc) not in ("probe_required", "probe_expired"):
                raise
            expired = str(exc) == "probe_expired"
        require(profile.mode in self._probes, "unsupported_probe")
        if not expired:
            proof = self._fixed_probe(profile, head)
            if proof is not None:
                return proof
        # Only an explicit probe request can retire expired evidence. Reuse the
        # daily fence so an old delivery cannot extend its own lifetime.
        current = self.registry.invalidate(profile, "daily", expired_for=chapter)
        if current is not None:
            return current
        proof = self._fixed_probe(profile, head)
        require(proof is not None, "probe_expired")
        return proof

    def _fixed_probe(self, profile, head):
        service = self.gateway.service
        p, pin = self._probes[profile.mode]
        floor = service.db.read(lambda c: self.registry._floor(c, p))
        request = _root(service, head, p.mode, floor)
        data, model = _vectors()[p.key, p.tools]
        blocks = tuple(
            Block(
                k,
                v,
                RecordRef(service.book, "自拟", i, 1),
                probe_scope(p.key),
            )
            for i, (k, v) in enumerate(data, 1)
        )
        job = Job(
            request,
            ReplySchema(p.key, model, route=p.route),
            blocks,
            p.receiver,
            "probe",
            "当场",
            0,
            0,
            profile=p,
            stream=p.stream,
            tools=p.tools,
        )
        self._active[request.fingerprint] = (job, pin)
        try:
            packet = self.gateway.prepare(job)
            delivery = saved_delivery(self.gateway, job, packet)
            restored = delivery is not None
            if delivery is None:
                key = LogicalKey(
                    f"{service.book}.task", request.run_id, "root", "probe", "main", request.task_id
                )
                with service.heartbeat(service.claim(request.task_id, "探针", key)) as lease:
                    delivery = self.gateway.dispatch(
                        job,
                        lease,
                        expected=packet.frozen.fingerprint,
                        check=lambda value: _answer(
                            p.key,
                            value if isinstance(value, str) else value.model_dump_json(),
                            service.book,
                        ),
                        write=lambda c, h, value, ref: Change(
                            h, (RecordRef(service.book, "探针", request.task_id, 1),)
                        ),
                    )
            meter, _ = self.gateway.billing(p.key, p)
            saved = journal.load(service.db, service.latest(request.task_id))
            call, usage = packet.frozen.fingerprint, saved.result.usage
            if p.plan:
                require(usage is not None, "unreconciled")
                row = meter.ledger.db.read(
                    lambda c: c.execute(
                        "SELECT charged,usage,policy FROM model_attempts WHERE book=? AND call_id=? AND state='settled'",
                        (service.book, call),
                    ).fetchone()
                )
                require(row and json.loads(row["usage"]) == asdict(usage), "unreconciled")
                quote = json.loads(row["policy"])
                if "model" in quote:
                    require(
                        quote["model"] == p.route.model and quote["period"] in ("peak", "off_peak"),
                        "unconfirmed_rate",
                    )
                    quote = quote[quote["period"]]
                require(row["charged"] == Price(**quote).cost(usage), "unreconciled")
            else:
                settled(meter.ledger, service.book, call, usage)
            try:
                self.registry.issue(p, packet, delivery)
            except ProfileError as exc:
                # A crash between dispatch commit and issue can leave a valid
                # receipt older than a day. Never retry a new dispatch here.
                if restored and str(exc) == "probe_expired":
                    return None
                raise
        finally:
            self._active.pop(request.fingerprint, None)
        return self.registry.require(profile, head.last_chapter + 1)


_ANNOTATION_READ = (RoundKey("B03", "L02"), RoundKey("B03", "L03"))


def assemble(config, service, authority, accounting, roles, *, permit=None, replay=None):
    """Bind a submitted book to its specific model plan. Never infer the plan from endpoints."""
    require(
        type(authority) is Authority
        and accounting.ledger.runtime is service.runtime
        and accounting.policies,
        "story_scope",
    )
    require(
        (config.space == "replay" and replay is not None and permit is None)
        or (
            config.space == "live"
            and replay is None
            and type(permit) is Permit
            and permit.config == config
            and not archived()
            and accounting.flash_window == replace(permit.window, opened=True)
        ),
        "wrong_scope",
    )
    registry = Registry(service)
    approval = Approvals(service)
    learning = not archived() and service.book.startswith("learning_")
    annotation = not archived() and service.book.startswith("annotation_")
    voice = not archived() and voice_book(service.book)
    if learning:
        require(
            re.fullmatch(r"learning_[0-9a-f]{32}", service.book)
            and config.model_plan == current_plan() == "deepseek"
            and authority.reader is not None
            and authority.reader.project == service.book
            and authority.reader.subject == config.subject
            and roles
            and all(
                role.purpose == "summary" and role.schema.key.card in ("L05", "L06")
                for role in roles
            ),
            "learning_scope",
        )
    elif annotation:
        require(
            config.model_plan == current_plan()
            and authority.reader is not None
            and authority.reader.project == service.book
            and roles
            and all(
                role.purpose == "summary"
                and (
                    role.schema.key.card in ("L01", "L02", "L03")
                    or role.schema.key in _ANNOTATION_READ
                )
                for role in roles
            ),
            "annotation_scope",
        )
    elif not archived():
        from novel.book.intake import analysis

        require(config.model_plan == current_plan(), "book_model_plan")

        def check_book(c):
            receipt = c.execute(
                "SELECT config_fingerprint FROM receipts WHERE book_id=? AND operation='accept'",
                (service.book,),
            ).fetchone()
            require(receipt and receipt[0] == config.fingerprint, "book_configuration")
            if voice:
                require(
                    config.model_plan == "deepseek"
                    and len(roles) in (2, 3)
                    and graph.next_chapter(c, service.book) == 1
                    and c.execute(
                        "SELECT 1 FROM tasks WHERE book_id=? AND kind='trial' AND chapter>0",
                        (service.book,),
                    ).fetchone(),
                    "trial_scope",
                )
            else:
                analysis(c, service.book)

        service.db.read(check_book)

    endpoints = {e.provider: e for e in config.gateway.endpoints}

    def profile_for(role):
        route = role.schema.route
        endpoint = endpoints.get(route.provider)
        require(endpoint is not None, "story_endpoint")
        return role.profile(service, accounting.policy_for(route).account, endpoint)

    if voice:
        registered = voice_roles(
            roles[0].receiver,
            high=roles[1].schema.route.reasoning == "high",
            example=len(roles) == 3,
        )
        require(
            tuple(map(profile_for, roles)) == tuple(map(profile_for, registered)),
            "trial_scope",
        )

    active = {}

    def lookup(req, block, who, purpose):
        if purpose != "probe":
            return authority.lookup(req, block, who, purpose)
        item = active.get(req.fingerprint)
        if item:
            job, pin = item
            if job.request == req and who == job.receiver:
                if block in job.blocks:
                    return pin
                if (job.tools or job.schema.key.card == "B03") and block.scope == "tools":
                    key = job.schema.key
                    ops = load_registry(key).tools
                    lines = "\n".join(f"{t}　{ops[t]}" for t in job.tools)
                    if block == Block("操作", lines or "无可用操作", key, "tools"):
                        return pin
        return None

    rights = Authority(lookup, authority.reader)
    chapter = service.db.read(lambda c: graph.next_chapter(c, service.book))
    profiles = {}
    receivers = {}
    bindings = []
    probes = {}

    def connect(p, writer=None):
        kw = dict(
            registry=registry, accounting=accounting, approval=approval, writer_gateway=writer
        )
        if replay is not None:
            gw = replay_gateway(config, service, rights, replay=replay, **kw)
            pin = p.fingerprint
        else:
            grant = permit.grant(p, accounting.policy_for(p.route))
            gw = live_gateway(config, service, rights, grant=grant, active=permit.active, **kw)
            pin = grant.evidence
        registry.freeze(p, chapter, authorization=None if p.purpose == "probe" else pin)
        bindings.append((p, gw))
        return pin

    business = []
    for role in roles:
        require(type(role) is Role and role.purpose != "probe", "invalid_role")
        p = profile_for(role)
        require(receivers.setdefault(p.key.card, p.receiver) == p.receiver, "receiver_conflict")
        business.append(p)
        key = p.key
        if key.card == "B03" or (learning and key == RoundKey("L05", "gather")):
            profiles[key] = (*profiles.get(key, ()), p)
        else:
            # Ordinary lookups still supply the base for composing each business job.
            require((key, p.template) not in profiles, "duplicate_role")
            profiles[key, p.template] = p
            if p.variant or role.addons or role.focus:
                continue
            require(key not in profiles, "duplicate_role")
            profiles[key] = p
        profiles[key.card, key.mode] = profiles[key]
        if key.mode == "main":
            profiles[key.card] = p
    if ("B03", "I03") in profiles:
        profiles["B03"] = profiles["B03", "I03"]
    if ("V02", "compare") in profiles:
        profiles["V02"] = {p.key.mode: p for p in business if p.key.card == "V02"}
    if ("V06", "main") in profiles:
        profiles["V06"] = {
            k: v
            for k, v in profiles.items()
            if isinstance(k, RoundKey) and (k.card == "V06" or k == RoundKey("B03", "V06"))
        }
    if learning:
        for card in receivers:
            profiles[card] = tuple(p for p in business if p.key.card == card)
    for p in sorted(business, key=lambda p: p.variant):
        if p.key.card != "W01":
            connect(p)
    writer = Gateways(bindings) if bindings else None
    for p in business:
        if p.key.card == "W01":
            connect(p, writer)
    for (key, tools), (_, model) in _vectors().items():
        # A mode does not include the host card. Filter by book scope
        # before choosing the first probe for a shared physical mode.
        if (key.card == "L05" and not learning) or (key in _ANNOTATION_READ and not annotation):
            continue
        for p in business:
            # Trial prose proves its own exact stream mode. No ordinary W04
            # capability can substitute for a HIGH trial or vice versa.
            if voice:
                if key != p.key:
                    continue
            elif key == RoundKey("W04", "trial") or p.route != primary(key):
                continue
            if p.tools == tools and p.mode not in probes:
                probe = Role(
                    ReplySchema(key, model, route=p.route),
                    "probe",
                    replace(p.receiver, role=key.card),
                    p.stream,
                    tools,
                )
                fixed = profile_for(probe)
                probes[fixed.mode] = (fixed, connect(fixed))
    return Story(Gateways(bindings), profiles, receivers, registry, probes, active)
