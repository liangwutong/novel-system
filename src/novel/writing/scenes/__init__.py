"""H16. Continue an approved chapter in order, keeping provisional evidence branch-local."""

from novel.core.length import count
from novel.core.material import Domain, Kind, RecordRef, Request, Source
from novel.core.material.model import check, number
from novel.planning import bounds, chapter
from novel.prompts import RoundKey
from novel.storage.commit import Change
from novel.storage.sqlite import sources
from novel.verify import extract
from novel.workflow import graph
from novel.writing.draft import DraftRun, handoff
from novel.writing.release import Release

from . import ledger
from .model import Segment


def ranges(plan, moments, contexts, capacity):
    """Adjacent stretches may share one writer packet only with equal reading rights."""
    scenes = plan.proposal.场次与候选材料编号
    n = len(scenes)
    check(len(moments) == n and capacity > 0, "scene_limits")
    groups = []
    previous = None
    for i, (s, moment) in enumerate(zip(scenes, moments, strict=True), 1):
        number(moment)
        # An action local to the next beat is not another prior-text permission.
        keys = frozenset(x for x in s.候选材料号 if x in plan.records)
        rights = (s.视角, moment, keys, contexts.get(i, {}))
        if (
            groups
            and not s.time_cut
            and not s.新消息
            and not scenes[i - 2].新消息
            and rights == previous
            and i - groups[-1][0] < capacity
        ):
            groups[-1] = (groups[-1][0], i)
        else:
            groups.append((i, i))
        previous = rights
    return groups


def expected_size(plan):
    # Estimated size only affects batching under the model's actual output ceiling.
    return bounds.lengths(plan.position.volume.book.layout).witness[plan.chapter - 1]


def authorize_writer(release):
    """Use the same H15 and approval transitions for either scene path.

    A mandatory lookup, replan or unexplained revocation stops before the writer.
    """
    while (state := release.status()) != "W04":
        if state == "read":
            release.reread()
        elif state == "withdraw" and release.examples:
            release.examples.withdraw(release)
        elif state == "refresh":
            release.refresh()
        else:
            check(state in ("P08", "W01", "learning", "L05"), f"release_{state}")
            release.execute()


class Scenes:
    def __init__(
        self,
        gateway,
        store,
        receivers,
        snapshot,
        *,
        profiles=None,
        moments=None,
        capacity=None,
        examples=None,
        history=(),
        contexts=None,
        seam_authority=None,
    ):
        self.gateway, self.store, self.receivers, self.snapshot = (
            gateway,
            store,
            receivers,
            snapshot,
        )
        self.db = gateway.service.db
        self.b = gateway.service.book
        self.profiles = profiles or {}
        self.examples = examples
        self.history = history
        self.contexts = contexts or {}
        self.plan = self.db.read(lambda c: chapter.results(c, snapshot))
        p = self.plan
        check(not p.pending and self.b == snapshot.book_id, "unresolved_assignment")
        n = len(p.proposal.场次与候选材料编号)
        self.moments = tuple(moments) if moments is not None else (0,) * n
        self.target = expected_size(p)
        writer = gateway.writer_gateway or gateway
        key = RoundKey("W04")
        route = writer.route_for(key, self.profiles.get(key))
        # Conservative planning estimate for Chinese text. The gateway checks the real packet.
        expected = max(self.target, 1)
        per_call = max(1, route.max_output * n // (2 * expected))
        if capacity is not None:
            number(capacity, 1)
            per_call = min(per_call, capacity)
        self.groups = ranges(p, self.moments, self.contexts, per_call)
        if p.trial_end:
            # J07 budgeted one unit up to the common stop and one per remaining scene.
            check(
                p.trial_end < n
                and (1, p.trial_end) == ranges(p, self.moments, self.contexts, p.trial_end)[0],
                "wrong_trial_range",
            )
            self.groups = [(1, p.trial_end), *((i, i) for i in range(p.trial_end + 1, n + 1))]
        self.root = p.task
        self.release_root = Release(
            gateway,
            store,
            receivers,
            snapshot,
            profiles=self.profiles,
            history=self.history,
            seam_authority=seam_authority,
            contexts=self.contexts,
        )

    def _scan(self, c):
        check(graph.head(c, self.b) == self.snapshot, "stale_head")
        rows = ledger.units(c, self.b, self.root)
        check(len(rows) <= len(self.groups), "scene_order")
        parts = []
        for row, group in zip(rows, self.groups, strict=False):
            unit = ledger.segment(row, parts)
            self._check(unit, group)
            if (
                not row["writer"]
                or graph.current(c, self.b, row["extract_task"])["state"] != "done"
            ):
                check(len(rows) == len(parts) + 1, "incomplete_prefix")
                return parts, unit
            part = extract.scene_result(c, self.store, self.snapshot, unit.parent)
            check(
                part.candidate.manifest["plan"] == self.plan.receipt
                and part.candidate.branch == self.plan.branch,
                "changed_plan",
            )
            parts.append(part)
        return parts, None

    def _key(self, first, last, epoch, prior, lo, hi):
        return ledger.signature(
            self.plan,
            first,
            last,
            epoch,
            prior,
            self.moments[first - 1],
            (lo, hi),
            self.contexts.get(first, {}),
        )

    def _check(self, u, group):
        check(
            u.root == self.root
            and (u.first, u.last) == group
            and self._key(*group, u.epoch, u.prior, u.minimum, u.maximum) == u.chain,
            "changed_scene",
        )

    def _guard(self, request):
        return self.gateway.service.guard(self.release_root._claim(self.root), request)

    def schedule(self):
        prior, pending = self.db.read(self._scan)
        if pending or len(prior) == len(self.groups):
            return pending
        first, last = self.groups[len(prior)]
        # The persisted pair is a planning hint and part of the segment signature.
        # A longer prior scene does not consume the next scene's development space.
        minimum = maximum = max(1, self.target * (last - first + 1) // len(self.moments))
        parent, epoch = self.db.read(
            lambda c: c.execute(
                """SELECT
            (SELECT max(task_id)+1 FROM tasks WHERE book_id=?1),
            1+coalesce(max(epoch),0) FROM scene_units WHERE book_id=?1 AND root=?2 AND first_scene=?3""",
                (self.b, self.root, first),
            ).fetchone()
        )
        chain = self._key(first, last, epoch, prior, minimum, maximum)
        unit = Segment(self.root, parent, first, last, epoch, chain, minimum, maximum, tuple(prior))
        req = Request(
            self.b,
            "planning",
            self.root,
            f"场派{self.root}_{first}_{epoch}",
            self.snapshot,
            dict(parent=parent, chain=chain),
            branch=self.plan.branch,
        )

        def register(c, now):
            live, waiting = self._scan(c)
            check(not waiting and live == prior, "changed_predecessor")
            graph.add(
                c,
                self.b,
                "planning",
                (
                    graph.Task(
                        parent,
                        "prepare",
                        now.snapshot_id,
                        "分场公开",
                        "P08",
                        chapter=self.plan.chapter,
                        parent=self.root,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO scene_units VALUES(?,?,?,?,?,?,?,?,?,1,NULL,NULL,NULL)",
                (self.b, self.root, parent, first, last, epoch, chain, minimum, maximum),
            )
            return Change(now, (RecordRef(self.b, "分场", parent, epoch),), successors=(parent,))

        self.gateway.committer.apply("scene_schedule", req, guard=self._guard(req), write=register)
        return unit

    def _active(self, unit):
        _, pending = self.db.read(self._scan)
        check(pending and unit == pending, "stale_scene")
        return pending

    def release(self, unit):
        u = self._active(unit)
        return Release(
            self.gateway,
            self.store,
            self.receivers,
            self.snapshot,
            scene=u.first,
            moment=self.moments[u.first - 1],
            profiles=self.profiles,
            segment=u,
            history=(*self.history, *self.db.read(lambda c: ledger.history(c, self.snapshot, u))),
            examples=self.examples(u) if self.examples else None,
            seam_authority=self.release_root.seam_authority if u.first == 1 else None,
            **self.contexts.get(u.first, {}),
        )

    def extract(self, unit):
        u = self._active(unit)
        return extract.Extraction(
            self.gateway,
            self.store,
            self.receivers["V01"],
            self.snapshot,
            u.parent,
            profile=self.profiles.get("V01"),
            segment=u,
        )

    def reopen(self, first):
        """Replace an accepted scene before assembly. Keep the old drafts and send history."""

        def retire(c):
            parts, pending = self._scan(c)
            root = graph.current(c, self.b, self.root)
            check(
                root["state"] == "ready"
                and first > self.plan.trial_end
                and not pending
                and any(x.candidate.manifest["scene"] == first for x in parts),
                "scene_not_replaceable",
            )
            c.execute(
                "UPDATE scene_units SET active=0 WHERE book_id=? AND root=? AND first_scene>=? AND active",
                (self.b, self.root, first),
            )

        self.db.write(retire)

    def assemble(self):
        from .assemble import rebase, text_of

        parts, pending = self.db.read(self._scan)
        check(not pending and len(parts) == len(self.groups), "incomplete_chapter")
        last = parts[-1].candidate
        text = text_of(parts)
        size = count(text)
        check(size > 0 and size == sum(p.candidate.chars for p in parts), "invalid_chapter_length")
        revision = last.revision + 1
        m = dict(
            last.manifest,
            segments=[p.digest for p in parts],
            scene=1,
            calls=[call for p in parts for call in p.candidate.manifest["calls"]],
            writer_revision=last.revision,
            revision=revision,
            chars=size,
            text_sha256=handoff._hash(text),
        )
        req = handoff._request(self.snapshot, self.root, m)
        if not self.gateway.committer.lookup("candidate_handoff", req):
            src = Source(Domain.CANDIDATE, self.b, last.writer, revision, last.branch)
            data = text.encode()
            raw = self.store.put(src, Kind.ORIGINAL, data)
            reading = self.store.put(src, Kind.TEXT, data)

            def register(c, now):
                self.release_root._permit(c, self.plan)
                check(self._scan(c) == (parts, None), "changed_predecessor")
                change = handoff.register(
                    c, self.store, now, self.root, req, m, raw, reading, plan=self.plan
                )
                version = sources.load(c, self.store, src, branch=last.branch)
                combined = handoff.Candidate(
                    self.root,
                    last.writer,
                    last.chapter,
                    last.branch,
                    revision,
                    size,
                    version,
                    text,
                    *change.successors,
                    m,
                )
                rebase(tuple(parts), combined)
                return change

            self.gateway.committer.apply(
                "candidate_handoff", req, guard=self._guard(req), write=register
            )
        candidate = self.db.read(lambda c: handoff.load(c, self.store, self.snapshot, self.root))
        check(candidate.manifest == m and candidate.text == text, "changed_assembly")
        return rebase(tuple(parts), candidate)

    def run(self):
        """On restart reload the preceding extracts, dispatch only the missing work."""
        while unit := self.schedule():
            written = self.db.read(
                lambda c: c.execute(
                    "SELECT writer FROM scene_units WHERE book_id=? AND parent=?",
                    (self.b, unit.parent),
                ).fetchone()[0]
            )
            if not written:
                release = self.release(unit)
                authorize_writer(release)
                draft = DraftRun(release)
                while True:
                    check(
                        draft.status() not in ("paused", "reconcile", "ready"),
                        "scene_draft_blocked",
                    )
                    if isinstance(draft.execute(), handoff.Candidate):
                        break
            reader = self.extract(unit)
            while pending := reader.schedule():
                reader.execute(pending[0])
        return self.assemble()
