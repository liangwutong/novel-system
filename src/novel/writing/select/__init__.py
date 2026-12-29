"""J08. Select one complete approved branch and retain its identity through review."""

import json
from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph
from novel.writing.trials import Screen, verdict

from . import protocol as p


class Selection:
    def __init__(self, work):
        self.work = work
        self.flow = work.flow
        self.gateway = work.gateway

    def _row(self, c):
        return c.execute(
            "SELECT * FROM trial_selections WHERE book_id=? AND parent=?", self.flow.key
        ).fetchone()

    def _job(self, entries, basis, task):
        w, f = self.work, self.flow
        reviewer = w.receivers["W01"]
        receiver = w.receivers.get("W05", replace(reviewer, role="W05"))
        profile = w.profiles.get(p.KEY)
        req = Request(f.b, "planning", task, f"盲选{task}", f.snap, dict(basis=basis))
        return Job(
            req,
            ReplySchema(p.KEY, p.CASES, route=self.gateway.route_for(p.KEY, profile)),
            p.blocks(w, entries, task),
            receiver,
            "review",
            entries[0].report.draft.job.viewpoint,
            f.snap.last_chapter,
            w.moment,
            chapter=f.inputs.position.chapter,
            scene=1,
            reviewer=reviewer,
            profile=profile,
        )

    def _freeze(self, result):
        f = self.flow
        row = f.db.read(self._row)
        entries = result.eligible
        check(result.status != "pending", result.reason or "trial_dispute_pending")
        check(entries, "no_trial_available")
        if len(entries) == 1:
            check(not row, "trial_changed")
            return entries, None, None
        if not row:
            key = LogicalKey(f"{f.b}.task", "planning", "root", "W05", "trial", f.root)
            swap = f.s.runtime.choices.draw(key, "试写展示顺序", 2)
            task = f.next_task() + 1
            job = self._job(entries[::-1] if swap else entries, result.digest, task)
            packet = self.gateway.prepare(job).frozen.fingerprint

            def save(c):
                check(all(x.report.fence(c) for x in entries), "trial_changed")
                self.work._yield_root(c)
                c.execute(
                    """INSERT INTO trial_selections(book_id,parent,basis,swap,reviewer,ballot,packet)
                    VALUES(?,?,?,?,?,?,?)""",
                    (*f.key, result.digest, swap, task - 1, task, packet),
                )

            tasks = tuple(
                graph.Task(n, "check", f.snap.snapshot_id, label, role, chapter=job.chapter)
                for n, label, role in ((task - 1, "审盲读", "W01"), (task, "章盲读", "W05"))
            )
            f.add("章盲选", tasks, packet, save, (graph.Edge(task, task - 1),))
            row = f.db.read(self._row)
        check(row and row["basis"] == result.digest and row["ballot"], "trial_changed")
        shown = entries[::-1] if row["swap"] else entries
        job = self._job(shown, row["basis"], row["ballot"])
        check(self.gateway.prepare(job).frozen.fingerprint == row["packet"], "changed_ballot")
        return shown, row, job

    def order(self):
        check(not self.flow.plan._adoption(), "trial_already_selected")
        return tuple(e.branch for e in self._freeze(self.work.run())[0])

    def _vote(self, entries, row, job, releases):
        f, gw = self.flow, self.gateway
        task = row["reviewer"]
        if f.db.read(lambda c: graph.current(c, f.b, task)["state"]) != "done":
            views = [r._state()[1] for r in releases]
            ref = RecordRef(f.b, "审盲读", task, 1)

            def both(key):
                return "\n".join(dict.fromkeys(getattr(v, key) for v in views))

            req = Request(
                f.b, "planning", task, f"审盲读{task}", f.snap, dict(packet=row["packet"])
            )
            gate = gw.approval.prepare(
                gw,
                req,
                (job,),
                limits=Block("限制", both("limits"), ref, "private"),
                basis=Block("私有依据", both("basis"), ref, "private"),
                profile=self.work.profiles.get(RoundKey("W01")),
            )
            gate.run(gw, f.plan._claim)
        gw.approval.require_packet(job.request, job.chapter, row["packet"])
        texts = tuple(e.text for e in entries)

        def valid(answer):
            try:
                p.decide(answer, texts)
                return True
            except ValueError:
                return False

        def save(c, current, answer, ref):
            check(self._row(c) == row and all(e.report.fence(c) for e in entries), "trial_changed")
            return Change(current, (RecordRef(f.b, "盲选_" + row["packet"], row["ballot"], 1),))

        def state(c):
            return graph.current(c, f.b, row["ballot"])

        if f.db.read(state)["state"] != "done":
            submit(gw, job, f.plan._claim, expected=row["packet"], check=valid, write=save)
        raw = f.db.read(
            lambda c: journal.selected(c, f.b, row["ballot"], state(c)["result_ref"], p.KEY)
        )
        answer = p.ANSWER.validate_json(raw, strict=True)
        return p.decide(answer, texts), answer

    def _dispute(self, entries, indices, row, pair, answer):
        w, f = self.work, self.flow
        tasks = json.loads(row["disputes"])
        if not tasks:
            n = f.next_task()
            tasks = {entries[i].branch: n + j for j, i in enumerate(indices)}

            def save(c):
                check(self._row(c) == row, "trial_changed")
                self.work._yield_root(c)
                c.execute(
                    "UPDATE trial_selections SET disputes=? WHERE book_id=? AND parent=?",
                    (canonical(tasks), *f.key),
                )

            f.add(
                "盲读复核",
                tuple(
                    graph.Task(
                        t,
                        "check",
                        f.snap.snapshot_id,
                        "复核本稿",
                        "V02",
                        chapter=f.inputs.position.chapter,
                    )
                    for t in tasks.values()
                ),
                row["packet"],
                save,
            )
        check(set(tasks) == {entries[i].branch for i in indices}, "changed_dispute")
        screen = Screen(
            self.gateway,
            f.plan.store,
            w.receivers["V02"],
            f.plan.comparison,
            profile=w.profiles.get(verdict.KEY),
            claim=f.plan._claim,
        )
        survivors = list(entries)
        for i in indices:
            entry = entries[i]
            permit = next(x for x in pair.branches if x.branch == entry.branch)
            draft = entry.report.draft
            doc, _, compiled, _ = screen._open(permit, pair.stop, draft, entry.text)
            quote = (answer.甲引句, answer.乙引句)[i]
            issues = (
                (f"是否停在{pair.stop}", ()),
                (f"复核本稿原句『{quote}』与前态、视角、既定责任是否矛盾。", ()),
            )
            job = verdict.packet(screen, permit, draft, doc, issues, compiled, tasks[entry.branch])
            status, _ = verdict.adjudicate(screen, job, doc, len(issues), entry.report.fence)
            check(status != "pending", "trial_dispute_pending")
            if status != "clear":
                survivors.remove(entry)
        check(survivors, "no_trial_available")
        return survivors[0] if len(survivors) == 1 else None

    def _choose(self, result):
        entries, row, job = self._freeze(result)
        if job is None:
            return entries[0]
        pair, releases, _ = self.work._prepare()
        vote, answer = self._vote(entries, row, job, releases)
        if isinstance(vote, tuple):
            return self._dispute(entries, vote, row, pair, answer) or result.eligible[0]
        return result.eligible[0] if vote == "tie" else entries[vote]

    def choose(self):
        check(not self.flow.plan._adoption(), "trial_already_selected")
        return self._choose(self.work.run())

    def adopt(self):
        from novel.planning import chapter

        from .evidence import Decision, chosen

        f = self.flow
        if prior := f.plan._adoption():
            parent = prior["parent"]
            check(getattr(f, "root", parent) == parent, "changed_selection")

            def recover(c):
                row = c.execute(
                    "SELECT writer FROM trial_selections WHERE book_id=? AND parent=?",
                    (f.b, parent),
                ).fetchone()
                check(row and row[0], "trial_not_selected")
                chosen(c, f.b, row[0])

            f.db.read(recover)
            return f.plan.adopt()
        result = self.work.run()
        decision = Decision(self, result)
        pos = f.inputs.position
        req = chapter._default_id(pos.chapter, f.root, pos.rebuild or pos.boundary)
        return f.plan._approve(
            f.inputs, decision.candidate, req, decision.material, decision.save, decision=decision
        )

    def handoff(self):
        """Open the selected, exact prefix (or complete draft) without a second writer."""
        from .delivery import receive

        return receive(self.work, self.adopt().actual)

    def run(self):
        """Process the selected branch through E03. No memory or chapter is locked here."""
        from .delivery import receive

        return receive(self.work, self.adopt().actual, audit=True)
