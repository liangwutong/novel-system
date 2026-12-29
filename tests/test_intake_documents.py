"""U08 plain-text intake. No output publication or model service is involved."""

import codecs
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError

import pytest

from novel.core.material import Domain, Kind, Source
from novel.storage.material import LocalMaterialStore

pytestmark = pytest.mark.offline


@pytest.fixture
def api():
    from novel.book.intake import documents

    return documents


def test_case_U08_ordered_frozen_input_and_concurrent_store(api, tmp_path, monkeypatch):
    folder = tmp_path / "委托"
    (folder / "附").mkdir(parents=True)
    main = folder / "大纲.txt"
    first = folder / "附" / "人物.txt"
    last = folder / "边界.md"
    inputs = [
        codecs.BOM_UTF8 + "船长不得下船。\r\n\r\n⚓ 靠岸。 ".encode(),
        "船长甲，\n舵手乙。".encode(),
        "终章不离港。".encode(),
    ]
    for path, raw in zip((main, first, last), inputs, strict=True):
        path.write_bytes(raw)
    listing = folder / "清单.json"
    listing.write_text('["附/人物.txt", "边界.md"]', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def read(output=tmp_path / "尚未交付", target=None, subject="replay:uid:1"):
        return api.read_submission(main, listing, output, target_chars=target, subject=subject)

    submission = read()
    assert not submission.output.exists()
    manifest = json.loads(submission.manifest)
    assert manifest["target_chars"] is None and manifest["scope"] == "local"
    assert manifest["subject"] == "replay:uid:1" and manifest["output"] == str(submission.output)
    assert [x["name"] for x in manifest["files"]] == ["大纲.txt", "附/人物.txt", "边界.md"]
    assert hashlib.sha256(submission.manifest).hexdigest() == submission.fingerprint
    assert "船长" not in repr(submission) + submission.manifest.decode()
    with pytest.raises(FrozenInstanceError):
        submission.files[0].name = "新大纲"

    assert all(
        x.fingerprint != submission.fingerprint
        for x in (read(target=30), read(subject="replay:uid:2"), read(output=tmp_path / "另一处"))
    )
    listing.write_text('["边界.md", "附/人物.txt"]', encoding="utf-8")
    assert read().fingerprint != submission.fingerprint
    listing.write_text('["附/人物.txt","边界.md"]', encoding="utf-8")
    assert read().fingerprint == submission.fingerprint
    first.write_bytes("船长丙，\n舵手乙。".encode())
    assert read().fingerprint != submission.fingerprint

    # The two retries publish exactly the already captured bytes.
    store = LocalMaterialStore(tmp_path / "objects", "渡口")
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(submission.store, [store, store])
    assert a == b
    for i, (pair, raw, meta) in enumerate(zip(a, inputs, manifest["files"], strict=True), 1):
        original, text = pair
        assert original.source == text.source == Source(Domain.COMMISSION, "渡口", i, 1)
        assert original.kind == Kind.ORIGINAL and text.kind == Kind.TEXT
        assert store.read(original) == raw
        assert store.read(text) == raw.removeprefix(codecs.BOM_UTF8)
        assert (original.sha256, text.sha256) == (meta["original_sha256"], meta["text_sha256"])


def test_case_U08_only_named_local_text_is_accepted(api, tmp_path):
    folder = tmp_path / "委托"
    folder.mkdir()
    main, listing = folder / "提纲", folder / "附件.json"
    secret = tmp_path / "私有资料.txt"
    secret.write_bytes("不允许读取".encode())
    (folder / "链接").symlink_to(secret)
    (folder / "目录链接").symlink_to(tmp_path, target_is_directory=True)
    main.write_bytes("出城。".encode())

    def read(body):
        listing.write_bytes(body.encode())
        return api.read_submission(
            main, listing, tmp_path / "作品", target_chars=500, subject="dev"
        )

    assert len(read("[]").files) == 1
    for body in (
        '{"x":1}',
        "[1]",
        '["../私有资料.txt"]',
        json.dumps([str(secret)]),
        '["链接"]',
        '["目录链接/私有资料.txt"]',
        '["缺件"]',
        '["私有资料',
    ):
        with pytest.raises(api.InputError) as error:
            read(body)
        assert error.value.__context__ is None and "私有资料" not in str(error.value)
    for raw in (b"\xff", b"\x00binary", b"\x01\x02", b"%PDF-1.6", codecs.BOM_UTF8 + b" \r\n"):
        (folder / "附件.txt").write_bytes(raw)
        with pytest.raises(api.InputError) as error:
            read('["附件.txt"]')
        assert error.value.index == 2 and error.value.__context__ is None
    main.write_bytes(b"")
    with pytest.raises(api.InputError) as error:
        read("[]")
    assert error.value.index == 1
