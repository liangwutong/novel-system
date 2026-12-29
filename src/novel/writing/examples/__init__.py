"""H15. Open an independent, public P08 question before approving a particular W04."""

import re
from dataclasses import dataclass, replace

from novel.core.material import Citation, Domain, RecordRef, Request
from novel.core.material.model import check
from novel.learning.question import Topic
from novel.learning.question.protocol import trigger
from novel.memory.inquiry import Topic as InquiryTopic
from novel.memory.search import Query
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing.release.projection import Assignment

from .selection import WRITER_LIMITS, prepare
from .selection import Access as Access


@dataclass(frozen=True, slots=True)
class Voice:
    """A switch is relative to the actual preceding scene. A sample must be in the visible material."""

    register: str = ""
    previous: tuple[str, str] | None = None
    sample: Citation | None = None
    follow_viewpoint: bool = False


def _topic(run, plan, view, row, voice):
    return _scoped(run, view, _projection(run, plan, view, row, voice))


def _scoped(run, view, topic):
    """Reopen an issued L04 under its original parent, including independent W03 choices."""
    if not trigger(topic):
        return topic
    issued = run.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM learning_questions WHERE book_id=? AND parent=? AND topic=?",
            (run.book, topic.parent.task_id, topic.scope()),
        ).fetchone()
    )
    if issued:
        return topic
    # D13 may append scene continuity and viewpoint instructions AFTER the width.
    # Keep those approved instructions and the seam. Do not forward private P08 voice notes.
    width = next(b.text for b in view.blocks if b.slot == "篇幅")
    basis = tuple(
        replace(b, text=original.text.replace(width, "", 1)) if original.slot == "叙述" else b
        for b, original in zip(topic.basis, view.writer_blocks, strict=True)
    )
    return replace(topic, basis=basis, limits=replace(topic.limits, text=WRITER_LIMITS))


def _projection(run, plan, view, row, voice):
    assignment = Assignment.model_validate_json(row["response"])
    check(
        view.accept(assignment) and (not plan.pending or run.allow_questions),
        "incomplete_writer_assignment",
    )
    text = assignment.给主笔的任务
    source = RecordRef(run.book, "公开任务", row["task_id"], row["turn"])
    # Preserve the original question fingerprint for previously issued requests.
    width = next(b.text for b in view.blocks if b.slot == "篇幅")
    materials = tuple(
        replace(b, text=b.text.removesuffix(width)) if b.slot == "叙述" else b
        for b in view.writer_blocks
    )
    sample = voice.sample
    if sample:
        check(
            sample.source.domain is Domain.FINAL
            and sample.source.owner_id == run.book
            and sample.source.local_id <= run.snapshot.last_chapter
            and any(b.slot == "本书原段" and b.source == sample for b in materials),
            "unapproved_sample",
        )
    # Only the trigger may consult the classification. Private I04 notes never enter L04.
    style = voice.register
    check(not style or style in text, "unapproved_register")
    explicit = bool(
        style
        or re.search(
            r"(?:^|[。！？；，])(?:请|要求)?(?:采用|使用|保持|沿用|用)[^。！？；，]{0,20}(?:语体|文风|口吻|笔调|语言风格)",
            text,
        )
    )
    explicit |= any(
        item.category == "叙述与阅读感受"
        and item.note.类别 == "明确"
        and re.search("语体|文风|口吻|笔调|语言风格", item.note.解释)
        for item in plan.graph.memory.intent.items
    )
    changed = (
        voice.previous != (view.viewpoint, style)
        if voice.previous is not None
        else voice.follow_viewpoint and view.viewpoint_changed
    )
    names = {view.viewpoint, *view.hidden}
    for block in view.blocks:
        if block.slot == "称谓":
            names.update(block.text.split("、"))
    for r in plan.graph.memory.records:
        if r.subject:
            names.add(r.name)
        if r.target:
            names.add(r.content)
    names.difference_update(("", "无", "待证", "未说明", "全知", "旁观"))
    parent = Request(
        run.book,
        "planning",
        row["reviewer"],
        f"学例{row['writer']}",
        run.snapshot,
        dict(
            public=row["result_ref"],
            scene=run.scene,
            context=row["context"],
            style=style,
            previous=voice.previous,
            sample=sample.sha256 if sample else None,
        ),
        branch=plan.branch,
    )
    return Topic(
        parent,
        f"语体{row['task_id']}",
        "语体",
        "主笔",
        view.viewpoint,
        plan.chapter,
        run.snapshot.last_chapter,
        run.moment,
        Block("任务", text, source),
        tuple(replace(b, slot="本书依据") for b in materials),
        Block("可变处", view.freedom, source),
        Block(
            "外查限制", "只选完整单场的对话或动作往返。不得外送专名、独有设定或本书计划。", source
        ),
        tuple(sorted(names)),
        first=plan.chapter == run.scene == 1,
        explicit=explicit,
        changed=changed,
        sample=sample is not None,
    )


def _slot(c, run, row):
    return c.execute(
        "SELECT * FROM writer_examples WHERE book_id=? AND writer=?", (run.book, row["writer"])
    ).fetchone()


def _next(run):
    return run.db.read(
        lambda c: c.execute(
            "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (run.book,)
        ).fetchone()[0]
    )


class Examples:
    def __init__(
        self,
        desk,
        selector=None,
        rights=None,
        *,
        voice=Voice(),
        profile=None,
        focus="",
        comparison_reader=None,
    ):
        self.desk, self.selector, self.rights = desk, selector, rights
        self.voice, self.profile, self.focus = voice, profile, focus
        self.comparison_reader = comparison_reader
        self.ledger = self.package = None

    def status(self, run, row):
        check(run.service is self.desk.service, "wrong_learning_book")
        return {None: "learning", "select": "L05", "lookup": "W02"}.get(
            row["example_status"], "W01"
        )

    def lookup(self, run):
        """A mandatory H02 ticket, not an authorization to resume the author."""
        plan, view, row, _ = run._state()
        check(self.status(run, row) == "W02", "not_a_lookup")
        topic = _topic(run, plan, view, row, self.voice)
        item = self.desk.pending_lookup(topic)
        check(item, "stale_question")
        condition = (
            "开篇尚无已锁正文，须先核准已获准的本书依据。"
            if not topic.cutoff
            else "须按当前视角与时点回查本书原句。"
        )
        return InquiryTopic(
            1, item["问题"], condition, Query(item["对象"] + " " + item["问题"]), hard=True
        )

    def execute(self, run):
        plan, view, row, _ = run._state()
        check(run._status(row) == "W01", "not_before_approval")
        stage = self.status(run, row)
        topic = _topic(run, plan, view, row, self.voice)
        writer = row["writer"]

        def record(status, scope=None):
            def save(c):
                current = run._read(c)[2]
                check(
                    current["writer"] == writer
                    and current["reviewer"] == row["reviewer"]
                    and not current["decision"],
                    "changed_writer",
                )
                c.execute(
                    """INSERT INTO writer_examples(book_id,writer,reviewer,topic,scope,status)
                   VALUES(?,?,?,?,?,?)""",
                    (run.book, writer, row["reviewer"], topic.scope(), scope, status),
                )

            run.db.write(save)

        if stage == "L05":
            return self._select(run, plan, view, row, topic)
        check(stage == "learning", "example_not_due")
        if not trigger(topic):
            return record("inactive")
        desk = self.desk
        permit = desk.access(topic)
        if not permit or not permit.queries or not permit.reads:
            desk.decide(topic)
            return record("unavailable")
        scope = topic.scope(permit)
        question = run.db.read(
            lambda c: c.execute(
                "SELECT * FROM learning_questions WHERE book_id=? AND scope=?", (run.book, scope)
            ).fetchone()
        )
        if not question:
            desk.open(topic, run._claim(row["reviewer"]), _next(run))
        answer = desk.decide(topic)
        if answer["决定"] == "先查本书":
            return record("lookup", scope)
        if answer["决定"] != "请求范例" or answer["需读范围"]["粒度"] not in ("场景", "对话"):
            return record("local", scope)
        review = question and question["review_task"]
        if review:
            verdict = desk.review(topic, None, review)
        else:
            verdict = desk.review(topic, run._claim(row["reviewer"]), _next(run))
        raw = desk.release(topic) if verdict == "可发送" else None
        record("select" if raw else "local", scope)
        return raw

    def _select(self, run, plan, view, row, topic):
        record = run.db.read(lambda c: _slot(c, run, row))
        draft = None
        if self.selector and self.rights:
            base = run._plain(plan, view, row)
            draft = prepare(self, run, base, topic, record)
        pin = draft.fingerprint if draft else None

        def save(c):
            current = run._read(c)[2]
            check(current["writer"] == row["writer"] and not current["decision"], "changed_writer")
            updated = c.execute(
                """UPDATE writer_examples SET status=?,packet=?
                 WHERE book_id=? AND writer=? AND status='select'""",
                ("chosen" if pin else "empty", pin, run.book, row["writer"]),
            )
            check(updated.rowcount == 1, "changed_selection")

        run.db.write(save)
        return pin

    def draft(self, run, plan, view, row, base):
        record = run.db.read(lambda c: _slot(c, run, row))
        check(
            self.desk.service is run.service
            and self.selector
            and self.rights
            and record["status"] == "chosen",
            "missing_study",
        )
        topic = _topic(run, plan, view, row, self.voice)
        draft = prepare(self, run, base, topic, record)
        check(draft, "missing_selection")
        return draft

    def ready(self, draft):
        check(
            self.package
            and self.package.job == draft.job
            and self.ledger.ready(self.package) == draft.fingerprint,
            "stale_example",
        )

    def withdraw(self, run):
        """Only an unsent W04 can be replaced. Keep the old source and the prior decision."""

        def cleanup(c):
            p, _, row, _ = run._read(c)
            record = _slot(c, run, row)
            check(
                record and record["status"] == "chosen" and run.service is self.desk.service,
                "no_example",
            )
            check(
                not c.execute(
                    """SELECT 1 FROM task_calls WHERE book_id=? AND task_id=? AND state!='rejected'""",
                    (run.book, row["writer"]),
                ).fetchone(),
                "already_sent",
            )
            if row["decision"]:
                check(row["decision"] == "可发送", "assignment_denied")
                run._reschedule(c, p, row)
                c.execute(
                    """UPDATE send_reviews SET revoked=1 WHERE book_id=? AND packet=?""",
                    (run.book, record["packet"]),
                )
            else:
                check(
                    graph.current(c, run.book, row["reviewer"])["state"] == "ready"
                    and not c.execute(
                        "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?",
                        (run.book, row["reviewer"]),
                    ).fetchone(),
                    "review_pending",
                )
            c.execute(
                """UPDATE writer_examples SET status='withdrawn' WHERE book_id=? AND writer=?""",
                (run.book, row["writer"]),
            )

        run.db.write(cleanup)
