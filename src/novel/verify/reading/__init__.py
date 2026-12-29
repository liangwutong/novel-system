"""N08. Locate one real ambiguity, isolate one V04 answer, then re-audit any winner."""

from dataclasses import replace

from novel.core.material import MaterialError, RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.storage.commit import Change
from novel.verify import review
from novel.verify.revise import Revision, assembly, patch
from novel.verify.revise.allowance import check_budget
from novel.verify.revise.grouped import recover
from novel.workflow import graph
from novel.writing.draft import handoff

from . import ledger, materials
from . import protocol as p
from .ledger import fence, question

__all__ = ["Reading", "fence", "question"]


class _Trial(Revision):
    """Use E05's normal reservation, writer and splice. Delay assembly pending blind reading."""

    finish = None

    def _target(self, decision):
        topic = materials.focus(decision, self.report)
        check(topic, "changed_reading")
        return topic.anchor

    def _reserved(self, c, writer):
        done = c.execute(
            """UPDATE reading_checks SET trial=?
            WHERE book_id=? AND prior=? AND status='reviewing' AND trial IS NULL""",
            (writer, self.book, self.candidate.writer),
        )
        check(done.rowcount == 1, "reading_already_reserved")

    def _area(self, decision, view, original, turn):
        row = self.db.read(self.record)
        value = self.db.read(lambda c: ledger.selected(c, row, "W06"))
        topic = materials.focus(decision, self.report)
        check(
            topic and topic.digest == row["focus"] and isinstance(value, p.Try), "changed_reading"
        )
        return materials.area(
            decision, original, turn, topic, value, narrative=patch.narration(view)
        )

    def record(self, c):
        return ledger.record(c, self.book, self.candidate.chapter)

    def _bound(self, c):
        decision = super()._bound(c)
        check(decision.passed and self.report.passed, "unsettled_reading")
        row = self.record(c)
        if row:
            check(
                row["prior"] == self.candidate.writer
                and row["review"] == decision.receipt
                and row["overlap"] == self.report.digest
                and row["status"] == "reviewing",
                "changed_reading",
            )
        if self.finish:
            status, original, ballot = self.finish
            check(row == original and ledger.turn(c, row, "W05") == ballot, "changed_reading")
            if ballot and ballot["selected"]:
                ledger.selected(c, row, "W05")
            ledger.selected(c, row, "W06")
            ledger.close(c, row, status, decision.aggregate if status == "verify" else None)
        return decision


class Reading:
    def __init__(self, release, comparison, report, *, chapter_remaining_fen=None):
        self.release = release
        self.edit = _Trial(release, comparison, report)
        self.doc = report.candidate
        self.book, self.db, self.s = release.book, release.db, release.snapshot
        self.gateway = release.gateway
        self.remaining = chapter_remaining_fen

    def _funds(self):
        budget = self.remaining
        meter, book_limit = self.gateway.billing(p.W05, self.release.profiles.get(p.W05))
        if self.release.service.runtime.scope.space == "replay" and meter is None:
            return budget is None or type(budget) is int and budget > 0
        if budget is None:
            # No additional chapter cap. T07 verifies the ledger, holds and protected balance.
            budget = book_limit
        groups = self.doc.manifest.get("segments")
        batches = (RoundKey("V01", "merge"),) * len(groups) if groups else (RoundKey("V01"),)
        rounds = (
            RoundKey("W01"),
            RoundKey("V04"),
            RoundKey("W01"),
            p.W05,
            *batches,
            RoundKey("V02", "compare"),
        )
        try:
            check_budget(self.release, budget, closing=False, rounds=rounds)
        except MaterialError:
            return False
        return True

    def _claim(self, n):
        return self.release.service.claim(
            n, "试读", LogicalKey(f"{self.book}.task", "planning", "root", "试读", "main", n)
        )

    def _task(self, card, task, blocks, pin):
        key = p.W06 if card == "W06" else p.W05
        reviewer = self.release.receivers["W01"]
        receiver = self.release.receivers.get(card, replace(reviewer, role=card))
        req = Request(
            self.book,
            "planning",
            task,
            f"试读{task}",
            self.s,
            dict(basis=pin),
            branch=self.doc.branch,
        )
        profile = self.release.profiles.get(key)
        schema = ReplySchema(key, p.MODELS[card], route=self.gateway.route_for(key, profile))
        call = (self.group.part.candidate if self.group else self.doc).manifest["calls"][0]
        return Job(
            req,
            schema,
            blocks,
            receiver,
            "review",
            call["viewpoint"],
            self.s.last_chapter,
            call["moment"],
            chapter=self.doc.chapter,
            scene=self.group.unit.first if self.group else self.release.scene,
            reviewer=reviewer,
            optional=True,
            profile=profile,
        )

    def _enroll(self, row, decision, topic, card, blocks):
        # The display order is frozen before the blind request, never inferred from its reply.
        task = self.db.read(lambda c: review.ledger.task_id(c, self.book)) + 1
        if row is None:
            key = LogicalKey(
                f"{self.book}.task", "planning", "root", "W05", "revision", self.doc.writer
            )
            swap = self.release.service.runtime.choices.draw(key, "试改展示顺序", 2)
        else:
            swap = row["swap"]
        pin = fingerprint([topic.digest, decision.digest, self.edit.report.digest, swap])
        packet = self.gateway.prepare(self._task(card, task, blocks, pin)).frozen.fingerprint

        def add(c):
            live = self.edit.record(c)
            if live and ledger.turn(c, live, card):
                return
            check(live == row and self.edit._bound(c).digest == decision.digest, "changed_reading")
            n = self.doc.chapter
            if row is None:
                c.execute(
                    """INSERT INTO reading_checks VALUES(?,?,?,?,?,?,?,NULL,'reviewing',NULL)""",
                    (
                        self.book,
                        n,
                        self.doc.writer,
                        decision.receipt,
                        self.edit.report.digest,
                        topic.digest,
                        swap,
                    ),
                )
            steps = (
                graph.Task(task - 1, "check", self.s.snapshot_id, "审试读材料", "W01", chapter=n),
                graph.Task(
                    task,
                    "check",
                    self.s.snapshot_id,
                    "试读" if card == "W06" else "匿名对照",
                    card,
                    optional=True,
                    chapter=n,
                ),
            )
            graph.add(c, self.book, "planning", steps, (graph.Edge(task, task - 1),))
            c.execute(
                "INSERT INTO reading_turns VALUES(?,?,?,?,?,?,NULL)",
                (self.book, n, card, task - 1, task, packet),
            )

        self.db.write(add)

    def _turn(self, row, decision, view, topic, card, blocks, judge):
        t = self.db.read(lambda c: ledger.turn(c, row, card)) if row else None
        if not t:
            self._enroll(row, decision, topic, card, blocks)
            row = self.db.read(self.edit.record)
            t = self.db.read(lambda c: ledger.turn(c, row, card))
        pin = fingerprint([topic.digest, decision.digest, self.edit.report.digest, row["swap"]])
        job = self._task(card, t["task_id"], blocks, pin)
        check(self.gateway.prepare(job).frozen.fingerprint == t["packet"], "changed_reading_packet")
        if t["revoked"] or t["state"] in ("blocked", "stale"):
            return "paused", None
        if t["decision"] in ("需改写", "需补证"):
            return "refused", None
        if t["decision"] is None:
            task = t["reviewer"]
            req = Request(
                self.book,
                "planning",
                task,
                f"审读{task}",
                self.s,
                dict(packet=t["packet"]),
                branch=self.doc.branch,
            )
            ref = RecordRef(self.book, "审读", task, 1)
            result = self.gateway.approval.prepare(
                self.gateway,
                req,
                (job,),
                limits=Block("限制", view.limits, ref, "private"),
                basis=Block("私有依据", view.basis, ref, "private"),
                profile=self.release.profiles.get(RoundKey("W01")),
            )
            return "W01", (result.job, lambda: result.run(self.gateway, self._claim))
        self.gateway.approval.require_packet(job.request, self.doc.chapter, t["packet"])
        check(not t["selected"], "completed_reading")

        def validate(value):
            try:
                judge(value)
            except ValueError:
                return False
            return True

        def save(c, current, answer, ref):
            check(
                self.edit._bound(c).digest == decision.digest and self.edit.record(c) == row,
                "changed_reading",
            )
            result = judge(answer.value)
            stamp = ledger.signature(row, t["packet"], ref, answer.value)
            cur = c.execute(
                """UPDATE reading_turns SET selected=? WHERE book_id=? AND task_id=?
               AND packet=? AND selected IS NULL""",
                (stamp, self.book, t["task_id"], t["packet"]),
            )
            check(cur.rowcount == 1, "changed_reading")
            if card == "W06" and result != "trial":
                ledger.close(c, row, result)
            return Change(current, (RecordRef(self.book, "试读判词", t["task_id"], 1),))

        return card, (
            job,
            lambda: submit(
                self.gateway, job, self._claim, expected=t["packet"], check=validate, write=save
            ),
        )

    def _next(self):
        row = self.db.read(self.edit.record)
        if row and row["status"] != "reviewing":
            if row["status"] in ("original", "retired", "adopted"):
                self.db.read(lambda c: recover(c, self.release, self.doc))
            return row["status"], None
        if "segments" in self.doc.manifest:
            decision = (
                self.db.read(self.edit._bound)
                if self.edit.comparison.confirm(self.edit.report)
                else None
            )
            check(decision, "stale_comparison")
            if not materials.focus(decision, self.edit.report):
                return "original", None
        decision, view, original = self.edit._basis()
        self.group = getattr(original, "group", None)
        topic = materials.focus(decision, self.edit.report)
        check(not row or topic and row["focus"] == topic.digest, "changed_reading")
        if not topic:
            return "original", None
        first = self.db.read(lambda c: ledger.turn(c, row, "W06")) if row else None
        agg = decision.aggregate
        if not first or not first["selected"]:
            blocks = materials.inquiry(self.doc, agg, topic, original, view)
            step = self._turn(
                row,
                decision,
                view,
                topic,
                "W06",
                blocks,
                lambda v: materials.diagnose(agg, topic, v, self.group),
            )
            if step[0] != "refused":
                return step

            def decline(c):
                self.edit._bound(c)
                ledger.close(c, row, "original")

            self.db.write(decline)
            return "original", None
        value = self.db.read(lambda c: ledger.selected(c, row, "W06"))
        check(materials.diagnose(agg, topic, value, self.group) == "trial", "no_trial")
        if not row["trial"]:
            last = self.db.read(self.edit._last)
            if last and last["turn"] >= 2 or not self._funds():

                def keep(c):
                    self.edit._bound(c)
                    ledger.close(c, row, "original")

                self.db.write(keep)
                return "original", None
            self.edit.schedule()
            row = self.db.read(self.edit.record)
        stage = self.edit.status()
        if stage != "assemble":
            if stage in ("W01", "V04"):
                return stage, (self.edit.job(), self.edit.execute)
            return stage, (None, self.edit.execute)
        _, repair, area, draft = self.edit._prepare()
        check(row["trial"] == repair["writer"], "wrong_reading_branch")
        saved, _ = handoff._read_call(self.release, draft)
        check(saved.status == "accepted" and saved.result.reply, "incomplete_trial")
        part = saved.result.reply.content
        ballot = self.db.read(lambda c: ledger.turn(c, row, "W05"))
        try:
            patch.splice(area, self.doc, part)
        except MaterialError:
            check(not ballot, "changed_reading")
            status = "original"
        else:
            pair = (part, area.original.quote) if row["swap"] else (area.original.quote, part)

            def decide(answer):
                return p.choose(answer, pair, row["swap"])

            if not ballot or not ballot["selected"]:
                blocks = materials.blind(self.doc, original, view, row["trial"], area, value, pair)
                step = self._turn(row, decision, view, topic, "W05", blocks, decide)
                if step[0] != "refused":
                    return step
                status = "original"
            else:
                status = decide(self.db.read(lambda c: ledger.selected(c, row, "W05")))

        def commit():
            self.edit.finish = status, row, ballot
            try:
                return assembly.commit(self.edit, repair, draft, area, retain=status != "verify")
            finally:
                self.edit.finish = None

        return "assemble", (None, commit)

    def schedule(self):
        return self._next()[0]

    def job(self):
        _, action = self._next()
        check(action and action[0], "no_reading_job")
        return action[0]

    def execute(self):
        stage, action = self._next()
        check(
            action and stage in ("W01", "V04", "W06", "W05", "assemble", "refresh"),
            "no_reading_step",
        )
        return action[1]()

    def settle(self, comparison, report):
        return ledger.settle(self.release, comparison, report)
