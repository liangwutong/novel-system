"""Local comparison boundaries. Neither identities nor study notes go to a model."""

from dataclasses import dataclass, replace

from novel.core.rights.policy import label, require
from novel.core.rights.reading import Authority
from novel.library.rights import Edition


@dataclass(frozen=True, slots=True)
class Origin:
    # Known canonical keys after checking pen names, coauthors, series and translations.
    # None is for an online-only comparator. Empty series means verified standalone.
    edition: Edition | None
    authors: tuple[str, ...]
    series: tuple[str, ...]
    # Local editorial decision for this use. A valid grant alone never selects a book.
    use: str = "候选"

    def keys(self):
        require(
            type(self.authors) is tuple and self.authors and type(self.series) is tuple,
            "missing_study_origin",
        )
        label(*self.authors, *self.series)
        keys = {("author", a) for a in self.authors} | {("series", s) for s in self.series}
        if self.edition is not None:
            ed = self.edition
            keys.update(
                (
                    ("group", ed.group),
                    ("work", ed.catalog.work_id),
                    ("text", ed.catalog.text.sha256),
                )
            )
        return keys


@dataclass(frozen=True, slots=True)
class _Checked:
    authority: Authority
    allowed: frozenset[str]

    def require_active(self, grants, *, reading=None):
        require(all(g.catalog in self.allowed for g in grants), "unreviewed_study_source")
        self.authority.require_active(grants, reading=reading)


@dataclass(frozen=True, slots=True)
class StudyScope:
    """Construct once per comparison, including cases with no admissible sources."""

    origins: tuple[tuple[str, frozenset], ...]

    @property
    def allowed(self):
        return frozenset(version for version, _ in self.origins)

    @classmethod
    def reviewed(cls, sources, *, held_out):
        blocked = {key for source in held_out for key in source.keys()}
        catalogs = {}
        for source in sources:
            require(source.use == "创作", "not_creative_source")
            require(source.edition is not None, "missing_study_edition")
            keys = frozenset(source.keys())
            require(blocked.isdisjoint(keys), "study_reference_overlap")
            catalogs[source.edition.catalog.fingerprint] = keys
        return cls(tuple(catalogs.items()))

    def check_swap(self, before, *, original, changed):
        """Matched E pair. Hold the rest of the catalog fixed, including its size."""
        old = before.allowed - self.allowed
        new = self.allowed - before.allowed
        require(len(old) == len(new) == 1, "not_a_work_swap")
        require(
            original <= before.allowed
            and changed <= self.allowed
            and original - changed == old
            and changed - original == new,
            "swap_not_in_context",
        )
        previous = dict(before.origins)[next(iter(old))]
        replacement = dict(self.origins)[next(iter(new))]
        require(replacement.isdisjoint(previous), "not_a_work_swap")

    def check_input(self, mode, package, *, expected=None, selected=None, process=None):
        """Check the actual G12 input. Neither API delivery nor literary quality follows."""
        from novel.library.selection import Result

        reading = package.compiled.reading
        if mode == "A":
            require(
                not self.allowed and not package.links and not reading and not package.withdrawn,
                "example_not_off",
            )
            return frozenset()
        require(reading and package.links, "no_example_received")
        versions = frozenset(s.grant.catalog for s in reading.selections)
        require(
            versions == {link.ref.version for link in package.links} <= self.allowed,
            "unreviewed_study_source",
        )
        if mode == "D":
            require(
                isinstance(selected, Result)
                and selected.identity == package.identity
                and {link.ref for link in package.links} <= {p.ref for p in selected.parts},
                "no_automatic_selection",
            )
            return versions
        require(
            len(self.allowed) == len(package.links) == 1
            and (expected,) == tuple(s.bounds for s in reading.selections),
            "wrong_pinned_range",
        )
        link = package.links[0]
        if mode == "B":
            require(link.short and link.windows == (expected,), "not_a_single_scene")
            return versions
        require(
            mode == "C"
            and process
            and process.complete
            and process.part.long
            and process.part.ref == link.ref
            and process.part.windows == (expected,)
            and process.reading
            and process.reading.fingerprint == link.receipt
            and link.windows == (expected,),
            "not_a_complete_process",
        )

        return versions

    def access(self, access):
        """G05. Fail the entire search before opening any of its indexes."""

        def read(identity):
            permit = access(identity)
            if permit is not None:
                require(
                    all(s.selection.grant.catalog in self.allowed for s in permit.sources),
                    "unreviewed_study_source",
                )
            return permit

        return read

    def reader(self, original):
        """U12. Also cover preselected examples, expansion and renewed reads."""
        return replace(original, authority=_Checked(original.authority, self.allowed))
