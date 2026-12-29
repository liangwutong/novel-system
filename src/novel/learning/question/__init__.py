"""Local L04 decision → optional W01 → idempotent anonymous handoff."""

import json
from dataclasses import replace
from hashlib import sha256

from novel.core.material import RecordRef
from novel.core.runtime import LogicalKey
from novel.gateway.approval import record_verdict
from novel.gateway.approval.document import Verdicts, verified_texts
from novel.gateway.dispatch import DispatchError, Job, require
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import scale
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.materials import visible
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import Continue, Example, Lookup, Permit, Topic, choose, render, safe, trigger

__all__ = ["Permit", "Topic", "Desk", "trigger", "choose"]


def _digest(data):
    return sha256(data).hexdigest()


def _child(t, scope, task, card):
    return replace(
        t.parent,
        task_id=task,
        parent=t.parent.task_id,
        request_id=f"{card}_{task}",
        payload={"topic": scope},
    )


def _row(c, book, scope):
    return c.execute(
        "SELECT * FROM learning_questions WHERE book_id=? AND scope=?", (book, scope)
    ).fetchone()


def _history(c, t, scope):
    rows = c.execute(
        """SELECT released FROM learning_questions
        WHERE book_id=? AND chapter=? AND scope<>? AND released IS NOT NULL ORDER BY rowid""",
        (t.parent.book_id, t.chapter, scope),
    )
    return tuple(r[0] for r in rows)


def _unit(spec, stage):
    # Only a generic narrative unit is eligible for the anonymous question.
    form = spec.get("form")
    if form in ("长篇", "超长篇"):
        return "长篇整体" if stage == "开书" else "长篇局部"
    return ""


def _focus(t):
    if t.purpose == "主笔":
        focus = (
            "先听本书连续正文中各人怎样说话，按本场视角、处境和节奏判断。"
            "别的题材若能帮助眼前行文也可选。只宜借鉴事件走向、口气却会串入本书时，主笔不必读。"
        )
    elif t.stage in ("开书", "开卷"):
        focus = (
            "先对照相近题材、细分方向和叙述气质的长篇，关注核心设定如何持续产生选择与后果。"
            "若难处在人情或因果，也可跨题材寻找完整过程，不搬用具体设定。"
        )
    else:
        focus = (
            "找有相似利益牵制、选择或信息差的处境，看清前因和后效。"
            "不限题材，辨清本书人物能做什么、什么只在别的世界成立。"
        )
    return focus + (
        "本书已能解决、没有具体难处或范文干扰更大，直接继续。缺本书事实先查本书。"
        "若请求范例，眼前写法中仅在题材影响选择且允许匿名透露时以题材〔方向一、方向二〕开头，"
        "填实际方向，可只填一个，不确定就省略。关系与处境避开题材专名，写出谁在什么压力下如何选择。"
        "回避条件说明不能带进本书的语气、规则或情节。"
    )


def _review(t, row, raw, prior):
    titles = {
        "接收端": "件1　本地作品学习服务",
        "用途": "件1　仅检索授权范例。别号件1消息，按正文行计段。",
        "双时点": f"叙述截止{t.cutoff}，故事时点{t.moment}，{t.viewpoint}",
        "完整拟发件": raw.decode(),
        "限制": t.limits.text,
        "私有依据": "、".join(t.restricted) or "不得识别来源书或推定未决结果。",
    }

    def ref(n):
        return RecordRef(t.parent.book_id, "学习审核", row["task_id"], n)

    blocks = [
        replace(t.limits, slot=k) if k == "限制" else Block(k, v, ref(i), "private")
        for i, (k, v) in enumerate(titles.items(), 1)
    ]
    for i, past in enumerate(prior or (b"",), 7):
        blocks.append(Block("既发材料", past.decode() or "本章此前无外查。", ref(i), "private"))
    texts = {"件1消息": raw.decode(), "限制": titles["限制"], "私有依据": titles["私有依据"]}
    texts.update({f"既发材料{i}": p.decode() for i, p in enumerate(prior, 1)})

    def check(value):
        return verified_texts(value, texts, [("件1消息",)], [set(titles)])

    return tuple(blocks), check


class Desk:
    def __init__(
        self, planner, reviewer, access, reader, auditor, *, plan_profile=None, review_profile=None
    ):
        require(
            planner.service is reviewer.service and reviewer.approval is not None, "review_scope"
        )
        self.planner, self.reviewer = planner, reviewer
        self.service = planner.service
        self.book, self.db = self.service.book, self.service.db
        self.access = access
        self.reader, self.auditor = reader, auditor
        self.plan_profile, self.review_profile = plan_profile, review_profile

    def _permit(self, t):
        require(t.parent.book_id == self.book, "wrong_book")
        if trigger(t) and self.planner.committer.current() == t.parent.expected:
            p = self.access(t)
            if p and p.queries and p.reads:
                return p
        return None

    def _job(self, t, task, scope, *, blocks=None, quota=None, focused=True):
        review = blocks is not None
        if review:
            gw, profile, receiver = self.reviewer, self.review_profile, self.auditor
            key, shape, purpose = RoundKey("W01"), Verdicts, "review"
        else:
            gw, profile, receiver = self.planner, self.plan_profile, self.reader
            key, shape, purpose = RoundKey("L04"), (Continue, Lookup, Example), "planning"
        req = _child(t, scope, task, key.card)
        if not review:
            permit = self.access(t)
            require(permit and t.scope(permit) == scope, "permission_changed")
            reason = f"{t.stage}　{t.event or '开放选择'}　{t.purpose}"
            reason += (
                "。从已有任务判断面向哪类读者、叙述口气、人物眼下处境和本段作用。"
                "只把最影响本次选读的一处难题匿名写清。长期变化要找缘起、改变和后证，"
                "只学说话或反应时保留足以听懂的前后文。不要写书名、人名、作者或精确章位。"
            )
            if focused:
                reason += _focus(t)
            spec = self.db.read(lambda c: scale.read_spec(c, self.book))
            if spec:
                unit = _unit(spec, t.stage)
                reason += "\n" + scale.guidance(
                    {"form": spec.get("form"), "chapters": spec.get("chapters")}, stage="学习"
                )
                if unit:
                    reason += f" 本次考虑{unit}。"
                reason += (
                    "眼前写法只提具体难处，需读范围写明从哪个举动到什么反应或后果。"
                    "勿透露本书身份、卷章安排或字数。原有选读范围不扩大。"
                )
            blocks = (
                replace(t.task, text=reason + "\n" + t.task.text),
                *t.basis,
                t.choice,
                replace(
                    t.limits, text=t.limits.text + "\n余量" + canonical(quota or permit.budget)
                ),
            )
        require(visible(req, key, blocks, purpose, t.cutoff, t.moment) == blocks, "outside_scope")
        schema = ReplySchema(key, shape, route=gw.route_for(key, profile))
        return Job(
            req,
            schema,
            blocks,
            receiver,
            purpose,
            t.viewpoint,
            t.cutoff,
            t.moment,
            chapter=t.chapter,
            profile=profile,
            optional=True,
        )

    def _attach(self, t, lease, job, scope, permit, *, history=None):
        task = job.request.task_id
        review = history is not None
        gw = self.reviewer if review else self.planner
        packet = gw.prepare(job).frozen.fingerprint
        req = replace(
            t.parent,
            request_id="open_" + job.request.request_id,
            payload={"scope": scope, "packet": packet},
        )

        def attach(c, head):
            current = self.access(t)
            require(current == permit, "permission_changed")
            card = job.schema.key.card
            graph.add(
                c,
                self.book,
                req.run_id,
                (
                    graph.Task(
                        task,
                        "check",
                        head.snapshot_id,
                        scope,
                        card,
                        parent=req.task_id,
                        optional=True,
                    ),
                ),
            )
            if review:
                require(_history(c, t, scope) == history, "history_changed")
                n = c.execute(
                    """UPDATE learning_questions SET review_task=?,review_packet=?
                  WHERE book_id=? AND scope=? AND released IS NULL""",
                    (task, packet, self.book, scope),
                )
                require(n.rowcount == 1, "review_exists")
            else:
                # Stable U11 draws make the exact approved handoff replayable.
                draw = self.service.runtime.choices.draw
                salt = [draw(lease.key, f"question-{task}-{i}", 2**62) for i in (1, 2)]
                anonymous = _digest(canonical([scope, salt]).encode())[:32]
                c.execute(
                    """INSERT INTO learning_questions(book_id,scope,parent,task_id,chapter,packet,anonymous,topic,quota)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        self.book,
                        scope,
                        req.task_id,
                        task,
                        t.chapter,
                        packet,
                        anonymous,
                        t.scope(),
                        canonical(current.budget),
                    ),
                )
            return Change(head, (RecordRef(self.book, "学习任务", task, 1),), successors=(task,))

        gw.committer.apply("question_open", req, guard=self.service.guard(lease, req), write=attach)
        return packet

    def open(self, t, lease, task):
        permit = self._permit(t)
        if not permit:
            return None
        scope = t.scope(permit)
        row = self.db.read(lambda c: _row(c, self.book, scope))
        if row:
            return row["task_id"]
        self._attach(t, lease, self._job(t, task, scope, quota=permit.budget), scope, permit)
        return task

    def _claim(self, task):
        return self.service.claim(
            task, "学习", LogicalKey(f"{self.book}.task", "study", "root", "question", "main", task)
        )

    def _discard_unsent(self, t):
        # Optional tasks with no outstanding or received call can release their parent.
        def discard(c):
            rows = c.execute(
                """SELECT q.task_id,q.review_task FROM learning_questions q
                WHERE book_id=? AND topic=? AND released IS NULL""",
                (self.book, t.scope()),
            ).fetchall()
            for row in rows:
                task = row["review_task"] or row["task_id"]
                child = graph.current(c, self.book, task)
                if child["state"] in ("done", "stale"):
                    continue
                require(
                    child["state"] in ("ready", "waiting", "blocked")
                    and not c.execute(
                        """SELECT 1 FROM task_calls
                       WHERE book_id=? AND task_id=? AND state!='rejected'""",
                        (self.book, task),
                    ).fetchone(),
                    "reconcile_required",
                )
                graph.skip(c, self.book, task, "empty")
                if not row["review_task"]:
                    c.execute(
                        "UPDATE learning_questions SET outcome=? WHERE book_id=? AND task_id=?",
                        (Continue(决定="直接继续").model_dump_json(), self.book, task),
                    )

        self.db.write(discard)

    def decide(self, t):
        p = self._permit(t)
        if not p:
            self._discard_unsent(t)
            return {"决定": "直接继续"}
        scope = t.scope(p)
        row = self.db.read(lambda c: _row(c, self.book, scope))
        require(row, "unknown_question")
        if not row["outcome"]:
            task = row["task_id"]

            def save(c, head, answer, ref):
                require(self.access(t) == p, "permission_changed")
                value = answer.value
                if isinstance(value, Example):
                    # A form inferred solely from a chapter count stays on the book side.
                    spec = scale.read_spec(c, self.book)
                    unit = _unit(spec, t.stage) if spec.get("form") else ""
                    if unit and unit not in value.眼前写法:
                        value = value.model_copy(update={"眼前写法": f"{unit}。{value.眼前写法}"})
                    if not safe(value, t):
                        value = Continue(决定="直接继续")
                c.execute(
                    "UPDATE learning_questions SET outcome=? WHERE book_id=? AND scope=?",
                    (value.model_dump_json(), self.book, scope),
                )
                return Change(head, (RecordRef(self.book, "学习分流", task, 1),))

            quota = json.loads(row["quota"])
            job = self._job(t, task, scope, quota=quota)
            # Resume a pre-existing question only with its exact frozen packet.
            if self.planner.prepare(job).frozen.fingerprint != row["packet"]:
                job = self._job(t, task, scope, quota=quota, focused=False)
            submit(
                self.planner,
                job,
                self._claim,
                expected=row["packet"],
                check=lambda _: True,
                write=save,
            )
            row = self.db.read(lambda c: _row(c, self.book, scope))
        return json.loads(row["outcome"])

    def pending_lookup(self, t):
        p = self._permit(t)
        row = p and self.db.read(lambda c: _row(c, self.book, t.scope(p)))
        if row and row["outcome"]:
            result = json.loads(row["outcome"])
            if result["决定"] == "先查本书":
                return result

    def _proposal(self, c, t, p):
        scope = t.scope(p)
        row = _row(c, self.book, scope)
        if not row or not row["outcome"] or json.loads(row["outcome"])["决定"] != "请求范例":
            return None
        value = Example.model_validate_json(row["outcome"])
        require(safe(value, t), "unsafe_question")
        return row, render(value, p, row["anonymous"]), _history(c, t, scope)

    def review(self, t, lease, task):
        p = self._permit(t)
        if not p:
            self._discard_unsent(t)
            return None
        proposal = self.db.read(lambda c: self._proposal(c, t, p))
        require(proposal, "no_proposal")
        row, raw, prior = proposal
        scope = row["scope"]
        blocks, check = _review(t, row, raw, prior)
        job = self._job(t, task, scope, blocks=blocks)

        def verdict(c):
            return c.execute(
                """SELECT decision,history,packet,request_id FROM send_reviews
                WHERE book_id=? AND target_task=? ORDER BY review_id DESC LIMIT 1""",
                (self.book, row["task_id"]),
            ).fetchone()

        if row["review_task"] == task:
            result = self.db.read(verdict)
            if result and result["request_id"] == job.request.request_id:
                return result[0]
            expected = row["review_packet"]
            if self.reviewer.prepare(job).frozen.fingerprint != expected:
                self._discard_unsent(t)
                return None
        else:
            if row["review_task"]:
                previous = self.db.read(verdict)
                require(
                    previous and previous[0] == "可发送" and not row["released"], "review_exists"
                )
                prior_hash = _digest(canonical(tuple(_digest(b) for b in prior)).encode())
                require(
                    previous["history"] != prior_hash or previous["packet"] != _digest(raw),
                    "review_exists",
                )
            expected = self._attach(t, lease, job, scope, p, history=prior)

        def save(c, head, answer, ref):
            require(self.access(t) == p and _history(c, t, scope) == prior, "history_changed")
            history = _digest(canonical(tuple(_digest(b) for b in prior)).encode())
            receipt = record_verdict(
                c,
                job.request,
                ref,
                1,
                t.chapter,
                row["task_id"],
                _digest(raw),
                history,
                answer.value.条目[0].决定,
            )
            return Change(head, (receipt,))

        submit(self.reviewer, job, self._claim, expected=expected, check=check, write=save)
        return self.db.read(verdict)[0]

    def release(self, t):
        p = self._permit(t)
        if not p:
            return None

        def handoff(c):
            proposal = self._proposal(c, t, p)
            if not proposal:
                return None
            row, raw, prior = proposal
            if not row["review_task"]:
                return None
            req = _child(t, row["scope"], row["task_id"], "L04")
            history = tuple(_digest(b) for b in prior)
            self.reviewer.approval.require_packet(
                req,
                t.chapter,
                _digest(raw),
                connection=c,
                history=history,
                review_request=f"W01_{row['review_task']}",
            )
            require(
                graph.head(c, self.book) == req.expected and self.access(t) == p,
                "permission_changed",
            )
            if row["released"] is None:
                c.execute(
                    "UPDATE learning_questions SET released=? WHERE book_id=? AND scope=?",
                    (raw, self.book, row["scope"]),
                )
            else:
                require(row["released"] == raw, "changed_handoff")
            return raw

        try:
            return self.db.write(handoff)
        except DispatchError as error:
            if str(error) in ("missing_approval", "history_changed", "permission_changed"):
                return None
            raise
