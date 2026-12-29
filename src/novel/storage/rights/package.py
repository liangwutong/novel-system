"""A pinned U03 directory object names a small, independently readable edition."""

import json
from pathlib import Path

from novel.core.material import (
    Citation,
    Domain,
    Kind,
    MaterialError,
    Source,
    Stored,
    TextVersion,
)
from novel.core.rights import Catalog, Line, RightsError, Window
from novel.core.rights.policy import require
from novel.storage.material import LocalMaterialStore


def _stored(fields):
    source = fields["source"]
    return Stored(
        Source(**(source | {"domain": Domain(source["domain"])})),
        Kind(fields["kind"]),
        fields["address"],
        fields["sha256"],
        fields["size"],
    )


class LocalPackage:
    """No import, write, or search API. Only assembly chooses the trusted pins."""

    def __init__(self, root: Path, pins: tuple[Stored, ...]):
        self.root = root
        self._directories: dict[str, Catalog] = {}
        self._windows = {}
        self._pins = {p.sha256: p for p in pins}
        require(
            len(self._pins) == len(pins) and all(p.kind is Kind.ORIGINAL for p in pins),
            "invalid_pins",
        )

    def _store(self, key: str):
        pin = self._pins.get(key)
        require(pin is not None, "unregistered_package")
        s = pin.source
        return LocalMaterialStore(self.root, s.owner_id, external=s.domain is Domain.EXTERNAL), pin

    def directory(self, fingerprint: str) -> Catalog:
        store, pin = self._store(fingerprint)
        try:
            # The store always verifies the current object and digest, including on hits.
            raw = store.read(pin)
            if pin.sha256 in self._directories:
                return self._directories[pin.sha256]
            obj = json.loads(raw.decode("utf-8"))["catalog"]
            catalog = Catalog(
                obj["work_id"],
                obj["source_id"],
                obj["revision"],
                _stored(obj["original"]),
                _stored(obj["text"]),
                tuple(Line(**row) for row in obj["lines"]),
            )
            # Exact canonical encoding also excludes duplicate fields and unknown versions.
            if (
                catalog.to_bytes() == raw
                and catalog.text.source.owner_id == pin.source.owner_id
                and catalog.text.source.domain is pin.source.domain
                and catalog.text.source.branch == pin.source.branch
            ):
                self._directories[pin.sha256] = catalog
                return catalog
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            pass
        raise RightsError("invalid_directory")

    def read(self, catalog: str, bounds: Window):
        directory = self.directory(catalog)
        store, pin = self._store(catalog)
        try:
            directory.check_window(bounds)
            key = (pin.sha256, bounds)
            offsets = self._windows.get(key)
            if offsets is not None:
                # A prior successful extract checked this window and both neighbors.
                # Reopen both pinned files. Only coordinates and a digest survive the call.
                store.read(directory.original)
                content = store.read(directory.text).decode("utf-8")
                start, end, spans, digest = offsets
                return Citation(
                    directory.text.source,
                    directory.original.sha256,
                    directory.text.sha256,
                    spans,
                    content[start:end],
                    digest,
                )
            version = TextVersion.load(store, directory.original, directory.text)
            citation = directory.extract(version, bounds)
            if len(self._windows) >= 32:
                self._windows.clear()
            self._windows[key] = (
                version.paragraphs[bounds.first - 1].start + bounds.start,
                version.paragraphs[bounds.last - 1].start + bounds.end,
                citation.spans,
                citation.sha256,
            )
            return citation
        except MaterialError:
            pass
        raise RightsError("invalid_original")
