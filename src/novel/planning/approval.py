"""Shared boundaries of a P01 or P03 round. No plan-specific business decisions."""

import json
from dataclasses import asdict

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint as digest
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import joint
from novel.planning.comparison import Comparison
from novel.planning.joint import bridge
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget
from novel.prompts.compile.model import canonical
from novel.prompts.routes import independent


class PlanningSession:
    card: str
    level: str
    label: str

    def __init__(
        self, gateway, store, receivers, *, comparison=None, profiles=None, budget=None, terms=None
    ):
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.store = store
        self.receivers = receivers
        self.profiles = profiles or {}
        self.comparison = comparison
        self.terms = terms
        self.budget = budget or Budget()

    def _claim(self, task):
        return self.service.claim(
            task,
            self.level,
            LogicalKey(f"{self.book}.task", "planning", "root", self.card, "main", task),
        )

    def _round(self, task, scope, inputs, turns, blocks, model):
        mode = scope["mode"]
        host = "P02" if mode == self.level else self.card
        key = RoundKey(host, "main" if mode == "batch" else mode)
        if host == "P02":
            check(
                independent(
                    key, turns[scope["source"] - 1].scope["provider"], self.receivers[host].provider
                ),
                "dependent_review",
            )
            if "doubt" in scope:
                ref = RecordRef(self.book, "择案", scope["ballot"], 1)
                blocks = (*blocks, Block("修改边界", "需重核：" + scope["doubt"], ref, "private"))
        profile = self.profiles.get((host, key.mode), self.profiles.get(host))
        schema = ReplySchema(key, model, route=self.gateway.route_for(key, profile))
        req = Request(
            self.book,
            "planning",
            task,
            f"{self.level}_{task}",
            inputs.snapshot,
            dict(scope=scope, previous=turns[-1].ref if turns else None),
            parent=scope.get("review_parent", inputs.parent),
        )
        return Job(
            req,
            schema,
            tuple(blocks),
            self.receivers[host],
            "planning",
            self.label,
            inputs.snapshot.last_chapter,
            0,
            # Initial planning owns the unnumbered opening. After a lock the
            # active T10 profile belongs to the next unwritten chapter.
            chapter=inputs.snapshot.last_chapter + 1 if inputs.snapshot.last_chapter else 0,
            step=len(turns) + 1,
            profile=profile,
            budget=self.budget,
        )

    def job(self, step):
        return self._prepare(self._lookup(step))[0]

    def _execute(self, step, assess, save, *, project=None):
        row = self._lookup(step)
        if row["result_ref"]:
            return row["result_ref"]
        job, scope, inputs, turns = self._prepare(row)
        evaluated = None
        failure = None

        def validate(value):
            nonlocal evaluated, failure
            try:
                if project:
                    value = project(value, scope, turns)
                evaluated = self.db.read(lambda c: assess(c, inputs, turns, scope, value))
            except ValueError as error:
                if str(error) in {
                    "unknown_entity",
                    "ambiguous_entity",
                    "invalid_result",
                    "unknown_action",
                    "missing_evidence",
                    "wrong_record",
                    "wrong_requirement",
                    "missing_basis",
                    "invalid_deadline",
                    "missing_result",
                    "incomplete_plan",
                    "wrong_quotation",
                    "invalid_landing",
                    "wrong_assignment",
                    "wrong_operation",
                    "wrong_executor",
                    "unknown_executor",
                    "wrong_object",
                    "unbound_object",
                    "lost_qualifier",
                    "volume_gap",
                    "single_unit_required",
                    "outside_volume",
                    "no_preparation",
                    "incomplete_review",
                    "wrong_review_scope",
                    "wrong_judgment",
                    "unreported_action",
                    "unreported_requirement",
                    "invalid_reread",
                    "unknown_affected",
                    "missing_reread_anchor",
                    "missing_conflict",
                    "unbounded_revision",
                    "revision_scope",
                    "lost_prerequisite",
                    "ban_as_action",
                    "wrong_start",
                    "bad_start_record",
                    "missing_start",
                    "false_start",
                    "wrong_window",
                    "empty_chapter",
                    "unbound_duty",
                    "missed_deadline",
                    "duplicate_duty",
                    "invalid_reservation",
                    "missing_duty",
                    "unknown_party",
                    "ambiguous_action",
                    "inactive_parent_result",
                    "duplicate_party",
                    "empty_route",
                    "pending_near",
                    "late_action",
                    "reversed_actions",
                    "unassigned_parent_item",
                    "prep_as_delivery",
                    "missing_parent_item",
                    "partial_action",
                    "lowered_result",
                    "wrong_result",
                    "wrong_actor",
                    "wrong_target",
                    "wrong_method",
                    "changed_occasion",
                    "lost_precondition",
                    "missing_precursor",
                    "conflicting_method",
                    "wrong_chapter_start",
                    "missing_action",
                    "unknown_material",
                    "unknown_viewpoint",
                    "wrong_alias",
                    "duplicate_reference",
                    "duplicate_execution",
                    "unknown_premise",
                    "unproved_premise",
                    "wrong_action_alias",
                    "unplaced_action",
                    "changed_assignment",
                    "message_scope",
                    "unproved_message",
                    "unreleased_message",
                    "question_scope",
                    "missing_anchor",
                    "wrong_listener",
                    "relaxed_deadline",
                    "reversed_action",
                    "pending_joint",
                    "unreviewed_condition",
                    "unproved_scene_fact",
                    "unproved_reservation",
                    "missing_scene_proof",
                    "wrong_scene_proof",
                    "private_overlap",
                }:
                    failure = str(error)
                return False
            return True

        def write(c, current, accepted, ref):
            value = project(accepted.value, scope, turns) if project else accepted.value
            check(
                evaluated is not None and evaluated[0]["digest"] == digest(value.model_dump()),
                "unverified_plan",
            )
            return save(c, current, job.request, step, ref, value, *evaluated)

        try:
            submit(
                self.gateway, job, self._claim, expected=row["packet"], check=validate, write=write
            )
        except DispatchError as error:
            if failure and error.diagnostic == "semantic_rejection":
                error.diagnostic = failure
            raise
        return self._lookup(step)["result_ref"]

    def _approve(self, inputs, selected, request_id, evidence, save, *, decision=None):
        port = self.comparison if decision is None else decision.port
        check(isinstance(port, Comparison), "comparison_required")
        # A different account can have lawful access to the same edition and book id.
        # Do not let that account's permission stand in for this book's owner.
        owner = self.db.identity.subject
        check(
            all(source.selection.grant.subject == owner for source in port.sources)
            and all(r.use.subject == owner for r in port.receipts),
            "comparison_subject",
        )
        result = port.check(evidence) if decision is None else decision.result
        check(
            result.passed
            and result.scope == evidence.scope
            and result.mode == "plan"
            and result.candidate == selected.digest
            and port.confirm(evidence, result),
            "comparison_unconfirmed",
        )
        checked = [asdict(r) for r in result.checked]
        payload = dict(
            basis=inputs.basis,
            proposal=selected.digest,
            trial=selected.trial.problem.fingerprint,
            review=digest(selected.review.model_dump()),
            version=selected.graph.version,
            key=result.key,
            checked=digest(checked),
        )
        stage = {"book": "D09", "volume": "D10", "chapter": "D12"}[self.level]
        if stage == "D09":
            graph = selected.graph
        elif stage == "D10":
            graph = inputs.book.graph
        else:
            graph = inputs.position.volume.book.graph
        problem = selected.trial.problem
        terms = bridge.read(stage, graph, problem, selected, self.terms)
        proof = None
        if terms is not None:
            proof = bridge.record(joint.solve_prepared(graph, problem, terms), terms)
            payload["joint"] = json.loads(canonical(proof))
        if decision is not None:
            payload["decision"] = decision.audit
        req = Request(self.book, "planning", inputs.parent, request_id, inputs.snapshot, payload)

        def independent(c):
            return not c.execute(
                "SELECT 1 FROM alternative_rounds WHERE book_id=? AND parent=?",
                (self.book, inputs.parent),
            ).fetchone()

        if decision is None:
            check(self.db.read(independent), "alternative_decision_required")
        valid = self.service.guard(self._claim(inputs.parent), req)

        def guard(c):
            if not valid(c) or not port.fence(c, evidence, result):
                return False
            if decision is not None:
                return decision.current(c)
            check(independent(c), "alternative_decision_required")
            return True

        def write(c, current):
            live = bridge.read(stage, graph, problem, selected, self.terms)
            if stage != "D09":
                bridge.continuity(c, stage, self.book, selected.graph.data.parents[0], live)
            bridge.verify(graph, problem, live, proof)
            change = save(
                c, current, inputs, selected, req, dict(approval=payload, checked=checked)
            )
            if decision is not None:
                decision.choose(c, change.outputs[0])
            return change

        return self.gateway.committer.apply(
            "adopt_" + self.level,
            req,
            guard=guard,
            write=write,
        )
