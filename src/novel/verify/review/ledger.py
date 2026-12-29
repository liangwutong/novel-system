"""One review per candidate. Rebuild the effective changes from selected V02 replies."""

import json
from dataclasses import asdict, dataclass, field, replace

from novel.core.material import Domain, Request, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile.model import canonical
from novel.verify import extract
from novel.verify.overlap.internal import Question, history, scan
from novel.workflow import graph

from . import judgment, materials
from .protocol import Comparison, Reading, Rewrite


def encode(questions):
    def pinned(c):
        data = [c.text_sha256, [asdict(s) for s in c.spans]]
        if c.source.domain == Domain.FINAL:
            data.append(c.source.local_id)
        return data

    return canonical([[q.id, q.reason, [pinned(c) for c in q.citations]] for q in questions])


def restore(data, draft, locked=()):
    def quote(h, spans, chapter=None):
        check(
            chapter is None or type(chapter) is int and 0 < chapter <= len(locked),
            "wrong_review_source",
        )
        version = locked[chapter - 1].version if chapter else draft.version
        check(h == version.text.sha256, "wrong_review_source")
        return version.cite(tuple(Span(**v) for v in spans))

    return tuple(
        Question(k, reason, tuple(quote(*v) for v in citations))
        for k, reason, citations in json.loads(data)
    )


def task_id(c, b):
    return c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]


def session(c, snapshot, aggregate, questions, *, create=False, locked=()):
    draft = aggregate.candidate
    b = snapshot.book_id
    s = c.execute(
        "SELECT * FROM candidate_reviews WHERE book_id=? AND writer=?", (b, draft.writer)
    ).fetchone()
    if s:
        check(
            s["original"] == aggregate.digest
            and (questions is None or s["questions"] == encode(questions)),
            "changed_review",
        )
        return s
    if not create:
        return None
    check(restore(encode(questions), draft, locked) == tuple(questions), "wrong_review_source")
    task = task_id(c, b)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                task, "check", snapshot.snapshot_id, "核验整章", "V02", chapter=draft.chapter
            ),
        ),
        (graph.Edge(task, draft.extract_task),),
    )
    c.execute(
        "INSERT INTO candidate_reviews(book_id,writer,task_id,original,questions) VALUES(?,?,?,?,?)",
        (b, draft.writer, task, aggregate.digest, encode(questions)),
    )
    return s


@dataclass(frozen=True)
class Report:
    receipt: int
    digest: str
    status: str
    aggregate: extract.Aggregate = field(repr=False)
    verdict: Comparison = field(repr=False)
    questions: tuple[Question, ...] = field(repr=False)
    decisions: tuple[tuple[str, str], ...]
    hard_targets: tuple[tuple[int, str], ...] = ()

    @property
    def passed(self):
        return self.status == "passed"

    @property
    def repairs(self):
        if self.status != "revision":
            return ()
        return tuple(row for row in self.verdict.逐项裁定 if isinstance(row, Rewrite))


def review_mode(ctx, reading, verdict, changed):
    """A late disclosure invalidates a first comparison. Never treat a patch as approval."""
    if reading is None and (ctx.independent or (verdict and verdict.重大首次披露)):
        return "independent"
    if verdict is None or changed:
        return "compare"
    return None


def disposition(value):
    outcomes = {d.判定 for d in value.逐项裁定}
    for key, label in (
        ("补查证据", "evidence"),
        ("更正记录", "disputed"),
        ("已锁硬期限无法补救", "blocked"),
        ("返修正文", "revision"),
    ):
        if key in outcomes:
            return label
    check(outcomes == {"通过"}, "unknown_outcome")
    return "passed"


def enroll(c, store, snapshot, parent, questions):
    from novel.verify.semantic.ledger import results as findings

    aggregate = extract.results(c, store, snapshot, parent)
    findings(c, store, snapshot, writer=aggregate.candidate.writer)
    session(c, snapshot, aggregate, questions, create=True, locked=history(c, store, snapshot))


def reopen_reading(c, store, snapshot, parent):
    from novel.verify.reading import question

    chain = Chain(c, store, snapshot, parent)
    if chain.reading_check:
        return
    draft = chain.aggregate.candidate
    check(
        chain.receipt and chain.status == "passed" and question(c, store, snapshot, draft),
        "no_reading_gap",
    )
    b = snapshot.book_id
    root = task_id(c, b)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                root, "check", snapshot.snapshot_id, "核阅读疑点", "V02", chapter=draft.chapter
            ),
        ),
        (graph.Edge(root, chain.root),),
    )
    c.execute(
        "INSERT INTO reading_rechecks VALUES(?,?,?,?,NULL,NULL,NULL)",
        (b, draft.writer, len(chain.refs), root),
    )


class Chain:
    def __init__(self, c, store, snapshot, parent, questions=None):
        original = extract.results(c, store, snapshot, parent)
        draft = original.candidate
        self.session = session(c, snapshot, original, questions)
        check(self.session, "missing_review")
        self.store = store
        locked = history(c, store, snapshot)
        supplied = restore(self.session["questions"], draft, locked)
        extras = None
        self.root = self.session["task_id"]
        self.book = b = snapshot.book_id
        self.snapshot = snapshot
        task = graph.current(c, b, self.root)
        check(graph.valid(c, task), "stale_review")
        self.pending = None
        self.refs = []
        self.reading = None
        self.verdict = None
        self.status = None
        self.seen = set()
        self.checked_results = set()

        from novel.verify.semantic import handoff

        self.recheck = self.reading_check = False
        self.before_reading = None
        referral = c.execute(
            "SELECT * FROM reading_rechecks WHERE book_id=? AND writer=?", (b, draft.writer)
        ).fetchone()
        reading_question = None
        renewal = c.execute(
            "SELECT * FROM semantic_rechecks WHERE book_id=? AND writer=?", (b, draft.writer)
        ).fetchone()
        findings = handoff.results(c, store, snapshot, writer=draft.writer)

        def prepare(agg):
            nonlocal extras
            raised = tuple(
                q
                for q in scan(
                    draft.version, agg.changes, history=((f.version, f.changes) for f in locked)
                )
                if not q.retained
            )
            if extras is None:
                # Keep only independent questions when a correction changes the scan.
                extras = tuple(q for q in supplied if q not in raised)
            self.questions = (*raised, *extras)
            context = materials.prepare(
                c,
                store,
                snapshot,
                parent,
                questions=(*self.questions, reading_question)
                if reading_question
                else self.questions,
                aggregate=agg,
                orig=original,
            )
            if reading_question:
                context = replace(
                    context,
                    issues=tuple(
                        replace(
                            i,
                            kind="阅读事实",
                            text="回到所引原段，查明这处阅读疑点是否改变事实、所知或承诺。",
                        )
                        if i.question == reading_question.id
                        else i
                        for i in context.issues
                    ),
                )
            return handoff.attach(context, findings)

        self.context = prepare(original)
        self.mode = review_mode(self.context, None, None, False)
        self.basis = fingerprint([snapshot.snapshot_id, original.digest, self.session["questions"]])
        self.basis = handoff.incorporate(self.basis, findings)
        rows = c.execute(
            """SELECT p.*,t.state,t.result_ref,d.status AS result_status,d.content
            FROM candidate_review_turns p JOIN tasks t USING(book_id,task_id)
            LEFT JOIN dispatch_replies d ON d.book_id=t.book_id AND d.task_id=t.task_id
            AND d.result_ref=t.result_ref WHERE p.book_id=? AND p.writer=? ORDER BY step""",
            (b, draft.writer),
        )
        for row in rows:
            check(
                self.pending is None
                and row["step"] == self.step
                and row["mode"] == self.mode
                and row["basis"] == self.basis,
                "review_order",
            )
            if row["state"] != "done":
                check(row["state"] != "stale", "stale_review")
                self.pending = row
                continue
            check(row["result_status"] == "accepted", "unselected_review")
            value = self.model.model_validate_json(row["content"])
            self.refs.append(row["result_ref"])
            self.basis = fingerprint(
                [self.basis, row["packet"], row["result_ref"], value.model_dump()]
            )
            self._advance(value, prepare)
            if renewal and renewal["start_after"] == len(self.refs):
                self._receipt(c, task)
                check(self.status == "evidence" and self.receipt, "wrong_review_renewal")
                extra = handoff.results(c, store, snapshot, writer=draft.writer, supplement=True)
                handoff.require_evidence(self.verdict, extra)
                self.basis = handoff.incorporate(self.basis, extra)
                findings += extra
                self.context = handoff.attach(self.context, extra)
                self.recheck = True
                self.root = renewal["task_id"]
                self.session = renewal
                task = graph.current(c, b, self.root)
                check(graph.valid(c, task), "stale_review")
                self.status, self.mode = None, "compare"
            if referral and referral["start_after"] == len(self.refs):
                from novel.verify.reading import question

                self._receipt(c, task)
                reading_question = question(c, store, snapshot, draft)
                check(
                    self.status == "passed" and self.receipt and reading_question,
                    "wrong_reading_renewal",
                )
                self.before_reading = self.result()
                self.basis = fingerprint([self.basis, encode((reading_question,))])
                self.context = prepare(self.aggregate)
                self.recheck = self.reading_check = True
                self.root = referral["task_id"]
                self.session = referral
                task = graph.current(c, b, self.root)
                check(graph.valid(c, task), "stale_review")
                self.status, self.mode = None, "compare"
        check(not referral or self.reading_check, "unbound_reading_renewal")
        check(not renewal or self.recheck, "unbound_review_renewal")
        self._receipt(c, task)

    def _receipt(self, c, task):
        self.aggregate = self.context.aggregate
        self.receipt = 0
        b, snapshot = self.book, self.snapshot
        if self.session["status"]:
            req = self.request()
            receipt = c.execute(
                """SELECT receipt_id,input_sha256 FROM receipts WHERE book_id=?
                AND operation='candidate_review' AND request_id=? AND task_id=? AND expected=? AND actual=?""",
                (b, req.request_id, self.root, snapshot.snapshot_id, snapshot.snapshot_id),
            ).fetchone()
            check(
                receipt
                and receipt[1] == req.fingerprint
                and task["state"] == "done"
                and task["result_ref"] == self.session["digest"] == self.basis
                and self.session["effective"] == self.aggregate.digest
                and self.session["status"] == self.status,
                "unbound_review",
            )
            self.receipt = int(receipt[0])
            if self.new_comparison:
                follow = c.execute(
                    """SELECT s.task_id FROM successors s JOIN tasks t USING(book_id,task_id)
                    WHERE s.book_id=? AND s.receipt_id=? AND t.snapshot_id=? AND t.acceptance='C08'""",
                    (b, self.receipt, snapshot.snapshot_id),
                ).fetchall()
                check(len(follow) == 1, "missing_new_comparison")
                self.aggregate = replace(
                    self.aggregate,
                    candidate=replace(self.aggregate.candidate, comparison_task=follow[0][0]),
                )

    @property
    def new_comparison(self):
        """The original C08 is reusable only for the same facts and the same questions."""
        old = self.before_reading
        return bool(
            old
            and self.status in ("passed", "revision")
            and (
                old.aggregate.digest != self.aggregate.digest
                or old.questions != self.questions
                or self.status == "revision"
                and self.questions
            )
        )

    @property
    def model(self):
        return Reading if self.mode == "independent" else Comparison

    @property
    def step(self):
        return len(self.refs) + 1

    def packet(self):
        check(self.mode, "review_complete")
        return materials.build(self.context, self.mode, reading=self.reading)

    def _advance(self, value, prepare):
        packet = self.packet()
        if self.mode == "independent":
            judgment.assess(packet, value)
            self.reading = value
            self.mode = "compare"
            return
        self.verdict = value
        rows = judgment.corrected(packet, value)
        self.status = disposition(value)
        if self.reading is None and value.重大首次披露:
            # The next independent call contains no part of this discarded comparison.
            self.mode = "independent"
            self.status = None
            return
        if self.status == "passed" and not self.context.terminal:
            # No extra call for a matched observation. Replay the same bounded
            # check when recovering a partially completed review.
            issues = judgment.recheck_results(packet, value) - self.checked_results
            if issues:
                self.checked_results.update(issues)
                self.context = replace(
                    self.context,
                    issues=tuple(
                        replace(i, text=i.text + judgment.RECHECK_RESULT) if i.id in issues else i
                        for i in self.context.issues
                    ),
                )
                self.status = None
                self.mode = "compare"
                return
        if self.status == "disputed":
            old = self.context.aggregate

            def mark(changes):
                return fingerprint(
                    [
                        [
                            r.item.model_dump(),
                            [[q.sha256, [asdict(s) for s in q.spans]] for q in r.citations],
                        ]
                        for r in changes
                    ]
                )

            self.seen.add(mark(old.changes))
            key = mark(rows)
            if key not in self.seen and len(self.seen) <= 2:
                updated = replace(
                    old, changes=rows, digest=fingerprint([old.digest, self.basis, key])
                )
                self.context = prepare(updated)
                self.status = None
        self.mode = review_mode(self.context, self.reading, value, self.status is None)

    def request(self):
        check(self.status and self.mode is None, "review_pending")
        return Request(
            self.book,
            "planning",
            self.root,
            f"整章核验{self.root}",
            self.snapshot,
            dict(status=self.status, effective=self.aggregate.digest, basis=self.basis),
            branch=self.aggregate.candidate.branch,
        )

    def result(self):
        check(self.receipt and self.verdict, "review_uncommitted")
        by_id = {d.项号: d.判定 for d in self.verdict.逐项裁定}
        answers = tuple((i.question, by_id[i.id]) for i in self.context.issues if i.question)
        return Report(
            self.receipt,
            self.basis,
            self.status,
            self.aggregate,
            self.verdict,
            self.questions,
            answers,
            tuple(
                (i.id, i.target)
                for i in self.context.issues
                if i.target and by_id[i.id] == "返修正文"
            ),
        )


def results(c, store, snapshot, parent):
    return Chain(c, store, snapshot, parent).result()


def assessed(c, store, snapshot, parent):
    report = results(c, store, snapshot, parent)
    check(report.status in ("passed", "revision"), "unsettled_review")
    return report.aggregate


def effective(c, store, snapshot, parent):
    result = results(c, store, snapshot, parent)
    check(result.passed, "review_not_approved")
    return result.aggregate


def overlap_verdicts(store):
    def verdicts(c, snapshot, parent, digest, questions):
        chain = Chain(c, store, snapshot, parent)
        report = chain.result()
        check(
            report.passed
            and report.aggregate.digest == digest
            and encode(report.questions) == encode(questions),
            "unresolved_overlap",
        )
        receipt = report.receipt
        if chain.before_reading and not chain.new_comparison:
            receipt = chain.before_reading.receipt
        decisions = dict(report.decisions)
        return receipt, {q.id: decisions.get(q.id) for q in questions}

    return verdicts
