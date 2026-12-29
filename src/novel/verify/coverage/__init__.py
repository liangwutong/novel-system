"""N01. Sign a verified whole-chapter extraction, only rereading disputed intervals."""

import json
from dataclasses import dataclass, replace

from novel.core.material import Request, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.verify.extract import Aggregate, Extraction, results, scene_result
from novel.verify.extract.evidence import unique
from novel.verify.extract.ledger import history
from novel.verify.extract.materials import inputs, remaining
from novel.workflow import graph
from novel.writing.scenes import ledger
from novel.writing.scenes.assemble import rebase
from novel.writing.scenes.model import Segment

from .ranges import connected, continues, group, next_spans, position, targets

__all__ = ["Merge", "Group", "groups"]


@dataclass(frozen=True, slots=True, repr=False)
class Group:
    unit: Segment
    part: Aggregate
    first: int
    last: int
    viewpoint: str
    moment: int
    facts: tuple


def groups(c, store, snapshot, candidate):
    """Each assignment is signed by its own P08 parent. first/last are chapter paragraphs."""
    plan = candidate.manifest
    check("segments" in plan, "not_assembled")
    repairs = [call for call in plan["calls"] if "repair_scene" in call]
    parts, data, calls = [], [], []
    first = 1
    for row in ledger.units(c, snapshot.book_id, candidate.parent):
        unit = ledger.segment(row, parts)
        part = scene_result(c, store, snapshot, unit.parent)
        doc = part.candidate
        _, who, when, facts = inputs(c, store, snapshot, doc, segment=unit)
        physical = doc.manifest["calls"]
        check(
            all((x["viewpoint"], x["moment"]) == (who, when) for x in physical)
            and doc.branch == candidate.branch
            and doc.chapter == candidate.chapter
            and doc.manifest["plan"] == plan["plan"],
            "changed_scene_scope",
        )
        last = first + len(doc.version.paragraphs) - 1
        for call in repairs:
            if call["repair_scene"] == unit.first:
                check((call["viewpoint"], call["moment"]) == (who, when), "changed_scene_scope")
                last += call["paragraph_delta"]
            if call["repair_scene"] < unit.first:
                # Prior provisional state was derived from the superseded prose.
                # Let the fresh merge carry actual changes across the boundary instead.
                facts = [(k, v) for k, v in facts if k not in ("前场实发接缝", "前场可见状态")]
        check(last >= first, "changed_scene_scope")
        data.append(Group(unit, part, first, last, who, when, tuple(facts)))
        first = last + 1
        calls.extend(physical)
        parts.append(part)
    check(
        parts
        and plan["segments"] == [x.digest for x in parts]
        and plan["calls"] == calls + repairs
        and all(x["repair_scene"] in {g.unit.first for g in data} for x in repairs)
        and bool(repairs) == ("repair" in plan)
        and first == len(candidate.version.paragraphs) + 1,
        "changed_scene_history",
    )
    return tuple(data)


class _State:
    def __init__(self, c, store, snapshot, draft, recheck):
        self.draft = draft
        self.blocks = groups(c, store, snapshot, draft)
        if "repair" in draft.manifest:
            # No quote, event, or responsibility is inherited across a splice.
            # Keep the scene batch namespace reserved, as on first assembly.
            old = Aggregate(
                draft,
                (),
                (),
                (),
                (),
                fingerprint(draft.manifest),
                sum(g.part.batches for g in self.blocks),
            )
            recheck = "all"
        else:
            old = rebase(tuple(g.part for g in self.blocks), draft)
        self.base = old
        # The last scene and this assembly share a writer. Never reuse a scene's batch number.
        self.covered, self.turns, self.pins, self.pending = history(c, draft, offset=old.batches)
        self.batch = old.batches + len(self.turns) + 1
        self.first = len(self.covered) + 1
        chosen = targets(old, self.blocks, recheck)
        if self.turns or self.pending:
            raw = c.execute(
                """SELECT manifest FROM candidate_extract_batches WHERE book_id=? AND writer=?
                AND batch=?""",
                (snapshot.book_id, draft.writer, old.batches + 1),
            ).fetchone()[0]
            frozen = tuple(json.loads(raw)["recheck"])
            check(
                chosen == frozen if recheck is not None else set(chosen) <= set(frozen),
                "changed_recheck",
            )
            chosen = frozen
        elif graph.current(c, snapshot.book_id, draft.extract_task)["state"] == "done":
            check(not chosen, "changed_recheck")
        self.chosen = chosen
        self.ranges = next_spans(draft, self.blocks, chosen, self.covered)

    def complete(self, snapshot):
        check(not self.pending and not self.ranges, "unfinished_extract")
        out = self.base
        if self.turns:
            changed = set(self.chosen)
            spans = tuple(
                sorted(
                    (*[s for s in out.coverage if s.paragraph not in changed], *self.covered),
                    key=lambda s: (s.paragraph, s.start),
                )
            )
            check(not remaining(self.draft, spans), "unfinished_extract")

            def update(field):
                keep = [r for r in getattr(out, field) if position(r)[0] not in changed]
                for i, turn in enumerate(self.turns):
                    items = getattr(turn, field)
                    if field == "unfinished" and i + 1 < len(self.turns) and self.previous(i + 1):
                        items = tuple(r for r in items if not continues(r, turn, self.turns[i + 1]))
                    keep.extend(items)
                return tuple(sorted(unique(keep), key=position))

            out = replace(
                out,
                coverage=spans,
                changes=update("changes"),
                doubts=update("doubts"),
                unfinished=update("unfinished"),
                batches=self.batch - 1,
                digest=fingerprint([out.digest, self.chosen, self.pins]),
            )
        req = Request(
            snapshot.book_id,
            "planning",
            self.draft.extract_task,
            f"合章变化{self.draft.extract_task}",
            snapshot,
            dict(digest=out.digest),
            branch=self.draft.branch,
        )
        return req, out

    def previous(self, index):
        if not index:
            return None
        turn = self.turns[index - 1]
        before = turn.coverage[-1].paragraph
        after = (self.ranges if index == len(self.turns) else self.turns[index].coverage)[
            0
        ].paragraph
        return turn if connected(self.blocks, before, after) else None


def merged(c, store, snapshot, candidate):
    return _State(c, store, snapshot, candidate, None).complete(snapshot)


class Merge(Extraction):
    mode = "merge"

    def __init__(
        self, gateway, store, receiver, snapshot, parent, *, budget=None, profile=None, recheck=None
    ):
        super().__init__(gateway, store, receiver, snapshot, parent, budget=budget, profile=profile)
        self.recheck = recheck

    def _check_history(self, c, candidate):
        return _State(c, self.store, self.snapshot, candidate, self.recheck)

    def _state(self, c):
        return self._check_history(c, self._load(c, self.snapshot))

    def _aggregate(self, c, obj):
        return self._check_history(c, obj).complete(self.snapshot)

    def _make(self, state, task, spans):
        g = group(state.blocks, state.ranges[0].paragraph)
        source = state.draft, g.viewpoint, g.moment, g.facts
        return self._job(
            source,
            state.previous(len(state.turns)),
            state.batch,
            state.first,
            spans,
            task,
            merge=g.unit,
            recheck=state.chosen,
        )

    def schedule(self):
        state = self.db.read(self._state)
        if state.pending:
            return (state.batch,)
        if not state.ranges:
            self._finish(state.draft)
            return ()
        return self._queue(
            state.draft,
            state.batch,
            state.first,
            state.pins,
            state.ranges,
            lambda task, spans: self._make(state, task, spans),
        )

    def _prepare(self, batch):
        state = self.db.read(self._state)
        row = state.pending
        check(row and row["batch"] == batch and state.ranges, "no_extract_batch")
        data = json.loads(row["manifest"])
        spans = tuple(Span(*x) for x in data["owned"])
        next_spans(state.draft, state.blocks, state.chosen, state.covered + spans)
        check(spans and spans[-1].paragraph <= state.ranges[-1].paragraph, "wrong_recheck_range")
        job, manifest = self._make(state, row["task_id"], spans)
        check(manifest == data, "changed_input")
        return job, row, state.draft, spans

    def result(self):
        self._finish(self.db.read(lambda c: self._load(c, self.snapshot)))
        return self.db.read(lambda c: results(c, self.store, self.snapshot, self.parent))
