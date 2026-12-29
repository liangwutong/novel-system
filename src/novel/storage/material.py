"""Immutable local objects. Only a later database transaction publishes a reference."""

import fcntl
import hashlib
import json
import os
import stat
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from novel.core.material import Domain, Kind, MaterialError, Source, Stored

_DIRECTORY = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY


def _guard(info, *, file=False):
    valid = (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1 if file else stat.S_ISDIR(info.st_mode)
    )
    if not valid or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise MaterialError("unsafe_object")


@contextmanager
def _open_folder(directory: Path, anchor: Path, *, create: bool) -> Iterator[int]:
    """Resolve from the filesystem root with pinned descriptors, never by following a link."""
    fd = os.open(directory.anchor, _DIRECTORY)
    try:
        for i, part in enumerate(directory.parts[1:], 1):
            try:
                child = os.open(part, _DIRECTORY, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                _guard(os.fstat(fd))
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                os.fsync(fd)
                child = os.open(part, _DIRECTORY, dir_fd=fd)
            else:
                # Recommit directories left by a previous creator interrupted before fsync.
                if create and i >= len(anchor.parts) - 1:
                    try:
                        os.fsync(fd)
                    except OSError:
                        os.close(child)
                        raise
            os.close(fd)
            fd = child
            if i >= len(anchor.parts) - 1:
                _guard(os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


def _read_checked(directory: int, name: str, ref: Stored) -> bytes:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        before = os.fstat(stream.fileno())
        _guard(before, file=True)
        if before.st_size != ref.size:
            raise MaterialError("content_mismatch")
        data = stream.read()
        after = os.stat(name, dir_fd=directory, follow_symlinks=False)
        _guard(after, file=True)
        if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
            raise MaterialError("object_changed")
        ref.verify(data)
        return data


def _address(source: Source, kind: Kind, sha: str) -> str:
    identity = json.dumps(
        [source.owner_id, source.local_id, source.revision, source.branch],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    key = hashlib.sha256(identity).hexdigest()
    return f"objects/{source.domain.value}/{kind.value}/{key[:2]}/{key}/{sha}"


class LocalMaterialStore:
    """Bind one book or one external edition. Publication and permission are separate."""

    def __init__(
        self,
        root: Path,
        owner_id: str,
        *,
        external: bool = False,
        checkpoint: Callable[[str], None] | None = None,
    ):
        if (
            not isinstance(root, Path)
            or not root.is_absolute()
            or ".." in root.parts
            or not root.name
        ):
            raise MaterialError("unsafe_root")
        if type(external) is not bool or not isinstance(owner_id, str) or not owner_id:
            raise MaterialError("invalid_owner")
        self.root = root
        self.owner_id = owner_id
        self.external = external
        self.checkpoint = checkpoint

    def _hit(self, stage):
        if self.checkpoint is not None:
            self.checkpoint(stage)

    def _scope(self, source, kind):
        if (
            type(source) is not Source
            or type(kind) is not Kind
            or source.owner_id != self.owner_id
            or (source.domain is Domain.EXTERNAL) != self.external
        ):
            raise MaterialError("scope_mismatch")

    def read(self, ref: Stored) -> bytes:
        if type(ref) is not Stored:
            raise MaterialError("invalid_reference")
        self._scope(ref.source, ref.kind)
        if ref.address != _address(ref.source, ref.kind, ref.sha256):
            raise MaterialError("address_mismatch")
        path = self.root / ref.address
        try:
            with _open_folder(path.parent, self.root, create=False) as parent:
                return _read_checked(parent, path.name, ref)
        except OSError:
            pass
        raise MaterialError("object_unavailable")

    def put(self, source: Source, kind: Kind, data: bytes) -> Stored:
        self._scope(source, kind)
        if type(data) is not bytes:
            raise MaterialError("invalid_bytes")
        if kind is Kind.TEXT:
            valid = True
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                valid = False
            if not valid:
                raise MaterialError("invalid_utf8")
        sha = hashlib.sha256(data).hexdigest()
        ref = Stored(source, kind, _address(source, kind, sha), sha, len(data))
        path = self.root / ref.address
        try:
            with _open_folder(path.parent, self.root, create=True) as parent:
                # Writers for the same revision serialize on its directory inode.
                fcntl.flock(parent, fcntl.LOCK_EX)
                try:
                    os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    self._install(parent, path.name, data)
                os.fsync(parent)
                self._hit("after_directory")
                with _open_folder(path.parent, self.root, create=False) as fresh:
                    if not os.path.samestat(os.fstat(parent), os.fstat(fresh)):
                        raise MaterialError("object_directory_changed")
                    _read_checked(fresh, path.name, ref)
            return ref
        except OSError:
            pass
        raise MaterialError("object_write_failed")

    def _install(self, parent, name, data):
        tmp = ".tmp-" + uuid.uuid4().hex
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                self._hit("after_write")
                os.fchmod(stream.fileno(), 0o400)
                os.fsync(stream.fileno())
                self._hit("after_sync")
            os.rename(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
            self._hit("after_rename")
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=parent)
            except FileNotFoundError:
                pass
            raise
