"""Prepare a version-bound source for C01 or an isolated U12 read-only package."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile, ZipInfo

from pydantic import TypeAdapter

from novel.core.material import Domain, Kind, MaterialStore, Source, Stored, TextVersion
from novel.core.rights import Action, Catalog, Grant, Reader, Selection, Use, Window
from novel.core.rights.policy import digest, encode, fingerprint, require
from novel.library.rights import Builder, Edition, Publisher

from .directory import Chapter, Gap, Location, Manifest, parse
from .search import Chunk, comparison_char, project

__all__ = [
    "Chapter",
    "Chunk",
    "Gap",
    "Location",
    "Manifest",
    "Prepared",
    "ingest",
    "reopen",
    "comparison_char",
]

# The custodian checks the entire delivery, including quarantined originals. A Grant
# for published ranges can only be bound once the exact reading version is known.
type Check = Callable[[Manifest, Action], str]


@dataclass(frozen=True, slots=True)
class _Directory:
    schema: int
    source: Manifest
    locations: tuple[Location, ...]
    gaps: tuple[Gap, ...]


_directory = TypeAdapter(_Directory)


def _owner(manifest, scope, original_digest):
    return fingerprint([scope, asdict(manifest), original_digest])


def _proposal(manifest, catalog):
    return Edition(manifest.batch, manifest.group, manifest.holder, manifest.withdrawal, catalog)


def _scope(doc, check):
    scope = check(doc, Action.READ)
    digest(scope)
    for action in (Action.RETAIN, Action.PARSE):
        require(check(doc, action) == scope, "source_denied")
    return scope


def _sections(catalog):
    start = None
    for i, line in enumerate(catalog.lines, 1):
        if line.length:
            start = start or i
            last, end = i, line.length
        if i == len(catalog.lines) or catalog.lines[i].gap_before:
            require(start is not None, "empty_section")
            yield Window(start, 0, last, end)
            start = None


@dataclass(frozen=True, slots=True)
class Prepared:
    manifest: Manifest
    edition: Edition
    pin: Stored
    sections: tuple[Window, ...]
    locations: tuple[Location, ...]
    gaps: tuple[Gap, ...]
    _scope_id: str = field(repr=False)
    _store: MaterialStore = field(compare=False, repr=False)
    _check: Check = field(compare=False, repr=False)

    chapter_range: tuple[int, int] | None = None

    def for_chapters(self, first: int, last: int) -> "Prepared":
        """Narrow the work, keeping the original edition, absolute paragraph numbers and pins."""
        require(
            self.chapter_range is None
            and not self.gaps
            and len(self.sections) == 1
            and type(first) is type(last) is int
            and 1 <= first <= last <= self.manifest.total,
            "invalid_chapter_range",
        )
        if (first, last) == (1, self.manifest.total):
            return self
        lines = self.edition.catalog.lines
        start = next(n for n, row in enumerate(lines, 1) if row.chapter == first and row.length)
        stop = next(
            n
            for n in range(len(lines), 0, -1)
            if lines[n - 1].chapter == last and lines[n - 1].length
        )
        bounds = Window(start, 0, stop, lines[stop - 1].length)
        require(self.sections[0].covers(bounds), "outside_selection")
        return replace(self, sections=(bounds,), chapter_range=(first, last))

    def includes(self, n: int) -> bool:
        return self.chapter_range is None or self.sections[0].first <= n <= self.sections[0].last

    @property
    def version(self) -> str:
        return self.pin.sha256

    def _bind(self, grant):
        require(
            grant.catalog == self.version and grant.evidence == self.manifest.evidence,
            "wrong_edition",
        )

    def publish(self, builder: Builder, publisher: Publisher, grant: Grant) -> str:
        """Run under the custodian. C01 revalidates each section and the active permit."""
        self._bind(grant)
        require(_scope(self.manifest, self._check) == self._scope_id, "source_changed")
        c = self.edition.catalog
        original = self._store.read(c.original)
        text = self._store.read(c.text)
        c.original.verify(original)
        c.text.verify(text)
        require(builder.stage(self.edition) == self.version, "wrong_edition")
        require(_scope(self.manifest, self._check) == self._scope_id, "source_changed")
        return publisher.approve(self.edition, grant, original, text)

    def search(
        self,
        reader: Reader,
        use: Use,
        selection: Selection,
        *,
        fold: Mapping[str, str] | None = None,
    ) -> tuple[Chunk, ...]:
        """Project only a fresh reading. No source files or stale index entries are accepted."""
        self._bind(selection.grant)
        require(use.mode in (Action.SEARCH, Action.COMPARE) and use.receiver is None, "local_only")
        require(not fold or use.mode == Action.SEARCH, "invalid_fold")
        self.edition.catalog.check_window(selection.bounds)
        require(any(w.covers(selection.bounds) for w in self.sections), "outside_selection")
        reading = reader.prepare(use, (selection,))
        return project(self.version, self.locations, reading.citations[0], fold or {})


def ingest(
    manifest: Manifest,
    files: Mapping[str, bytes],
    store: Callable[[str], MaterialStore],
    check: Check,
) -> Prepared:
    require(type(manifest) is Manifest, "invalid_manifest")
    scope = _scope(manifest, check)
    require(set(files).issubset(e.key for e in manifest.chapters), "unlisted_file")
    bodies = {}
    for entry in manifest.chapters:
        if entry.key in files:
            body = files[entry.key]
            require(
                type(body) is bytes and sha256(body).hexdigest() == entry.sha256, "file_mismatch"
            )
            bodies[entry.key] = body

    text, locations, positions, gaps = parse(manifest, bodies)
    # Fixed metadata, no timestamps or untrusted entry names. The original bytes and
    # source manifest suffice to reproduce every location, including isolated files.
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr(
            ZipInfo("manifest.json"),
            encode(asdict(_Directory(1, manifest, locations, gaps))),
        )
        for i, entry in enumerate(manifest.chapters, 1):
            if entry.key in bodies:
                archive.writestr(ZipInfo(f"items/{i}"), bodies[entry.key])
    raw = payload.getvalue()
    owner = _owner(manifest, scope, sha256(raw).hexdigest())
    source = Source(Domain.EXTERNAL, owner, 1, manifest.revision)
    objects = store(owner)
    require(_scope(manifest, check) == scope, "source_changed")
    original = objects.put(source, Kind.ORIGINAL, raw)
    saved = objects.put(source, Kind.TEXT, text)
    version = TextVersion.load(objects, original, saved)
    c = Catalog.build(
        manifest.work_id,
        manifest.source_id,
        manifest.revision,
        version,
        positions,
        gaps=tuple(sorted({g.before for g in gaps if g.before is not None})),
    )
    proposal = _proposal(manifest, c)
    pin = objects.put(source, Kind.ORIGINAL, c.to_bytes())
    require(_scope(manifest, check) == scope, "source_changed")
    return Prepared(
        manifest, proposal, pin, tuple(_sections(c)), locations, gaps, scope, objects, check
    )


def reopen(
    manifest: Manifest,
    edition: Edition,
    pin: Stored,
    store: Callable[[str], MaterialStore],
    check: Check,
) -> Prepared:
    """Recover a staged directory from trusted pins without rewriting any object."""
    scope = _scope(manifest, check)
    c = edition.catalog
    owner = _owner(manifest, scope, c.original.sha256)
    require(
        c.original.source == Source(Domain.EXTERNAL, owner, 1, manifest.revision)
        and pin.source == c.original.source
        and pin.kind is Kind.ORIGINAL
        and pin.sha256 == c.fingerprint
        and edition == _proposal(manifest, c),
        "wrong_edition",
    )
    objects = store(owner)
    pin.verify(objects.read(pin))
    raw = objects.read(c.original)
    c.original.verify(raw)
    c.text.verify(objects.read(c.text))
    # Only archives we produced, with their digest already checked. Never extract paths.
    with ZipFile(BytesIO(raw)) as archive:
        index = _directory.validate_json(archive.read("manifest.json"))
    require(
        index.schema == 1 and index.source == manifest and len(index.locations) == len(c.lines),
        "invalid_directory",
    )
    require(_scope(manifest, check) == scope, "source_changed")
    return Prepared(
        manifest,
        edition,
        pin,
        tuple(_sections(c)),
        index.locations,
        index.gaps,
        scope,
        objects,
        check,
    )
