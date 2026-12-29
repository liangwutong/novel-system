import hashlib
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, MaterialError, Source, TextVersion
from novel.storage.material import LocalMaterialStore

pytestmark = pytest.mark.offline


@pytest.fixture
def source():
    return Source(Domain.COMMISSION, "书1", 1, 1)


def test_case_U03_byte_roundtrip(tmp_path, source):
    base = tmp_path / "新书"
    store = LocalMaterialStore(base, "书1")
    raw = "灯灭了。\r\n☁️船来了。灯灭了。".encode()
    original = store.put(source, Kind.ORIGINAL, b"\xef\xbb\xbf" + raw)
    text = store.put(source, Kind.TEXT, raw)
    assert original.sha256 != text.sha256 and text.sha256 == hashlib.sha256(raw).hexdigest()
    assert original.address != text.address and "书1" not in text.address
    reopened = LocalMaterialStore(base, "书1")
    v = TextVersion.load(reopened, original, text)
    hit = v.locate(2, "船来了。").unique()
    assert v.verify(hit) == "船来了。"
    assert text == store.put(source, Kind.TEXT, raw)
    assert reopened.read(text) == raw
    with pytest.raises(MaterialError):
        reopened.read(replace(text, source=replace(source, revision=2)))
    with pytest.raises(MaterialError):
        reopened.read(replace(text, kind=Kind.ORIGINAL))


def test_case_U03_identity(tmp_path, source):
    store = LocalMaterialStore(tmp_path, "书1")
    ext = LocalMaterialStore(tmp_path, "书1", external=True)
    other = LocalMaterialStore(tmp_path, "书2")
    outside = replace(source, domain=Domain.EXTERNAL)
    data = b"abc"
    item = store.put(source, Kind.TEXT, data)
    book = ext.put(outside, Kind.TEXT, data)
    assert item.address != book.address
    for reader in (ext, other):
        with pytest.raises(MaterialError):
            reader.read(item)
    with pytest.raises(MaterialError):
        ext.put(source, Kind.TEXT, data)
    with pytest.raises(MaterialError):
        store.put(outside, Kind.TEXT, data)
    with pytest.raises(MaterialError):
        store.put(source, Kind.TEXT, b"\xff")
    ref = store.put(replace(source, domain=Domain.CANDIDATE, branch="甲"), Kind.TEXT, data)
    with pytest.raises(MaterialError):
        store.read(replace(ref, source=replace(ref.source, branch="乙")))


def test_case_U03_concurrent_store(tmp_path, source):
    store = LocalMaterialStore(tmp_path / "新书", "书1")
    data = ("落潮。" * 1000).encode()
    with ThreadPoolExecutor(max_workers=8) as pool:
        refs = list(pool.map(lambda _: store.put(source, Kind.ORIGINAL, data), range(24)))
    assert len(set(refs)) == 1
    assert store.read(refs[0]) == data
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 1


def test_case_U03_no_replace_corrupt_object(tmp_path, source):
    store = LocalMaterialStore(tmp_path, "书1")
    item = store.put(source, Kind.TEXT, b"abc")
    file = tmp_path / item.address
    file.chmod(0o600)
    file.write_bytes(b"xyz")
    with pytest.raises(MaterialError):
        store.read(item)
    with pytest.raises(MaterialError):
        store.put(source, Kind.TEXT, b"abc")
    assert file.read_bytes() == b"xyz"


@pytest.mark.parametrize("kind", ["root", "parent", "file", "hard"])
def test_case_U03_link_rejection(tmp_path, source, kind):
    base = tmp_path / "book"
    escape = tmp_path / "other"
    escape.mkdir()
    store = LocalMaterialStore(base, "书1")
    item = store.put(source, Kind.TEXT, b"abc")
    obj = base / item.address
    if kind in ("root", "parent"):
        path = base if kind == "root" else obj.parent
        path.rename(escape / "stashed")
        path.symlink_to(escape / "stashed", target_is_directory=True)
    else:
        obj.rename(escape / "stashed")
        if kind == "file":
            obj.symlink_to(escape / "stashed")
        else:
            os.link(escape / "stashed", obj)
    with pytest.raises(MaterialError):
        store.read(item)
    with pytest.raises(MaterialError):
        store.put(source, Kind.TEXT, b"abc")


@pytest.mark.parametrize("where", ["after_write", "after_sync", "after_rename", "after_directory"])
def test_case_U03_process_stop(tmp_path, source, where):
    code = """
from novel.core.material import Domain, Kind, Source
from novel.storage.material import LocalMaterialStore
from pathlib import Path
import os,sys
def fail(step):
    if step==sys.argv[2]:
        os._exit(77)
LocalMaterialStore(Path(sys.argv[1]),"书1",checkpoint=fail).put(Source(Domain.COMMISSION,"书1",1,1),Kind.TEXT,b"ABC")
"""
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code, str(tmp_path), where], check=False, timeout=10
    )
    assert proc.returncode == 77
    objects = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(objects) == 1
    if where in ("after_write", "after_sync"):
        assert objects[0].name.startswith(".tmp-")
    else:
        assert objects[0].read_bytes() == b"ABC"
    store = LocalMaterialStore(tmp_path, "书1")
    ref = store.put(source, Kind.TEXT, b"ABC")
    assert store.read(ref) == b"ABC"
    assert (tmp_path / ref.address).read_bytes() == b"ABC"


def test_case_U03_after_publish_relocate(tmp_path, source):
    base = tmp_path / "workspace"

    def switch(stage):
        if stage == "after_directory":
            base.rename(tmp_path / "detached")

    store = LocalMaterialStore(base, "书1", checkpoint=switch)
    with pytest.raises(MaterialError):
        store.put(source, Kind.TEXT, b"what")


def test_case_U03_utf8_error_context(tmp_path, source):
    with pytest.raises(MaterialError) as exc:
        LocalMaterialStore(tmp_path, "书1").put(source, Kind.TEXT, b"probe\xff")
    assert exc.value.__context__ is None


def test_case_U03_root_assembly(tmp_path, monkeypatch):
    from novel.bootstrap import config
    from novel.bootstrap.config import ConfigError, load_config
    from novel.bootstrap.material import book_store

    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    c = load_config(environ={})
    store = book_store(c, "书1")
    assert store.root == c.book_dir("书1") and not store.external
    with pytest.raises(ValueError):
        book_store(c, "../production")
    # A directory may have changed since configuration was frozen.
    store.root.parent.mkdir(parents=True)
    store.root.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ConfigError):
        book_store(c, "书1")
