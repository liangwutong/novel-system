"""The local custodian keeps grant pins and cleanup receipts outside the read-only pack."""

import fcntl
import hashlib
import json
import os
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from novel.core.material import MaterialError
from novel.core.rights import (
    Action,
    Artifact,
    Cleaner,
    Grant,
    RightsError,
    Selection,
    Use,
    authorize,
)
from novel.core.rights.policy import digest, encode, fingerprint, require
from novel.storage.material import _guard, _open_folder

_FILE = "permissions.json"
_LOCAL = {"cache", "derived", "index", "backup"}


def _load(directory):
    try:
        fd = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as f:
        _guard(os.fstat(fd), file=True)
        data = f.read()
    obj = json.loads(data.decode("utf-8"))
    require(
        type(obj) is dict
        and type(obj.get("entries")) is dict
        and obj.get("sha256") == fingerprint(obj["entries"])
        and encode(obj) == data,
        "invalid_ledger",
    )
    return obj["entries"]


def _save(directory, entries):
    tmp = ".permission-" + uuid.uuid4().hex
    data = encode({"entries": entries, "sha256": fingerprint(entries)})
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _FILE, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


@dataclass(frozen=True, slots=True)
class Cleanup:
    permission: str
    readings: tuple[str, ...]
    pending: tuple[Artifact, ...]
    confirmed: tuple[Artifact, ...]


def _entry(rows, grant, revoked=False):
    entry = rows.get(grant.fingerprint)
    require(entry is not None and entry["revoked"] is revoked, "permission_inactive")
    return entry


def _receipt(grant, row):
    return Cleanup(
        grant.fingerprint,
        tuple(row["readings"]),
        tuple(Artifact(**a) for a in row["pending"]),
        tuple(Artifact(**a) for a in row["confirmed"]),
    )


class LocalLedger:
    """Small-pack registry. Issue and revoke are custodian operations only."""

    def __init__(self, root: Path):
        require(root.is_absolute() and root.name and ".." not in root.parts, "invalid_ledger_path")
        self.root = root

    @contextmanager
    def _locked(self, *, create=False):
        try:
            with _open_folder(self.root, self.root, create=create) as fd:
                fcntl.flock(fd, fcntl.LOCK_EX)
                entries = _load(fd)
                before = fingerprint(entries)
                yield entries
                if before != fingerprint(entries):
                    _save(fd, entries)
        except RightsError:
            raise
        except (ValueError, OSError, TypeError, KeyError, RecursionError):
            raise RightsError("ledger_unavailable") from None

    def issue(self, grant: Grant):
        with self._locked(create=True) as entries:
            pin = grant.fingerprint
            if pin in entries:
                _entry(entries, grant)
                return
            name = fingerprint(grant.name)
            for prior in entries.values():
                if prior["name"] == name:
                    require(
                        prior["revoked"]
                        and not prior["pending"]
                        and grant.revision > prior["revision"],
                        "invalid_successor",
                    )
            entries[pin] = {
                "name": name,
                "revision": grant.revision,
                "revoked": False,
                "readings": [],
                "pending": [],
                "confirmed": [],
            }

    def require_active(self, grants, *, reading=None):
        if reading is not None:
            digest(reading)
        with self._locked() as rows:
            for grant in grants:
                row = _entry(rows, grant)
                if reading is not None and reading not in row["readings"]:
                    row["readings"].append(reading)

    def track(self, grant: Grant, item: Artifact):
        """Register a dependency before storing it. Registration grants no retention right."""
        require(type(item) is Artifact)
        with self._locked() as rows:
            row = _entry(rows, grant)
            if asdict(item) not in row["pending"]:
                row["pending"].append(asdict(item))

    def publish(
        self,
        selection: Selection,
        item: Artifact,
        *,
        use: Use,
        now: Callable[[], datetime],
        commit: Callable[[], object],
    ) -> None:
        """Only finalize a tracked local copy while mutually exclusive with revocation."""
        require(item.kind in _LOCAL and use.mode is Action.RETAIN, "invalid_retention")
        with self._locked() as rows:
            row = _entry(rows, selection.grant)
            require(asdict(item) in row["pending"], "untracked_copy")
            authorize(selection.grant, use, selection.bounds, now())
            commit()

    def revoke(self, grant: Grant) -> Cleanup:
        with self._locked() as rows:
            row = rows.get(grant.fingerprint)
            require(row is not None, "unknown_grant")
            row["revoked"] = True
            return _receipt(grant, row)

    def receipt(self, grant: Grant) -> Cleanup:
        with self._locked() as rows:
            return _receipt(grant, _entry(rows, grant, True))

    def clean(self, grant: Grant, owner: Cleaner) -> Cleanup:
        # Never keep a lock over someone else's I/O. Record successful items separately.
        for item in self.receipt(grant).pending:
            settled = owner.remove(item)
            if item.kind == "remote":
                require(settled is True, "cleanup_pending")
            require(owner.absent(item) is True, "cleanup_pending")
            with self._locked() as rows:
                row = _entry(rows, grant, True)
                saved = asdict(item)
                if saved in row["pending"]:
                    row["pending"].remove(saved)
                    row["confirmed"].append(saved)
        return self.receipt(grant)


class ManagedCopies:
    """Delete only tracked reproducible copies in the dedicated, custodian-owned directory."""

    def __init__(self, root: Path):
        require(root.is_absolute() and root.name and ".." not in root.parts, "invalid_copy_path")
        self.root = root

    def _inspect(self, item, *, remove):
        require(
            type(item) is Artifact and item.kind in _LOCAL,
            "external_cleanup_required",
        )
        name = f"{item.kind}-{item.key}"
        try:
            with _open_folder(self.root, self.root, create=False) as folder:
                fcntl.flock(folder, fcntl.LOCK_EX)
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                except FileNotFoundError:
                    os.fsync(folder)
                    return True
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(fd)
                    _guard(info, file=True)
                    if not remove:
                        return False
                    require(
                        hashlib.file_digest(stream, "sha256").hexdigest() == item.sha256,
                        "copy_changed",
                    )
                    current = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    require(
                        os.path.samestat(info, current) and info.st_ctime_ns == current.st_ctime_ns,
                        "copy_changed",
                    )
                    os.unlink(name, dir_fd=folder)
                    os.fsync(folder)
                    return True
        except (OSError, MaterialError):
            raise RightsError("cleanup_pending") from None

    def remove(self, item: Artifact) -> None:
        self._inspect(item, remove=True)

    def absent(self, item: Artifact) -> bool:
        return self._inspect(item, remove=False)
