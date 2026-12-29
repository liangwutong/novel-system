"""Apply the sealed book's heading rules on the actual planning and writing gateways."""

import json
from dataclasses import replace
from hashlib import sha256

from novel.book.intake.documents import title_rules
from novel.core.material import RecordRef
from novel.core.material.model import MaterialError, check
from novel.gateway.dispatch.authority import Authority
from novel.planning import volume
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.verify import titles
from novel.verify.revise import writer
from novel.workflow.continue_book.run import DraftContext

from . import story_baseline as road
from .story_intake import ordinal


def read(service):
    row = service.db.read(
        lambda c: c.execute(
            "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (service.book,)
        ).fetchone()
    )
    check(row and sha256(row[0]).hexdigest() == row[1], "changed_commission")
    return title_rules(json.loads(row[0]))


def opening_due(c, snapshot):
    """A rolling refill can also adopt a volume plan, without starting a volume."""
    if not c.execute(
        "SELECT 1 FROM volume_adoptions WHERE book_id=? AND snapshot_id=?",
        (snapshot.book_id, snapshot.snapshot_id),
    ).fetchone():
        return False
    v = volume.results(c, snapshot)
    return snapshot.last_chapter + 1 == v.book.proposal.分卷草案[v.index - 1].首章 and not any(
        a.kind == "volume" and a.number == v.index for a in titles.directory(c, snapshot.book_id)
    )


def policy(book, rules, kind, number):
    if not rules:
        return ordinal(book)
    spec = rules.get(kind, {})
    given = spec.get("given", {}).get(str(number), "")
    mode = "指定" if given else spec.get("mode", "序号")
    ref = RecordRef(book, "目录规则", 1 if kind == "volume" else 2, number)
    private = spec.get("basis", "目录在正文之前可见，不得泄露身份、转折或结局。")
    banned = tuple(spec.get("banned", ()))
    if banned:
        private += "\n目录禁用片段：" + "、".join(banned)
    return titles.Policy(
        mode,
        Block("委托", spec.get("request", "只用开篇即可公开的意象拟一个题名。"), ref),
        Block("私有依据", private, ref, scope="private"),
        images=tuple(Block("称谓与意象", image, ref) for image in spec.get("images", ())),
        given=given,
        banned=banned,
        fallback=spec.get("fallback", False),
    )


def authority(base, original, rules):
    """Title review shares actual writer disclosures. Only the directory view reaches V05."""
    _, pin, head = original

    def lookup(req, block, who, purpose):
        if req.request_id != f"题名{req.task_id}":
            return base.lookup(req, block, who, purpose)
        ref, s = block.source, req.expected
        if (
            req.run_id != "planning"
            or req.branch is not None
            or req.book_id != head.book_id
            or s.book_id != head.book_id
            or any(
                getattr(s, k) != getattr(head, k)
                for k in ("commission", "instruction", "permission", "service", "last_chapter")
            )
            or who != replace(road.RECEIVER, role=who.role)
        ):
            return None
        if purpose == "writer":
            if who.role not in ("W01", "V05") or block.scope != "visible":
                return None
        elif purpose != "review" or who.role != "W01":
            return None
        elif isinstance(ref, RoundKey):
            return pin if ref.card == "W01" and block.scope == "repair" and block.reason else None
        elif block.scope != "private":
            return None
        if not isinstance(ref, RecordRef) or ref.book_id != req.book_id:
            return None
        if ref.category == "目录规则":
            if ref.local_id not in (1, 2):
                return None
            kind = "volume" if ref.local_id == 1 else "chapter"
            expected = policy(req.book_id, rules, kind, ref.revision)
            return pin if block in (expected.request, expected.basis, *expected.images) else None
        if purpose == "review":
            if ref.category == "审件" and ref.local_id == req.task_id:
                return pin
            if (
                block.slot == "既发材料"
                and block.reason
                and ref.category
                in ("题名", "首稿实发", "场稿实发", "返修实发", "重编前实发", "执笔决策")
            ):
                return pin
        return pin if ref.category == "题名" and ref.local_id == req.task_id else None

    return Authority(lookup, base.reader)


class Hold(MaterialError):
    """A title conflict must not silently change the commission or release the prose."""

    def __init__(self, session, reason):
        super().__init__("title_" + reason)
        self.status = dict(
            stage="E06_pending",
            blocked=str(self),
            title_kind=session.kind,
            number=session.n,
            scope=session.scope,
            next_role="I03" if reason == "I03" else "W01",
            resume_when="resolve_title_conflict" if reason == "I03" else "title_evidence",
        )


class Flow:
    def __init__(self, story, rules):
        self.story = story
        self.rules = rules
        self.api = titles.Titles(story.gateway, story.receivers, profiles=story.profiles)

    def _finish(self, session):
        while (step := session.status()) not in ("done", "ordinal"):
            if step not in ("input", "writer", "directory"):
                raise Hold(session, step)
            if step == "input":
                self.story.probe("W01", send=True)
            if step in ("input", "writer"):
                self.story.probe(("V05", session.kind), send=True)
            else:
                self.story.probe(("W01", "title"), send=True)
            session.execute()
        return session.result()

    def opening(self, snapshot):
        service = self.story.gateway.service
        n = service.db.read(lambda c: volume.results(c, snapshot).index)
        return self._finish(
            self.api.opening(snapshot, policy(service.book, self.rules, "volume", n))
        )

    def drafting(self, prior):
        def load(snapshot, plan):
            ctx = prior(snapshot, plan) if prior else DraftContext()
            v = plan.position.volume
            if plan.chapter != v.book.proposal.分卷草案[v.index - 1].首章:
                return ctx
            rule = policy(snapshot.book_id, self.rules, "volume", v.index)
            if rule.mode != "拟题":
                return ctx
            history = self.api.opening_history(snapshot, v, rule)
            return replace(ctx, history=history + ctx.history)

        return load

    def chapter_rule(self, s, number):
        return policy(s.book_id, self.rules, "chapter", number)

    def chapter(self, release, candidate):
        s = release.snapshot
        rule = release.chapter_title_rule
        if rule.mode == "拟题":
            history = writer.disclosures(release, candidate)
            rule = replace(rule, history=history)
        session = self.api.before_lock(s, candidate.version.text.sha256, rule)
        return self._finish(session)
