"""Validate local path bindings without creating resources."""

import hashlib
import os
import re
import stat
import sys
from pathlib import Path


def _check_node(path: Path, *, file: bool = False) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    allowed = stat.S_ISREG(st.st_mode) and st.st_nlink == 1 if file else stat.S_ISDIR(st.st_mode)
    if not allowed or st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise ValueError("unsafe_node")


def _relative_path(raw: str | Path) -> Path:
    if not isinstance(raw, str | Path) or not str(raw) or "\\" in str(raw):
        raise ValueError("path")
    str(raw).encode("utf-8")
    path = Path(raw)
    if ".." in path.parts or any(ord(c) < 32 for c in str(raw)):
        raise ValueError("path")
    return path


def project_root() -> Path:
    """Anchor the installation in the provisioned project, never in the caller's cwd."""
    venv = Path(sys.prefix)
    if not venv.is_absolute() or venv.name != ".venv" or venv.is_symlink():
        raise ValueError("venv")
    project = venv.resolve(strict=True).parent
    for marker in (".venv/pyvenv.cfg", "pyproject.toml", "uv.lock"):
        if not (project / marker).is_file():
            raise ValueError("installation")
    return project


def checked_path(root: Path, path: Path, *, file: bool = False) -> Path:
    suffix = path.relative_to(root)
    _check_node(root)
    current = root
    for part in suffix.parts:
        current = current / part
        _check_node(current, file=file and current == path)
    if path.resolve() != path:
        raise ValueError("path_alias")
    return path


def resource(workspace: Path, area: str, raw: str | Path, *, file: bool = False) -> Path:
    path = workspace / _relative_path(raw)
    if not path.is_relative_to(workspace / area):
        raise ValueError("area")
    if file and (path.parent != workspace / area or path.suffix != ".sqlite3"):
        raise ValueError("catalog")
    return checked_path(workspace.parent, path, file=file)


def book_path(workspace: Path, book_id: str) -> Path:
    if not isinstance(book_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9一-鿿][a-zA-Z0-9一-鿿_-]{0,95}", book_id
    ):
        raise ValueError("book_id")
    # Keep distinct internal IDs distinct also on case-insensitive filesystems.
    leaf = hashlib.sha256(book_id.encode("utf-8")).hexdigest()
    return resource(workspace, "books", Path("books") / leaf)
