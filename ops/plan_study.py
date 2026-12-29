"""H06. Use only delivered learning windows in an independent opening proposal."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from novel.bootstrap.flash import require
from novel.core.rights import Reader
from novel.learning.compose import Offer, receipts
from novel.learning.question import Desk, Permit, Topic
from novel.learning.receipts import Provenance
from novel.library.read import Ref
from novel.library.reading import Outcome, Reading
from novel.library.selection import Selector
from novel.library.selection.delivery import events
from novel.planning.alternatives import Alternatives, Examples
from novel.planning.comparison import Comparison
from novel.writing.examples import Access


@dataclass(frozen=True, slots=True)
class PlanStudy:
    """A separate anonymous selection session for each approved question."""

    reader: Reader
    comparison: Comparison
    access: Callable[[Topic], Permit | None]
    selector: Callable[[bytes], Selector | Reading]
    rights: Callable[[Ref], Access | None]
    focus: str | None = None

    def adoption(self, story):
        desk = Desk(
            story.gateway,
            story.gateway,
            self.access,
            story.receivers["L04"],
            story.receivers["W01"],
            plan_profile=story.profiles["L04"],
            review_profile=story.profiles["W01"],
        )

        def adopt(plan):
            return Alternatives(plan, desk).adopt(lambda raw: self._examples(plan, raw))

        return adopt

    def _examples(self, plan, raw):
        identity = sha256(raw).hexdigest()
        run = self.selector(raw)
        continuous = isinstance(run, Reading)
        picker = run.selector if continuous else run
        require(
            isinstance(picker, Selector)
            and picker.db is not plan.db
            and picker.reads.identity == identity,
            "wrong_selection",
        )
        # Once the proposal packet is frozen, an empty learning workspace
        # cannot stand in for the original selection. Check before dispatch.
        reserved = plan.db.read(
            lambda c: c.execute(
                """SELECT 1 FROM alternative_rounds a JOIN learning_questions q USING(book_id,scope)
              WHERE a.book_id=? AND q.released=?""",
                (plan.book, raw),
            ).fetchone()
        )
        if reserved:
            require(
                any(e.mode == "select" and e.status == "accepted" for e in events(picker.db)),
                "missing_selection",
            )
        if continuous:
            outcomes = run.run(focus=self.focus)
        else:
            parts = picker.run().parts
            require(not any(p.long for p in parts), "continuous_reading_required")
            outcomes = tuple(Outcome(p, "可用", p.windows, p.reading) for p in parts)
        offers, origins, accepted, compact, excluded = [], [], [], {}, []
        for item in outcomes:
            if item.status == "撤例":
                continue
            ref = item.part.ref
            permission = self.rights(ref)
            if not permission:
                continue
            port = run if item.part.long else picker
            display = port.display(identity, ref)
            require(item.reading and item.reading.selections[0].grant == display, "changed_display")
            if not continuous:
                picker.reader.recheck(item.reading, item.reading.fingerprint, picker.use)
            page = next((p for p in picker.reads.current().pages if p.ref == ref), None)
            require(page, "changed_selection")
            search = page.reading.selections[0].grant.fingerprint
            edition = picker.reads.resolve(identity, ref.version, search)
            grant = permission.comparison
            require(
                any(
                    s.ref.version == ref.version
                    and s.ref.stamp == grant.fingerprint
                    and s.selection.grant == grant
                    and all(s.selection.bounds.covers(x.bounds) for x in item.reading.selections)
                    for s in self.comparison.sources
                ),
                "missing_comparison_source",
            )
            stop = item.comparison
            prefix = (stop.prefix, stop.visible_digest) if stop else None
            origins.append(Provenance(ref, page.group, edition.batch, search, grant, prefix))
            offers.append(Offer(ref, permission.example))
            accepted.append(item)
            excluded.extend(permission.prohibited)
            if permission.compact:
                compact[ref] = permission.compact
        return Examples(
            receipts(tuple(accepted), compact=compact),
            tuple(offers),
            tuple(origins),
            tuple(excluded),
        )
