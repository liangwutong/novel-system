"""E12/E14/N12. Pause the real next task, without closing the book or changing its brief."""

import json
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from statistics import median_low

from novel.book.intake import documents
from novel.core.length import count
from novel.core.material import RecordRef, Request, Versions
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.memory import replay
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.continue_book import advance

from .export import bundle


def _open_action(tail):
    # The last citation of each V01 record points at its result. A definite
    # speech/knowledge/commitment beat can leave an open question of its own.
    # It cannot clear a separate action even in the same paragraph.
    changes = [event for _, kind, event in tail.rows if kind == "change"]
    for _, kind, event in tail.rows:
        if kind != "pending":
            continue
        anchor = event.citations[-1].spans
        linked = [row.item for row in changes if row.citations[-1].spans == anchor]
        if not linked or not all(
            item.种类 in ("言语", "知情", "约定", "称谓")
            or item.种类 == "行动"
            and item.附项.动作 in ("形成意图", "调整意图", "放弃意图")
            for item in linked
        ):
            return True
    return False


def stop_status(words, target, tail):
    """Only control dispatch. A review is neither an export nor a completion."""
    recent = median_low(words[-3:])
    total = sum(words)
    if total + recent < target:
        return "continue"
    if not _open_action(tail):
        return "pause"
    # Recompute from the lock chain, never from the number of run() invocations.
    # One further lock is automatic. A very long chapter can itself warrant review.
    previous_near = len(words) > 1 and total - words[-1] + median_low(words[-4:-1]) >= target
    if previous_near or total >= target + recent:
        return "recheck"
    return "continue"


def ready_to_stop(words, target, tail):
    return stop_status(words, target, tail) == "pause"


@dataclass(frozen=True, repr=False)
class PrefixReview:
    """Read the locked chapter and pending events locally before choosing the next step."""

    chapter: int
    words: int
    target: int
    version: str


@dataclass(frozen=True, repr=False)
class Prefix:
    chapter: int
    words: int
    directory: Path
    version: str
    receipt: str
    files: tuple


@dataclass(frozen=True, repr=False)
class _Edition:
    snapshot: Versions
    task: int
    frames: tuple
    words: int
    presentation: dict
    digest: str
    directory: Path

    def request(self, **payload):
        return Request(
            self.snapshot.book_id,
            "planning",
            self.task,
            f"前缀{self.snapshot.last_chapter}",
            self.snapshot,
            dict(version=self.digest, **payload),
        )


def _edition(c, store, s, task):
    pages = replay.frames(c, store, s)
    check(pages and not pages[-1].terminal, "ordinary_lock_required")
    row = c.execute(
        "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (s.book_id,)
    ).fetchone()
    check(row and sha256(row[0]).hexdigest() == row[1], "changed_submission")
    origin = json.loads(row[0])
    size = []
    for f in pages:
        size.append(count(store.read(f.version.text).decode()))
        proof = f.request.payload["proof"]
        check(
            proof["counter"] == "正文1" and tuple(size) == proof["words"][: f.chapter],
            "wrong_chapter_count",
        )
    digest = fingerprint(
        [s.book_id, s.snapshot_id, row[1], task, [p.request.fingerprint for p in pages]]
    )
    root = bundle.destination(origin["output"], s.book_id)
    return _Edition(
        s,
        task,
        pages,
        sum(size),
        documents.presentation(origin),
        digest,
        root.with_name(f"{s.book_id}-阶段稿") / digest,
    )


def latest_prefix(db, book):
    """One persistent dispatch owner per book, including in the lock-to-pause gap."""
    return db.read(
        lambda c: c.execute(
            """SELECT operation, receipt_id, expected, task_id, request_id, outputs
            FROM receipts WHERE book_id=? AND operation IN ('prefix_goal','prefix_pause','prefix_resume')
            ORDER BY receipt_id DESC LIMIT 1""",
            (book,),
        ).fetchone()
    )


class PrefixDelivery:
    """The existing snapshot, next task and U05 receipts are the only persistent state."""

    def __init__(self, service, store):
        self.service, self.store = service, store
        self.commit = Committer(service.db, service.runtime)
        self.db, self.book = service.db, service.book

    def _guard(self, task):
        return lambda c: graph.valid(c, graph.current(c, self.book, task))

    def _goal(self, state, row, target):
        if row and row["operation"] == "prefix_goal":
            wanted = json.loads(row["outputs"])[0][2]
            req = Request(
                self.book,
                "planning",
                row["task_id"],
                row["request_id"],
                self.commit.snapshot(row["expected"]),
                dict(target=wanted),
            )
            check(self.commit.lookup("prefix_goal", req), "missing_target")
            check(target is None or target == wanted, "changed_target")
            return wanted
        number(target, 1)
        if row:
            check(target > sum(_words(state)), "target_already_passed")
        req = Request(
            self.book,
            "planning",
            state.task,
            f"目标{row['receipt_id'] if row else 0}",
            state.snapshot,
            dict(target=target),
        )
        stop_now = stop_status(
            _words(state), target, state.frames[-1]
        ) != "continue" and not self._pause_row(state.snapshot.last_chapter)

        def register(c, s):
            if stop_now:
                # Only an untouched lock boundary can be paused. Do not take
                # ownership from an adopted plan, even when its head is unchanged.
                task = graph.current(c, self.book, state.task)
                check(
                    task["state"] == "ready"
                    and (
                        task["acceptance"] == "impact"
                        or c.execute(
                            """SELECT 1 FROM successors z JOIN receipts r USING(book_id,receipt_id)
                           WHERE z.book_id=? AND z.task_id=? AND r.operation='impact' AND r.actual=?""",
                            (self.book, state.task, s.snapshot_id),
                        ).fetchone()
                    ),
                    "chapter_in_progress",
                )
            return Change(s, (RecordRef(self.book, "阶段参考", target, s.last_chapter),))

        self.commit.apply("prefix_goal", req, guard=self._guard(state.task), write=register)
        return target

    def run(self, continuation, *, target=None):
        """Return a Prefix, a pending PrefixReview, or a normal unresolved checkpoint."""
        check(
            continuation.service is self.service and continuation.store is self.store, "wrong_book"
        )
        return self.run_scoped(lambda _: nullcontext(continuation), target=target)

    def run_scoped(self, bind, *, target=None, rollover=None):
        """Bind each writing session to the latest durable chapter only after checking the stop."""
        if target is not None:
            number(target, 1)
        history = replay.Replay(self.service, self.store)
        state = history.resume()
        check(state.receipt and not state.frames[-1].terminal, "ordinary_lock_required")
        row = latest_prefix(self.db, self.book)
        if row and row["operation"] == "prefix_pause":
            return self.collect(self.commit.snapshot(row["expected"]).last_chapter)
        target = self._goal(state, row, target)
        while True:
            n = state.snapshot.last_chapter
            decision = stop_status(_words(state), target, state.frames[-1])
            published = self._pause_row(n)
            if not published and self._pause_row(n, "prefix_check"):
                doc = self._restore(n, "prefix_check")
                if not self.commit.lookup("prefix_extra", doc.request()):
                    self.db.read(lambda c, doc=doc: self._waiting(c, doc, "prefix_recheck"))
                    return PrefixReview(n, doc.words, target, doc.digest)
                # This approval applies only to the chapter after this exact lock.
                decision = "continue"
            if decision != "continue" and not published:
                # Impact reads only the lock service and committer. A restart at
                # the stopping chapter must not open or probe a model session.
                impact = advance(history, self.store, state.receipt.receipt_id, boundary=True)
                state = history.resume()
                check(state.snapshot.last_chapter == n, "advanced_during_review")
                if not impact.successors:
                    return state
                if impact.successors == (state.task,) and self.db.read(
                    lambda c, task=state.task: graph.current(c, self.book, task)["state"] == "ready"
                ):
                    doc = self._pause(state, recheck=decision == "recheck")
                    if decision == "recheck":
                        return PrefixReview(n, doc.words, target, doc.digest)
                    return self.collect(n)
                return state
            # Only this loop may dispatch while its goal is active. Always reassess
            # the next durable lock, including after a single approved extension.
            if self.db.read(
                lambda c, task=state.task: graph.current(c, self.book, task)["state"] == "blocked"
            ):
                return state
            if state.stage in ("F02", "P03", "F03"):
                if rollover is None:
                    return state
                # Handoff, volume adoption and closing review have separate recovery points.
                # Reopen and reconsider the stop before any further dispatch.
                rollover(state)
                after = history.resume()
                check(
                    after.snapshot.last_chapter == n and after.receipt == state.receipt,
                    "changed_volume_boundary",
                )
                if (after.task, after.stage) == (state.task, state.stage):
                    return after
                state = after
                continue
            with bind(state) as continuation:
                check(
                    continuation.service is self.service and continuation.store is self.store,
                    "wrong_book",
                )
                lock = continuation._next_lock(state.receipt, boundary=True)
                if lock:
                    continuation._finish_boundary(lock)
            state = history.resume()
            if state.snapshot.last_chapter == n and not (
                rollover and state.stage in ("F02", "F03")
            ):
                return state

    def _pause(self, state, *, recheck):
        task, b = state.task, self.book
        doc = self.db.read(lambda c: _edition(c, self.store, state.snapshot, task))

        def stop(c, s):
            row = graph.current(c, b, task)
            check(
                row["state"] == "ready"
                and row["snapshot_id"] == s.snapshot_id
                and row["acceptance"] in ("P07", "P03.rolling", "F02", "F03"),
                "prefix_not_ready",
            )
            graph.block(c, b, task, "prefix_recheck" if recheck else "prefix_review", doc.digest)
            label = "停点复核" if recheck else "阶段停派"
            return Change(s, (RecordRef(b, label, s.last_chapter, task),))

        self.commit.apply(
            "prefix_check" if recheck else "prefix_pause",
            doc.request(),
            guard=self._guard(task),
            write=stop,
        )
        return doc

    def resolve(self, chapter, version, *, decision):
        """Operator review of a specific stop candidate. No post-delivery approval here."""
        check(decision in ("deliver", "extend_one"), "review_decision")
        doc = self._restore(chapter, "prefix_check")
        check(doc.digest == version, "wrong_review")
        extend = decision == "extend_one"

        def decide(c, s):
            self._waiting(c, doc, "prefix_recheck")
            graph.resume(c, self.book, doc.task, version)
            if not extend:
                graph.block(c, self.book, doc.task, "prefix_review", version)
            label = "接写一章" if extend else "阶段停派"
            return Change(s, (RecordRef(self.book, label, chapter, doc.task),))

        result = self.commit.apply(
            "prefix_extra" if extend else "prefix_pause",
            doc.request(),
            guard=self._guard(doc.task),
            write=decide,
        )
        return result if extend else self.collect(chapter)

    def _pause_row(self, chapter, operation="prefix_pause"):
        return self.db.read(
            lambda c: c.execute(
                """SELECT expected,task_id FROM receipts WHERE book_id=? AND operation=?
               AND request_id=?""",
                (self.book, operation, f"前缀{chapter}"),
            ).fetchone()
        )

    def _restore(self, chapter, operation="prefix_pause"):
        number(chapter, 1)
        row = self._pause_row(chapter, operation)
        check(row, "missing_prefix")
        s = self.commit.snapshot(row["expected"])
        check(s.last_chapter == chapter, "wrong_prefix")
        doc = self.db.read(lambda c: _edition(c, self.store, s, row["task_id"]))
        check(self.commit.lookup(operation, doc.request()), "missing_prefix")
        return doc

    def _waiting(self, c, doc, reason="prefix_review"):
        t = graph.current(c, self.book, doc.task)
        check(
            t["state"] == "blocked" and t["reason"] == reason and t["resume_when"] == doc.digest,
            "prefix_not_paused",
        )

    def collect(self, chapter):
        """Rebuild only this signed prefix, including after the next chapters are locked."""
        return self._publish(self._restore(chapter))

    def _publish(self, doc, *, existing=False):
        chapter = doc.snapshot.last_chapter
        *parts, (name, raw) = bundle.render(doc, self.store)
        public = dict(json.loads(raw), status="未完", words=doc.words)
        parts.append((name, (canonical(public) + "\n").encode()))
        files = bundle.entries(parts)
        request = doc.request(files=files)
        prior = self.commit.lookup("prefix_export", request)
        check(prior or not existing, "prefix_not_exported")
        bundle.publish(doc.directory, parts)

        def register(c, s):
            self._waiting(c, doc)
            check(bundle.same(doc.directory, parts), "changed_prefix")
            return Change(s, (RecordRef(self.book, "阶段稿", chapter, doc.task),))

        result = prior or self.commit.apply(
            "prefix_export", request, guard=self._guard(doc.task), write=register
        )
        return Prefix(chapter, doc.words, doc.directory, doc.digest, result.receipt_id, files)

    def resume(self, chapter, version, *, accepted, proceed):
        """Only the operator with both explicit user decisions can resume this edition."""
        check(accepted is True and proceed is True, "confirmation_required")
        doc = self._restore(chapter)
        check(version == doc.digest, "wrong_confirmation")
        published = self._publish(doc, existing=True)
        req = doc.request(export=published.receipt, accepted=True, proceed=True)

        def release(c, s):
            self._waiting(c, doc)
            graph.resume(c, self.book, doc.task, version)
            return Change(s, (RecordRef(self.book, "确认续写", chapter, doc.task),))

        return self.commit.apply("prefix_resume", req, guard=self._guard(doc.task), write=release)


def _words(state):
    proof = state.frames[-1].request.payload["proof"]
    check(proof["counter"] == "正文1", "wrong_chapter_count")
    return proof["words"][: state.snapshot.last_chapter]
