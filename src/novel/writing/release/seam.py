"""Keep the agreed Z1 result separate from the visible, verbatim narrative seam."""

from dataclasses import replace

from novel.core.material.model import check
from novel.memory.continuity import _inside
from novel.memory.search import View


def excerpt(chain, cue, snapshot, parent, moment, scope=None):
    """The optional H01 view requests the whole authorized tail, never a guessed fragment."""
    pin = cue.pin
    frame = chain.last
    frame.version.verify(pin)
    anchor = pin.spans[0].paragraph
    day = frame.day_at(anchor)
    check(not moment or not day or day <= moment, "future_seam")
    if scope is None:
        # E14 already proved this exact result. Being present in a pending event
        # cannot grant its wording, nor can a visible name grant the rest of a line.
        # A witnessed exchange can be wider than the action result. Use the
        # longest *single* proved quotation containing it, never the whole line by proximity.
        person = chain.entity(cue.viewpoint)
        check(person in chain._people, "unresolved_viewpoint")
        return max(
            (
                p.citation
                for p in chain.visible(person).events
                if p.citation.source == pin.source
                and (p.moment is None or p.moment <= moment)
                and p.citation.spans[0].paragraph == anchor
                and _inside(pin, (p.citation,))
            ),
            default=pin,
            key=lambda q: len(q.quote),
        )
    check(
        type(scope) is View
        and scope.snapshot == snapshot
        and scope.task == parent
        and scope.role == "P08"
        and scope.cutoff == snapshot.last_chapter == frame.chapter
        and chain.entity(cue.viewpoint) == scope.viewpoint
        and scope.day == moment
        and moment > 0
        and scope.allowed,
        "wrong_seam_view",
    )
    # Reopen only the final scene from the same lock chain. E13 checks both
    # occurrence and receipt dates. A gap must not become a synthetic join.
    dated = replace(chain, day=moment)
    visible = {}
    for interval in scope.allowed:
        ch, n = interval.position
        if ch != frame.chapter or n < anchor:
            continue
        q = dated._excerpt(interval)
        check(q and n not in visible, "missing_visible_seam")
        visible[n] = q
    check(anchor in visible and _inside(pin, (visible[anchor],)), "missing_visible_seam")
    end = chain.tail[-1].spans[-1]
    seam = frame.version.excerpt(anchor, visible[anchor].spans[0].start, end.paragraph, end.end)
    check(
        all(
            s.start == s.end or s.paragraph in visible and visible[s.paragraph].spans == (s,)
            for s in seam.spans
        ),
        "missing_visible_seam",
    )
    check(chain.projection.permits_speech(scope.viewpoint, seam), "missing_visible_seam")
    return seam


def transition(viewpoint):
    return f"从{viewpoint}此刻可见的现场接起。"
