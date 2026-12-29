"""Byte-exact public bundle. The released path is never used as a source for a new edition."""

import os
import tempfile
import uuid
from hashlib import sha256
from pathlib import Path

from novel.core.material.model import check
from novel.prompts.compile.model import canonical


def entries(parts):
    return tuple(
        dict(name=name, bytes=len(blob), sha256=sha256(blob).hexdigest()) for name, blob in parts
    )


def render(doc, store):
    display = doc.presentation
    body = []
    contents = []
    chapter_index = []
    for frame in doc.frames:
        if display["volume_titles"] and (
            not body or doc.frames[frame.chapter - 2].volume != frame.volume
        ):
            contents.append(frame.volume_title)
            body.append(frame.volume_title.encode())
        if display["chapter_titles"]:
            contents.append(("  " if display["volume_titles"] else "") + frame.title)
            body.append(frame.title.encode())
        raw = store.read(frame.version.text)
        frame.version.text.verify(raw)
        body.append(raw)
        chapter_index.append(
            dict(
                chapter=frame.chapter,
                volume=frame.volume,
                bytes=len(raw),
                sha256=frame.version.text.sha256,
            )
        )
    text = b"\n\n".join(body)
    if not text.endswith(b"\n"):
        text += b"\n"
    directory = "".join(line + "\n" for line in contents).encode()
    public = (("正文.txt", text), ("目录.txt", directory))
    index = canonical(
        dict(
            version=doc.digest,
            encoding="UTF-8",
            linebreak="LF",
            chapters=chapter_index,
            files=entries(public),
            **({"presentation": display} if not all(display.values()) else {}),
        )
    )
    return (*public, ("版本清单.json", (index + "\n").encode()))


def destination(output, book):
    root = Path(output)
    check(
        root.is_absolute()
        and root.name
        and ".." not in root.parts
        and root.resolve() == root
        and Path(book).name == book
        and book not in (".", ".."),
        "unsafe_output",
    )
    return root / book


def same(path, parts):
    if path.is_symlink() or not path.is_dir():
        return False
    if {p.name for p in path.iterdir()} != {name for name, _ in parts}:
        return False
    for name, blob in parts:
        child = path / name
        if child.is_symlink() or not child.is_file() or child.read_bytes() != blob:
            return False
    return True


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, parts):
    root = path.parent
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(root.resolve() == root, "unsafe_output")
    if same(path, parts):
        _sync(root)
        return
    with tempfile.TemporaryDirectory(prefix=".准备-", dir=root) as tmp:
        staging = Path(tmp)
        for name, blob in parts:
            with (staging / name).open("xb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
        check(same(staging, parts), "incomplete_bundle")
        _sync(staging)
        if path.exists() or path.is_symlink():
            if same(path, parts):
                return
            path.rename(root / f".异常-{path.name}-{uuid.uuid4().hex}")
        try:
            staging.rename(path)
        except OSError:
            if not same(path, parts):
                raise
        _sync(root)
    check(same(path, parts), "changed_publication")
