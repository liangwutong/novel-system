"""Freeze all participants into one H04/H05 trial. No per-branch reservations."""

from dataclasses import asdict, dataclass, replace

from novel.core.material import Domain
from novel.core.material.model import check
from novel.gateway.tools.protocol import fingerprint
from novel.planning.resources import Flow, Pool, Road, Use

from .path import Mark


@dataclass(frozen=True, repr=False)
class Line:
    actor: int
    last: Mark
    road: Road
    needs: tuple[tuple[str, str], ...] = ()
    uses: tuple[Use, ...] = ()
    flows: tuple[Flow, ...] = ()


def converge(base, action, lines, history):
    """Direct travel from the latest attested position. Need a new leg if interrupted."""
    terms = base.terms
    r = terms.resources
    ordered = sorted(lines, key=lambda x: x.actor)
    check(
        r
        and ordered
        and len({x.actor for x in ordered}) == len(ordered)
        and len({x.road.destination for x in ordered}) == 1
        and action in base.actions.actions
        and not any(e.action == action and e.when for e in terms.events),
        "wrong_meeting",
    )
    pools = {p.name: p for p in r.pools}
    roads, uses, flows, chosen = map(list, (r.roads, r.uses, r.flows, r.chosen))
    for x in ordered:
        who = f"实体{x.actor}"
        check(
            x.actor > 0
            and x.road.carrier == who
            and x.last.pin.source.domain == Domain.FINAL
            and x.last.pin.source.owner_id == base.actions.snapshot.book_id,
            "wrong_origin",
        )
        pools.setdefault(who, Pool(who))
        ready = x.last.day
        for version, stage in x.needs:
            if not history.knows(version, x.actor, stage):
                return None
            v = history.versions[version]
            m = v.stages.get(stage) or v.learned()
            check(m.pin.source.owner_id == x.last.pin.source.owner_id, "wrong_message")
            ready = max(ready, m.day)
        chosen.append((len(uses) + 1, len(uses) + 2, len(roads) + 1))
        roads.append(x.road)
        uses.extend(
            (
                Use(0, (who,), x.road.origin, start=x.last.day, release=ready),
                Use(action, (who,), x.road.destination),
            )
        )
        uses.extend(x.uses)
        flows.extend(x.flows)
    source = fingerprint([r.source, [asdict(x) for x in ordered]])
    combined = replace(
        r,
        source=source,
        pools=tuple(pools.values()),
        uses=tuple(uses),
        flows=tuple(flows),
        roads=tuple(roads),
        chosen=tuple(chosen),
    )
    return replace(base, terms=replace(terms, resources=combined))
