"""Use only explicit predicates and exact, same-scene evidence for direction vetoes."""

import hashlib
import re
from dataclasses import dataclass, replace

from novel.core.rights.policy import require
from novel.library.retrieve.model import approved, decode


@dataclass(frozen=True, slots=True)
class Direction:
    actor: str
    target: str
    choice: str

    def reversed(self):
        return Direction(self.target, self.actor, self.choice)


def requested(text):
    labels = re.fullmatch(r"行动者([^，。]+)，对象([^，。]+)。选择([^。]+)。?", text)
    if labels and labels[1] != labels[2]:
        return Direction(*labels.groups())


class Scope:
    def __init__(self, retriever, raw):
        self.retriever = retriever
        self.question, anonymous, token = decode(raw)
        self.identity = hashlib.sha256(raw).hexdigest()
        self.permit = retriever.access(self.identity)
        approved(self.permit, anonymous, token)

    def source(self, c):
        return next(
            (
                s
                for s in self.permit.sources
                if s.selection.grant.catalog == c.version
                and s.selection.grant.fingerprint == c.stamp
                and s.selection.bounds.covers(c.target)
                and s.selection.bounds.covers(c.hit)
            ),
            None,
        )

    def verify(self, recall):
        if (
            recall.identity != self.identity
            or recall.question != self.question
            or self.retriever.access(self.identity) != self.permit
        ):
            return False
        batches = {}
        for lane in recall.lanes.values():
            for c in lane:
                s = self.source(c)
                if not s:
                    return False
                if c.stamp not in batches:
                    release = self.retriever.publication.current(
                        self.permit.use_for(s.selection.grant), s.selection.grant
                    )
                    if not release:
                        return False
                    batches[c.stamp] = release.batch
                if c.batch != batches[c.stamp]:
                    return False
        return True

    def direction(self, identity, c):
        require(identity == self.identity, "stale_recall")
        if len(c.scenes) != 1 or len(c.events) != 1:
            return None
        selection = replace(self.source(c).selection, bounds=c.target)
        rows = self.retriever.evidence.read(
            self.permit.use_for(selection.grant), selection, scene=c.scenes[0]
        )
        names = {r.number: r.data for r in rows if r.kind == "name"}
        events = [r for r in rows if r.kind == "event"]
        if len(events) != 1 or events[0].number != c.events[0]:
            return None
        event = events[0].data
        actor = names.get(event.actor)
        target = names.get(event.target_name)
        if not actor or event.target_name and not target:
            return None
        name = target.original if target else event.target

        def people(label):
            return {n.person for n in names.values() if n.original == label}

        actors, targets = people(actor.original), people(name)
        if len(actors) == len(targets) == 1 and actors != targets:
            return Direction(actor.original, name, event.choice)
