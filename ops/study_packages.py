"""Read existing C02/U12 study packs without issuing grants or recording a reading."""

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import BytesIO
from zipfile import ZipFile

from pydantic import TypeAdapter

from novel.core.material import Domain, Stored
from novel.core.rights import Action, Grant, Reader, RightsError, Selection, Use, Window, authorize
from novel.core.rights.policy import encode, fingerprint, require
from novel.library.ingest import Manifest
from novel.prompts import RoundKey
from novel.prompts.routes import primary
from novel.storage.material import LocalMaterialStore, _guard
from novel.storage.rights import LocalLedger, LocalPackage

# No bundled reference editions. New sources require a local reviewed-library.json entry.
FIRST: dict[str, tuple[str, str, int]] = {}


SELECTIONS = {"摘": "excerpt.json", "双": "pair.json", "库": "library.json"}


@dataclass(frozen=True, slots=True)
class Pin:
    directory: Stored
    grant: Grant
    bounds: Window


@dataclass(frozen=True, slots=True)
class Source:
    reader: Reader
    selection: Selection
    uses: tuple[Use, ...]


def _uses(pin, subject, excerpt, *, local_only):
    grant = pin.grant
    purpose = "writer" if excerpt else "summary"
    base = subject, grant.project, purpose
    if local_only:
        modes = (Action.READ,) if excerpt else (Action.RETAIN, Action.PARSE)
        return tuple(Use(*base, mode) for mode in modes)

    def receiver(role):
        endpoints = {
            r.receiver
            for r in grant.rules
            if r.action is Action.SEND
            and r.receiver
            and r.receiver.role == role
            and r.bounds.covers(pin.bounds)
        }
        require(len(endpoints) == 1, "study_recipient")
        (endpoint,) = endpoints
        route = primary(RoundKey(role, "initial" if role == "L03" else "main"))
        require(
            endpoint.provider == route.provider
            and endpoint.region == {"google": "global", "deepseek": "cn"}.get(route.provider)
            and endpoint.cache
            and (route.provider != "deepseek" or endpoint.logs)
            and endpoint.retention_seconds != 0,
            "external_retention",
        )
        return endpoint

    if excerpt:
        return (Use(*base, Action.EXAMPLE, receiver("W04"), receiver("W01")),)
    return tuple(Use(*base, Action.ANNOTATE, receiver(r)) for r in ("L01", "L02", "L03")) + tuple(
        Use(*base, a)
        for a in (Action.RETAIN, Action.PARSE, Action.SEARCH, Action.EMBED, Action.COMPARE)
    )


def check_edition(root, manifest, volumes, *, catalog=None):
    """A local delivery must match the custodian's independent review, not just a title."""
    expected = FIRST.get(manifest.work_id)
    if expected:
        require((manifest.author, volumes) == expected[1:], "study_edition")
    path = root / ("reviewed-txt.json" if expected else "reviewed-library.json")
    pins = {}
    if path.exists() or path.is_symlink():
        require(path.is_file() and path.resolve() == path, "invalid_review")
        _guard(root.stat())
        _guard(path.stat(), file=True)
        data = path.read_bytes()
        pins = json.loads(data)
        require(type(pins) is dict and encode(pins) == data, "invalid_review")
    # A checked handoff pins the selected edition, even if another candidate
    # purports to have come directly from the reference platform.
    if manifest.work_id not in pins:
        require(expected and manifest.source_id == expected[0], "unreviewed_study_source")
        return
    pin = pins[manifest.work_id]
    require(
        type(pin) is dict
        and (
            expected
            or (
                manifest.author
                and pin.get("author") == manifest.author
                and pin.get("volumes") == volumes
            )
        )
        and pin.get("source_id") == manifest.source_id
        and pin.get("manifest") == fingerprint(asdict(manifest))
        and (catalog is None or pin.get("catalog") == catalog),
        "unreviewed_study_source",
    )


def _complete(root, raw, catalog, pin, *, excerpt):
    # C02 created this authenticated object. No extraction or paths from the archive.
    with ZipFile(BytesIO(raw)) as archive:
        index = json.loads(archive.read("manifest.json"))
    manifest = TypeAdapter(Manifest).validate_python(index["source"])
    lines = catalog.lines
    check_edition(root, manifest, lines[-1].volume, catalog=pin.directory.sha256)
    require(
        index["schema"] == 1
        and (manifest.work_id, manifest.source_id, manifest.revision)
        == (catalog.work_id, catalog.source_id, catalog.revision)
        and manifest.evidence == pin.grant.evidence,
        "wrong_edition",
    )
    if excerpt:
        return manifest.group
    first = next(i for i, line in enumerate(lines, 1) if line.length)
    last = next(i for i in range(len(lines), 0, -1) if lines[i - 1].length)
    require(
        not index["gaps"]
        and lines[0].volume == lines[0].chapter == 1
        and lines[-1].chapter == manifest.total == len(manifest.chapters)
        and pin.bounds == Window(first, 0, last, lines[last - 1].length),
        "incomplete_study_work",
    )
    return manifest.group


def pilot(root, prepared, grant, subject, *, first, last):
    """Open one edition for a bounded run. No pair readiness, grant issuance or model contact."""
    from ops.study_txt import annotation_book

    view = prepared.for_chapters(first, last)
    (bounds,) = view.sections
    require(
        grant.catalog == prepared.version
        and grant.evidence == prepared.manifest.evidence
        and grant.project == annotation_book(view)
        and grant.purpose == "summary",
        "annotation_scope",
    )

    def now():
        return datetime.now(UTC)

    ledger = LocalLedger(root / "rights")
    ledger.require_active((grant,))
    uses = _uses(Pin(prepared.pin, grant, bounds), subject, False, local_only=True)
    for use in uses:
        authorize(grant, use, bounds, now())
    reader = Reader(
        LocalPackage(root / "pack", (prepared.pin,)), ledger, subject, grant.project, now
    )
    require(reader.package.directory(grant.catalog) == view.edition.catalog, "wrong_edition")
    return Source(reader, Selection(grant, bounds), uses)


def _pins(root, code):
    path = root / SELECTIONS[code]
    require(path.resolve(strict=True) == path)
    _guard(path.stat(), file=True)
    data = path.read_bytes()
    pins = TypeAdapter(tuple[Pin, ...]).validate_json(data)
    require(pins and encode([asdict(p) for p in pins]) == data)
    if code != "库":
        require(len(pins) == (1 if code == "摘" else 2))
    return pins


def reviewed(root, code, subject, *, local_only=False):
    """Use a private selection of already-approved versions. Never trust a ready flag."""
    require(code in SELECTIONS or code == "全")
    _guard(root.stat())
    excerpt = code == "摘"
    pair = _pins(root, "双") if code in ("双", "全") else ()
    extra = _pins(root, "库") if code in ("库", "全") else ()
    pins = _pins(root, "摘") if excerpt else pair + extra
    ledger = LocalLedger(root / "rights")
    package = LocalPackage(root / "pack", tuple(p.directory for p in pins))

    def now():
        return datetime.now(UTC)

    groups, works, texts = set(), set(), set()
    sources = []
    for i, p in enumerate(pins):
        grant = p.grant
        require(
            grant.catalog == p.directory.sha256 and p.directory.source.domain is Domain.EXTERNAL
        )
        try:
            ledger.require_active((grant,))
        except RightsError:
            # Unknown or unreadable does not establish a withdrawal.
            ledger.receipt(grant)
            raise RightsError("study_revoked") from None
        uses = _uses(p, subject, excerpt, local_only=True)
        for use in uses:
            authorize(grant, use, p.bounds, now())
        c = package.directory(grant.catalog)
        c.check_window(p.bounds)
        store = LocalMaterialStore(package.root, p.directory.source.owner_id, external=True)
        raw = store.read(c.original)
        store.read(c.text)
        group = _complete(root, raw, c, p, excerpt=excerpt)
        if not excerpt:
            # A deployment without a preset pair has already verified each
            # edition against reviewed-library.json in _complete.
            if FIRST:
                require((c.work_id in FIRST) == (i < len(pair)), "wrong_selection")
            groups.add(group)
            works.add(c.work_id)
            texts.add(c.text.sha256)
        reader = Reader(package, ledger, subject, grant.project, now)
        sources.append(Source(reader, Selection(grant, p.bounds), uses))
    if not excerpt:
        require(len(works) == len(groups) == len(texts) == len(pins), "duplicate_study_source")
        require(not pair or FIRST.keys() <= works, "wrong_selection")
    ledger.require_active(tuple(p.grant for p in pins))
    if local_only:
        return tuple(sources)

    # Establish local integrity first. Never grant any remote use from a local read.
    approved = []
    for source in sources:
        selection = source.selection
        try:
            uses = _uses(selection, subject, excerpt, local_only=False)
            for use in uses:
                authorize(selection.grant, use, selection.bounds, now())
        except RightsError:
            raise RightsError("study_local_only") from None
        approved.append(Source(source.reader, selection, uses))
    return tuple(approved)
