"""T08. Explicit switches between reviewed routes at the next unwritten chapter."""

import json
from dataclasses import dataclass, replace

from novel.core.material import RecordRef
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.prompts.routes import FLASH, alternate, archived, independent, is_review, primary
from novel.storage.commit import Change, Committer, Effect
from novel.workflow import graph

from .registry import _REPROBE, Profile, Registry, _check, _digest, _pin

_WRITING = {"W03", "W04", "V04", "V05"}
_CASES = ("opening", "names", "volume", "tool_denied", "truncation", "disclosure", "citations")


def decision(event):
    if event == "rate_limited":
        return "wait"
    if event in ("timeout", "temporary", "unknown"):
        return "recover"
    if event in ("content", "permission", "revoked", "seam", "drift", "parameters", "type"):
        return "stop"
    _check(event in ("retired", "persistent"), "switch_reason")
    return "switch"


def comparison(first, second, judge):
    # Eligibility only. The workflow must still bind distinct proposal and review jobs.
    plan = primary(RoundKey("P01"))
    if not archived():
        return (first, second, judge) == (
            plan.provider,
            primary(RoundKey("P01", "alternate")).provider,
            primary(RoundKey("P09")).provider,
        )
    if plan.model == FLASH:
        return first == second == judge == "deepseek"
    return (first, second, judge) == ("qwen", "kimi", "deepseek")


def comparison_ready(jobs, contexts):
    """Three distinct dispatches and fresh execution contexts; source material may be shared."""
    if not jobs or not contexts or len(jobs) != 3 or len(contexts) != 3 or not all(jobs):
        return False
    keys = tuple(job.schema.key for job in jobs)
    if keys not in {
        (RoundKey("P01"), RoundKey("P01", "alternate"), RoundKey("P09")),
        (RoundKey("P03"), RoundKey("P03", "alternate"), RoundKey("P09")),
        (RoundKey("P07", "compare"), RoundKey("A01"), RoundKey("A02")),
    }:
        return False
    requests = [job.request for job in jobs]
    return (
        all(
            job.purpose == "planning"
            and job.receiver.role == job.schema.key.card
            and job.schema.route == primary(job.schema.key)
            for job in jobs
        )
        and len({(req.book_id, req.run_id, req.expected) for req in requests}) == 1
        and len({req.task_id for req in requests}) == len({req.request_id for req in requests}) == 3
        and all(type(name) is str and name and name.strip() == name for name in contexts)
        and len(set(contexts)) == 3
        and comparison(*(job.receiver.provider for job in jobs))
    )


def review_plan(key, source, available, *, extractor=None):
    """Choose a route to validate. A second extraction always needs its own grant."""
    base = primary(key)
    review = base if base and base.provider in available else alternate(key, source)
    _check(
        review and review.provider in available and independent(key, source, review.provider),
        "no_independent_review",
    )
    extra = None
    if key.card == "V02" and review.provider not in ("deepseek", "google"):
        _check(extractor in ("kimi", "qwen"), "missing_extractor")
        v = RoundKey("V01")
        extra = alternate(v) if extractor == "qwen" else primary(v)
        _check(extra.provider in available, "no_independent_extraction")
    return review, extra


@dataclass(frozen=True, slots=True)
class Switch:
    before: Profile
    after: Profile
    authorization: str
    source: str | None = None


class Migration:
    """permit checks local current approval. exercise runs separately from the SQL writer."""

    def __init__(self, registry: Registry, *, permit, exercise):
        self.registry = registry
        self.permit = permit
        self.exercise = exercise
        self.committer = Committer(registry.db, registry.service.runtime)

    def resolve(self, choices, chapter, *, source=None):
        """Only return a known, effective profile. No fallback when authorizations lapse."""
        r = self.registry
        _check(choices and len({p.slot for p in choices}) == 1, "ambiguous_slot")

        def read(c):
            row = r._lookup(c, choices[0].slot, graph.next_chapter(c, r.book))
            _check(row and row["authorization"], "unbound_profile")
            p = next((x for x in choices if x.fingerprint == row["fingerprint"]), None)
            _check(p and self.permit(p, row["authorization"]) is True, "role_authorization")
            if is_review(p.key):
                _check(independent(p.key, source, p.route.provider), "no_independent_review")
            r.require(p, chapter, connection=c)
            return p

        return r.db.read(read)

    def retest(self, event, probes, *, send):
        """Retire all affected evidence before any external dispatch. No book material here."""
        r = self.registry
        _check(event in _REPROBE and type(probes) is tuple and probes, "invalid_retest")
        for p in probes:
            r._scope(p)
            _check(p.purpose == "probe", "probe_only")
        for p in probes:
            r.invalidate(p, event)
        return tuple(r.issue(p, *send(p)) for p in probes)

    def activate(self, request, lease, changes, *, reason):
        _check(decision(reason) == "switch", "switch_not_permitted")
        return self._commit(request, lease, changes, reason)

    def rollback(self, request, lease, changes):
        return self._commit(request, lease, changes, "rollback")

    def _plan(self, c, changes, reason, chapter):
        r = self.registry
        slots = {s.before.slot for s in changes}
        _check(len(slots) == len(changes), "duplicate_switch")
        # The book assembler shares a receiver per card. All registered modes and
        # templates of a changed card must still agree when the book is reopened.
        cards = {move.before.key.card for move in changes}
        writing = bool(cards & _WRITING)
        if writing or not archived():
            rows = c.execute(
                """SELECT slot FROM profile_bindings
               WHERE book_id=? AND authorization IS NOT NULL AND instr(slot,'@')=0""",
                (r.book,),
            )
            for (slot,) in rows:
                card = json.loads(slot)[0]
                if writing and card in _WRITING:
                    _check(slot in slots, "writer_bundle")
                if not archived() and card in cards:
                    _check(slot in slots, "receiver_bundle")
        receivers = {}
        # Switching just one P07 merge template would strand the other on the old route.
        for move in changes:
            old, new = move.before, move.after
            if old.key == RoundKey("P07", "merge"):
                sibling = canonical([old.key.card, old.key.mode, old.purpose, not old.variant])
                _check(sibling in slots or not r._lookup(c, sibling, chapter), "merge_bundle")
            r._scope(old)
            r._scope(new)
            _check(
                old.slot == new.slot
                and old.key == new.key
                and old.tools == new.tools
                and old.purpose != "probe"
                and new.receiver.role == new.key.card
                and _pin(move.authorization),
                "changed_role",
            )
            row = r._binding(c, old, chapter)
            _check(row and row["authorization"], "unbound_profile")
            if not archived():
                _check(
                    receivers.setdefault(new.key.card, new.receiver) == new.receiver,
                    "receiver_conflict",
                )
            if reason == "rollback":
                prior = c.execute(
                    """SELECT previous FROM profile_switches WHERE book_id=? AND slot=?
                                   ORDER BY service DESC LIMIT 1""",
                    (r.book, old.slot),
                ).fetchone()
                _check(
                    prior
                    and prior[0] == new.fingerprint
                    and c.execute(
                        """SELECT 1 FROM profile_bindings WHERE book_id=? AND fingerprint=?
                       AND authorization=?""",
                        (r.book, new.fingerprint, move.authorization),
                    ).fetchone(),
                    "unknown_previous",
                )
            elif not archived():
                # A replay may tighten the registered retention bound. It cannot
                # turn a service failure into a different provider or model.
                duration = new.receiver.retention_seconds
                limit = old.receiver.retention_seconds
                _check(
                    old.plan == "deepseek"
                    and old.scope.space == "replay"
                    and old.route == primary(old.key)
                    and duration is not None
                    and duration > 0
                    and (limit is None or duration < limit)
                    and replace(old, receiver=replace(old.receiver, retention_seconds=duration))
                    == new,
                    "unsupported_replacement",
                )
                _check(move.authorization != row["authorization"], "role_authorization")
            else:
                _check(
                    old.route == primary(old.key) and new.route == alternate(old.key, move.source),
                    "unsupported_replacement",
                )
            if is_review(old.key):
                _check(
                    independent(old.key, move.source, new.route.provider), "no_independent_review"
                )
        _check(
            not c.execute(
                """SELECT 1 FROM task_calls a JOIN tasks t USING(book_id,task_id)
               WHERE a.book_id=? AND t.sealed=0 AND t.state NOT IN ('done','stale')
                 AND a.state='unknown' AND NOT EXISTS (SELECT 1 FROM task_calls b
                 WHERE b.book_id=a.book_id AND b.task_id=a.task_id AND b.attempt>a.attempt)""",
                (r.book,),
            ).fetchone(),
            "reconcile_required",
        )

    def _eligible(self, c, changes):
        r = self.registry
        for move in changes:
            p = move.after
            _check(self.permit(p, move.authorization) is True, "role_authorization")
            r._cap(c, p, r._floor(c, p))

    def _commit(self, request, lease, changes, reason):
        r = self.registry
        _check(type(changes) is tuple and changes, "missing_switch")
        payload = [
            (s.before.fingerprint, s.after.fingerprint, s.authorization, s.source) for s in changes
        ]
        req = replace(
            request, payload={"input": request.fingerprint, "reason": reason, "roles": payload}
        )
        prior = self.committer.lookup("switch", req)
        if prior:
            return prior
        chapter = req.expected.last_chapter + 1
        guard = r.service.guard(lease, req)

        def ready(c):
            _check(
                guard(c)
                and graph.head(c, r.book) == req.expected
                and graph.current(c, r.book, req.task_id)["kind"] == "migration",
                "switch_stale",
            )
            self._plan(c, changes, reason, chapter)

        r.db.read(ready)
        if not archived():
            # A confirmed outage retires the affected physical modes before
            # rehearsal. A failed rehearsal must not reactivate stale probes.
            for old in {s.before.mode: s.before for s in changes}.values():
                r.invalidate(old, "resume")
        r.db.read(lambda c: self._eligible(c, changes))
        _check(callable(self.exercise), "missing_rehearsal")
        evidence = []
        for move in changes:
            cases = _CASES
            if move.before.purpose == "planning":
                cases += ("downstream",)
            if move.before.key.card in _WRITING and chapter > 1:
                cases += ("last_two_paragraphs", "continuation", "delayed_name", "read_through")
            proofs = []
            for case in cases:
                proof = self.exercise(move, case, req.expected)
                _check(_pin(proof), "rehearsal_failed")
                proofs.append(proof)
            evidence.append(_digest(canonical([req.fingerprint, cases, proofs])))

        def live(c):
            self._eligible(c, changes)
            return guard(c)

        def write(c, v):
            self._plan(c, changes, reason, chapter)
            revision = v.service + 1
            next_v = replace(v, service=revision, snapshot_id="service_" + req.fingerprint)
            for move, proof in zip(changes, evidence, strict=True):
                p = move.after
                binding = p.slot + "@" + str(revision)
                c.execute(
                    "INSERT INTO profile_bindings VALUES(?,?,?,?,?,?,?)",
                    (r.book, binding, chapter, p.fingerprint, p.mode, p.body, move.authorization),
                )
                c.execute(
                    """INSERT INTO profile_switches
                   (book_id,service,slot,first_chapter,binding,previous,reason,evidence,request_id)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        r.book,
                        revision,
                        p.slot,
                        chapter,
                        binding,
                        move.before.fingerprint,
                        reason,
                        proof,
                        req.request_id,
                    ),
                )
            for move in changes:
                r.require(move.after, chapter, connection=c)
            c.execute(
                """UPDATE send_reviews AS s SET revoked=1 WHERE book_id=?
                  AND decision='可发送' AND revoked=0 AND NOT EXISTS
                  (SELECT 1 FROM task_calls a WHERE a.book_id=s.book_id AND a.task_id=s.target_task
                    AND a.input_sha256=s.packet AND a.state!='rejected')""",
                (r.book,),
            )
            graph.report(c, r.book, req.task_id, req.fingerprint)
            graph.approve(c, r.book, req.task_id)
            graph.seal(c, r.book, (req.task_id,))
            c.execute(
                """UPDATE tasks SET state='stale',reason='service_changed'
                   WHERE book_id=? AND sealed=0 AND state NOT IN ('done','stale')
                   AND instr(','||depends||',',',service,')>0""",
                (r.book,),
            )
            return Change(
                next_v,
                (RecordRef(r.book, "service", revision, 1),),
                effects=(Effect("rebuild", next_v.snapshot_id),),
            )

        return self.committer.apply("switch", req, guard=live, write=write)
