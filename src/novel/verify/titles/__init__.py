"""E06. One service step per actual dispatch, resumable from the book's local receipts."""

import re
from dataclasses import asdict, dataclass
from unicodedata import normalize

from novel.core.material import RecordRef, Request
from novel.core.material.model import check, digest, number
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.approval.document import Verdicts, verified_texts
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import volume
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.materials import visible
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger
from .ledger import Approved, confirm, directory, ordinal, publish

__all__ = ["Approved", "Policy", "Titles", "confirm", "directory", "publish"]


@dataclass(frozen=True)
class Policy:
    mode: str
    request: Block
    basis: Block
    images: tuple[Block, ...] = ()
    given: str = ""
    banned: tuple[str, ...] = ()
    cutoff: int = 0
    moment: int = 0
    minimum: int = 1
    maximum: int = 20
    unique: bool = True
    fallback: bool = False
    rounds: int = 2
    history: tuple[Block, ...] = ()

    def __post_init__(self):
        check(
            self.mode in ("拟题", "指定", "序号") and bool(self.given) == (self.mode == "指定"),
            "title_mode",
        )
        check(
            self.request.slot == "委托"
            and self.request.scope == "visible"
            and self.basis.slot == "私有依据"
            and self.basis.scope == "private",
            "title_inputs",
        )
        check(all(b.slot == "称谓与意象" for b in self.images), "title_inputs")
        number(self.rounds, 1)
        number(self.minimum, 1)
        number(self.maximum, self.minimum)
        number(self.cutoff)
        number(self.moment)

    def valid(self, title, entries):
        def key(s):
            return normalize("NFKC", s).casefold().replace(" ", "")

        return (
            bool(title)
            and title == title.strip()
            and title.isprintable()
            and not re.match(
                r"^(?:[#\x60{\[]|第[〇零一二三四五六七八九十百千0-9]+[卷章]|(?:卷名|章名|题名|标题)\s*[：:])",
                title,
            )
            and not any(key(term) in key(title) for term in self.banned)
            and (not self.unique or all(key(title) != key(old.title) for old in entries))
        )


@dataclass(frozen=True, repr=False)
class Referral:
    scope: str
    kind: str
    number: int
    given: str
    request: Block
    basis: Block
    banned: tuple[str, ...]
    directory: tuple[Approved, ...]
    decision: str | None


class Titles:
    def __init__(self, gateway, receivers, *, profiles=None):
        self.gateway = gateway
        self.receivers = receivers
        self.profiles = profiles or {}

    def opening(self, snapshot, policy):
        return _Session(self, snapshot, policy, None)

    def opening_history(self, snapshot, v, policy) -> tuple:
        """Recompile the opening's V05 disclosures after chapter adoption, without dispatch."""
        check(
            snapshot.last_chapter + 1 == v.book.proposal.分卷草案[v.index - 1].首章, "not_opening"
        )

        def published(c):
            entries = directory(c, self.gateway.service.book)
            heading = next((a for a in entries if a.kind == "volume" and a.number == v.index), None)
            check(ledger.published_volume(c, snapshot, heading, v), "wrong_volume_title")
            scope = c.execute(
                "SELECT scope FROM title_approvals WHERE book_id=? AND digest=?",
                (heading.book_id, heading.digest),
            ).fetchone()[0]
            return heading, entries[: heading.version - 1], scope

        heading, old, scope = self.gateway.service.db.read(published)
        prior = self.gateway.committer.snapshot(heading.snapshot_id)
        session = _Session(self, prior, policy, None, opened=(heading.number, old, v.receipt))
        check(session.scope == scope, "stale_title_history")
        return session.sent()

    def before_lock(self, snapshot, candidate, policy):
        digest(candidate)
        return _Session(self, snapshot, policy, candidate)


class _Session:
    def __init__(self, api, snapshot, policy, candidate, *, opened=None):
        self.gateway = api.gateway
        self.service = self.gateway.service
        self.book, self.db = self.service.book, self.service.db
        self.writing = self.gateway.writer_gateway or self.gateway
        self.receivers, self.profiles = api.receivers, api.profiles
        self.snap, self.rule, self.candidate = snapshot, policy, candidate
        self.kind = "chapter" if candidate else "volume"
        self.chapter = snapshot.last_chapter + 1
        check(policy.cutoff <= snapshot.last_chapter, "title_cutoff")
        self.n, self.old, origin = self.db.read(self._boundary) if opened is None else opened
        self.scope = fingerprint(
            [
                asdict(snapshot),
                origin,
                self.kind,
                self.n,
                candidate,
                asdict(policy),
                ledger.prefix(self.old),
            ]
        )

    def _boundary(self, c):
        check(graph.head(c, self.book) == self.snap, "stale_title")
        v = volume.results(c, self.snap)
        entries = directory(c, self.book)
        if not self.candidate:
            check(self.chapter == v.book.proposal.分卷草案[v.index - 1].首章, "not_opening")
            approved = c.execute(
                "SELECT 1 FROM volume_adoptions WHERE book_id=? AND version=? AND snapshot_id=?",
                (self.book, v.graph.version, self.snap.snapshot_id),
            ).fetchone()
            check(approved, "not_opening")
            if entries and (entries[-1].kind, entries[-1].number) == ("volume", v.index):
                entries = entries[:-1]
            return v.index, entries, v.receipt
        check(any(x.kind == "volume" and x.number == v.index for x in entries), "unopened_volume")
        from novel.planning import chapter

        adopted = chapter.results(c, self.snap)
        check(
            adopted.position.volume.graph.version == v.graph.version
            and adopted.chapter == self.chapter,
            "stale_plan",
        )
        return self.chapter, entries, adopted.receipt

    def current(self, c):
        check(
            graph.head(c, self.book) == self.snap and directory(c, self.book) == self.old,
            "stale_directory",
        )

    def _state(self, c):
        b = self.book
        check(graph.head(c, b) == self.snap, "stale_title")
        approved = c.execute(
            "SELECT * FROM title_approvals WHERE book_id=? AND scope=?", (b, self.scope)
        ).fetchone()
        if approved:
            return "done", 0, ledger.item(approved)
        self.current(c)
        p = self.rule
        if p.mode == "序号":
            return "ordinal", 0, None
        if p.mode == "指定" and not p.valid(p.given, self.old):
            return "I03", 0, None
        for turn in range(1, p.rounds + 1):
            steps = {
                row["stage"]: row
                for row in c.execute(
                    "SELECT * FROM title_steps WHERE book_id=? AND scope=? AND turn=?",
                    (b, self.scope, turn),
                )
            }
            title = p.given
            if p.mode == "拟题":
                if "input" not in steps:
                    return "input", turn, None
                review = c.execute(
                    "SELECT decision,revoked FROM send_reviews WHERE book_id=? AND request_id=? AND target_task=?",
                    (b, self._id(steps["input"]["task_id"]), steps["writer"]["task_id"]),
                ).fetchone()
                if not review:
                    return "input", turn, None
                check(not review["revoked"], "revoked_title_input")
                if review["decision"] != "可发送":
                    return "pending", turn, steps["writer"]["task_id"]
                draft = steps["writer"]
                if not draft["decision"]:
                    return "writer", turn, None
                if draft["decision"] == "重拟":
                    continue
                title = draft["title"]
            review = steps.get("directory")
            if not review or not review["decision"]:
                return "directory", turn, title
            if review["decision"] == "需补证":
                return "pending", turn, None
            if p.mode == "指定":
                return "I03", turn, None
        return ("ordinal" if p.fallback else "pending"), p.rounds, None

    def status(self):
        stage, _, peer = self.db.read(self._state)
        if stage == "pending" and peer:
            # Also settle a refusal committed just before a process restart.
            def close(c):
                if graph.current(c, self.book, peer)["state"] == "ready":
                    graph.skip(c, self.book, peer, "empty")

            self.db.write(close)
        return stage

    def conflict(self):
        def refer(c):
            check(self._state(c)[0] == "I03", "not_title_conflict")
            prior = c.execute(
                "SELECT result_ref FROM title_steps WHERE book_id=? AND scope=? AND stage='directory'",
                (self.book, self.scope),
            ).fetchone()
            p = self.rule
            return Referral(
                self.scope,
                self.kind,
                self.n,
                p.given,
                p.request,
                p.basis,
                p.banned,
                self.old,
                prior[0] if prior else None,
            )

        return self.db.read(refer)

    def result(self):
        def complete(c):
            stage, _, value = self._state(c)
            if stage == "ordinal":
                value = ledger.save(c, self, ordinal(self.kind, self.n), "ordinal")
            check(
                value and stage in ("done", "ordinal") and confirm(c, self.snap, value),
                "title_not_approved",
            )
            return value

        return self.db.write(complete)

    def _id(self, task):
        return f"题名{task}"

    def _request(self, task, turn):
        return Request(
            self.book,
            "planning",
            task,
            self._id(task),
            self.snap,
            dict(scope=self.scope, turn=turn),
        )

    def _claim(self, task):
        return self.service.claim(
            task,
            "titles",
            LogicalKey(f"{self.book}.task", "planning", "root", "titles", self.kind, task),
        )

    def _writer(self, task, turn):
        req = self._request(task, turn)
        rule = self.rule
        key = RoundKey("V05", self.kind)
        public = visible(req, key, (rule.request, *rule.images), "writer", rule.cutoff, rule.moment)
        check(
            public and public[0] == rule.request and all(b.scope == "visible" for b in public),
            "title_visibility",
        )
        profile = self.profiles.get(key)
        schema = ReplySchema(key, route=self.writing.route_for(key, profile))
        blocks = (
            self._block(
                req,
                "题名范围",
                self._label()
                + f"，第{turn}次。只交一行净题名。{rule.minimum}至{rule.maximum}字仅供参考，以贴合作品为先，可长可短。",
                1,
            ),
            self._block(req, "可见时点", self._time(), 2),
            *public,
            self._block(req, "目录", self._catalog(), 3),
        )
        if len(public) == 1:
            blocks += (self._block(req, "称谓与意象", "不引入具体称谓和事实。", 4),)
        return Job(
            req,
            schema,
            blocks,
            self.receivers["V05"],
            "writer",
            "目录",
            rule.cutoff,
            rule.moment,
            reviewer=self.receivers["W01"],
            optional=True,
            chapter=self.chapter,
            step=turn,
            profile=profile,
        )

    def _label(self):
        return ordinal(self.kind, self.n)

    def _time(self):
        return f"目录最早可见，叙述截止{self.rule.cutoff}，故事时点{self.rule.moment}。"

    def _catalog(self):
        return (
            "\n".join(
                a.title
                if a.title == ordinal(a.kind, a.number)
                else ordinal(a.kind, a.number) + " " + a.title
                for a in self.old
            )
            or "目录为空。"
        )

    def _block(self, req, slot, text, i, scope="visible", reason=None):
        return Block(slot, text, RecordRef(self.book, "题名", req.task_id, i), scope, reason=reason)

    def sent(self):
        history = list(self.rule.history)
        rows = self.db.read(
            lambda c: list(
                c.execute(
                    """SELECT s.task_id,s.turn,t.input_sha256 FROM title_steps s JOIN task_calls t USING(book_id,task_id)
                    WHERE s.book_id=? AND scope=? AND stage='writer' AND t.state='complete' AND s.result_ref=t.result_ref ORDER BY turn""",
                    (self.book, self.scope),
                )
            )
        )
        for row in rows:
            p = self.writing.prepare(self._writer(row["task_id"], row["turn"]))
            check(p.frozen.fingerprint == row["input_sha256"], "stale_title_history")
            history.append(
                self._block(
                    self._request(row["task_id"], row["turn"]),
                    "既发材料",
                    p.compiled.system + "\n" + p.compiled.user,
                    10 + row["turn"],
                    "private",
                    p.frozen.fingerprint,
                )
            )
        return tuple(history)

    def _directory(self, req, turn, title):
        key = RoundKey("W01", "title")
        profile = self.profiles.get(key)
        schema = ReplySchema(key, Verdicts, route=self.gateway.route_for(key, profile))
        rows = (
            ("接收端", "件1　目录读者"),
            (
                "用途",
                "件1　连读既有目录与新题，核累计身份、称谓及结果泄露。新题材料别号为件1消息，旧目录为既发材料1。各材料按换行从1计段。",
            ),
            ("双时点", self._time()),
            ("完整拟发件", title),
            ("限制", self._label() + "仅核新题，不改旧目录。"),
        )
        blocks = tuple(self._block(req, k, v, i, "private") for i, (k, v) in enumerate(rows, 1))
        blocks += (self.rule.basis, self._block(req, "既发材料", self._catalog(), 6, "private"))
        return Job(
            req,
            schema,
            blocks,
            self.receivers["W01"],
            "review",
            "目录",
            self.rule.cutoff,
            self.rule.moment,
            chapter=self.chapter,
            step=turn,
            profile=profile,
        )

    def _next(self):
        def enroll(c):
            stage, turn, title = self._state(c)
            check(stage in ("input", "writer", "directory"), "no_title_call")
            task = ledger.task(c, self, turn, stage)
            peer = ledger.task(c, self, turn, "writer") if stage == "input" else None
            return stage, turn, title, task, peer

        stage, turn, title, task, peer = self.db.write(enroll)
        req = self._request(task, turn)
        if stage == "input":
            review = self.gateway.approval.prepare(
                self.gateway,
                req,
                (self._writer(peer, turn),),
                limits=self._block(
                    req, "限制", self._time() + "不得提前披露身份与结果。", 5, "private"
                ),
                basis=self.rule.basis,
                history=self.sent(),
                profile=self.profiles.get(RoundKey("W01")),
            )
            return review.job, review
        if stage == "writer":
            return self._writer(task, turn), None
        return self._directory(req, turn, title), None

    def job(self):
        return self._next()[0]

    def execute(self):
        job, review = self._next()
        task = job.request.task_id
        if review:
            delivery = review.run(self.gateway, self._claim)
            self.status()
            return delivery

        writer = job.schema.key.card == "V05"
        gateway = self.writing if writer else self.gateway
        packet = gateway.prepare(job)

        def valid(answer):
            if writer:
                return True  # Format rejection is a business outcome, never a text repair.
            texts = {b.slot: b.text for b in job.blocks}
            texts["件1消息"] = texts["完整拟发件"]
            texts["既发材料1"] = texts["既发材料"]
            return verified_texts(answer, texts, [("件1消息",)], [{"完整拟发件"}])

        def save(c, current, accepted, ref):
            self.current(c)
            if writer:
                title = accepted.value
                decision = "合格" if self.rule.valid(title, self.old) else "重拟"
            else:
                stage, _, title = self._state(c)
                check(stage == "directory" and title == job.blocks[3].text, "changed_title")
                decision = accepted.value.条目[0].决定
            c.execute(
                "UPDATE title_steps SET decision=?,title=?,result_ref=? WHERE book_id=? AND task_id=?",
                (decision, title if decision != "重拟" else None, ref, self.book, task),
            )
            if decision == "可发送":
                ledger.save(c, self, title, ref)
            return Change(current, (RecordRef(self.book, "题名" + decision, task, 1),))

        if writer:
            lease = self._claim(task)
            with self.service.heartbeat(lease):
                return gateway.dispatch(
                    job, lease, expected=packet.frozen.fingerprint, check=valid, write=save
                )
        return submit(
            gateway, job, self._claim, expected=packet.frozen.fingerprint, check=valid, write=save
        )
