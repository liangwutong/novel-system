"""G05/G06 wiring. A new local query does not mint a new L04 or W01 packet."""

from dataclasses import replace

from novel.core.rights.policy import digest, require
from novel.library.rank import select
from novel.library.retrieve import Retriever

from .windows import Admission, Edition


class _Focus:
    """Substitute only the terms, leaving the catalog and all permission arguments intact."""

    def __init__(self, index, expression):
        self.index, self.expression = index, expression
        self.library = index.library

    def keyword(self, use, selection, ref, text):
        return self.index.keyword(use, selection, ref, self.expression)

    def semantic(self, use, selection, ref, text, *, kind):
        query = self.expression if kind == "original" else text + "\n" + self.expression
        return self.index.semantic(use, selection, ref, query, kind=kind)


def from_library(db, raw, retriever, scorer, *, access):
    from . import Reads

    def versions():
        index = retriever.index
        return index.encoder.version, index.lexicon.version, scorer.version

    # Bind local retrieval to the ledger, not to the already approved L04/W01 bytes.
    pinned = versions()
    for version in pinned:
        digest(version)

    def admission(identity):
        current = access(identity)
        require(
            type(current) is Admission and current.access == retriever.access(identity),
            "changed_admission",
        )
        require(versions() == pinned, "changed_retrieval")
        return current

    def resolve(identity, version, stamp):
        permit = admission(identity).access
        selections = tuple(
            s.selection
            for s in permit.sources
            if s.selection.grant.catalog == version and s.selection.grant.fingerprint == stamp
        )
        require(selections, "outside_selection")
        grant = selections[0].grant
        library = retriever.index.library
        use = permit.use_for(grant)
        release = retriever.publication.current(use, grant)
        require(release is not None, "unpublished")
        proof = library.resolve(version, grant.name, grant.revision, use, selections[0].bounds)
        require(proof.selection == selections[0], "wrong_permit")
        return Edition(
            proof.edition.catalog,
            library.reader(use, selections, subranges=True),
            release.batch,
        )

    def ranked(view, packet):
        result = select(view, scorer, packet)
        require(
            versions() == pinned
            and (result.version == pinned[2] or result.version is None and not result.selected),
            "changed_retrieval",
        )
        return result

    def search(packet, expression, excluded):
        if not expression:
            return ranked(retriever, packet)

        class Revised(Retriever):
            def search(self, raw):
                recall = super().search(raw)
                lanes = {}
                for lane, entries in recall.lanes.items():
                    left = (x for x in entries if x.key not in excluded)
                    lanes[lane] = tuple(replace(c, rank=n) for n, c in enumerate(left, 1))
                return replace(recall, lanes=lanes)

        return ranked(
            Revised(
                _Focus(retriever.index, expression),
                retriever.evidence,
                retriever.publication,
                retriever.access,
            ),
            packet,
        )

    return Reads(db, raw, access=admission, resolve=resolve, search=search, retrieval=pinned)
