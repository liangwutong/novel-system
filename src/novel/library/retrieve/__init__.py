"""G05. Anonymous, grant-filtered recall. Ranking across lanes belongs to G06."""

import hashlib
from collections import defaultdict
from dataclasses import replace

from novel.core.rights import Action
from novel.core.rights.policy import require
from novel.library.index import query_pool

from .model import (
    Access,
    Candidate,
    Drop,
    ProjectSource,
    Recall,
    Source,
    Step,
    approved,
    decode,
    directions,
)
from .paths import PassageMap

__all__ = ["Access", "Candidate", "Drop", "Recall", "Retriever", "ProjectSource", "Source", "Step"]


class Retriever:
    def __init__(self, index, evidence, publication, access):
        self.index = index
        self.evidence = evidence
        self.publication = publication
        self.access = access

    def _open(self, use, source):
        selection = source.selection
        grant = selection.grant
        proof = self.index.library.resolve(
            grant.catalog, grant.name, grant.revision, use, selection.bounds
        )
        require(proof.selection == selection, "wrong_permit")
        release = self.publication.current(use, grant)
        require(release is not None, "unpublished")
        refs = [
            ref
            for ref in release.indexes
            if ref.mode == Action.SEARCH and ref.bounds.covers(selection.bounds)
        ]
        require(len(refs) == 1, "wrong_index_scope")
        return proof.edition, release, refs[0]

    def _lanes(self, pool, use, source, ref, question):
        args = use, source.selection, ref
        local, other = question.眼前写法, question.关系与处境
        jobs = [("keyword", pool.submit(self.index.keyword, *args, local))]
        for kind, route in (
            ("original", "original"),
            ("event", "situation"),
            ("scene", "situation"),
            ("description", "overview"),
        ):
            jobs.append(
                (
                    route,
                    pool.submit(
                        self.index.semantic,
                        *args,
                        local if kind == "original" else other,
                        kind=kind,
                    ),
                )
            )
        for route, job in jobs:
            for rank, hit in enumerate(job.result(), 1):
                yield route, rank, hit

    def search(self, raw):
        question, anonymous, token = decode(raw)
        identity = hashlib.sha256(raw).hexdigest()
        permit = self.access(identity)
        approved(permit, anonymous, token)
        requests = [(s, permit.use_for(s.selection.grant)) for s in permit.sources]
        opened = [(s, use, *self._open(use, s)) for s, use in requests]
        avoid = (*permit.excludes, question.回避条件)
        terms = tuple(t for t in avoid if t and t != "无")
        lanes = defaultdict(list)
        excluded = []
        with query_pool(max_workers=3) as pool:
            for source, use, edition, release, ref in opened:
                rows = self.evidence.read(use, source.selection)
                passages = PassageMap(source, release, edition, rows, question.需读范围.粒度)
                for route, rank, hit in self._lanes(pool, use, source, ref, question):
                    for c in passages.expand(hit, route):
                        if any(
                            t == c.group
                            or t in c.genres
                            or t in c.description
                            or t in c.quote
                            or any(t in s.quote for s in c.steps)
                            for t in terms
                        ):
                            excluded.append(Drop(c.route, c.version, c.hit, "avoid"))
                            continue
                        # Graph proximity uses seed rank, never compares keyword and vector scores.
                        priority = rank if c.route == "links" else -hit.score
                        lanes[c.route].append((priority, c))
        output = {}
        for route, items in lanes.items():
            items.sort(
                key=lambda item: (item[0], item[1].version, item[1].hit.first, item[1].hit.start)
            )
            found = {}
            for _, c in items:
                # Preserve distinct hits in one story, not the same position from two seed lanes.
                marker = c.key, c.hit, c.process, c.paths if route != "links" else c.paths[1:]
                if marker not in found:
                    found[marker] = replace(c, rank=len(found) + 1)
                    if len(found) == 20:
                        break
            output[route] = tuple(found.values())
        for source, use, _, release, _ in opened:
            require(
                self.publication.current(use, source.selection.grant) == release, "stale_release"
            )
        require(permit == self.access(identity), "stale_approval")
        return Recall(
            identity,
            question,
            permit.genres or directions(question),
            output,
            tuple(dict.fromkeys(excluded)),
        )
