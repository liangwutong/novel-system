"""C02. Complete TXT intake using only project-authored prose and temporary U12 grants."""

from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from novel.core.rights import Action, Grant, RightsError, Rule, Selection, Use, Window
from novel.library.ingest import ingest, reopen
from novel.library.scenes.windows import partition, source
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger
from ops import study_packages as books
from ops.study_txt import (
    annotation_batches,
    annotation_book,
    prepare_first,
    reopen_first,
    select_first,
    synthetic_edition,
)
from tests.test_library_ingest import local, permit

pytestmark = pytest.mark.offline


def test_case_C02_fixed_synthetic_night_ferry_roundtrip(tmp_path):
    raw = (Path(__file__).parent / "fixtures/C02/night_ferry.txt").read_bytes()
    doc, files = synthetic_edition()

    def store(key):
        return LocalMaterialStore(tmp_path / "pack", key, external=True)

    prepared = ingest(doc, files, store, permit)
    assert [(c.volume, c.number) for c in doc.chapters] == [(1, 1), (1, 2), (2, 3), (2, 4)]
    assert not prepared.gaps and len(prepared.sections) == 1
    assert reopen(doc, prepared.edition, prepared.pin, store, permit) == prepared
    original = prepared.edition.catalog.original
    with ZipFile(BytesIO(store(original.source.owner_id).read(original))) as archive:
        assert b"".join(archive.read(f"items/{n}") for n in range(1, 5)) == raw
    reader, _, grant = local(tmp_path, prepared)
    reading = reader.prepare(
        Use("人", "工程", "编目", Action.PARSE), (Selection(grant, prepared.sections[0]),)
    )
    lines, _ = source(reading, prepared)
    assert list(lines.values()) == [s for s in raw.decode().splitlines() if not s.startswith("第")]
    batches = list(partition(prepared, lines, limit=1200, neighbor=16))
    assert [b.chapter for b in batches] == [1, 2, 3, 4]
    edge = batches[1].responsibility.last
    assert lines[edge].endswith("伸进怀里。") and lines[edge + 1].startswith("掏出来")
    assert batches[1].readable.last == edge + 1 and batches[2].readable.first == edge


def test_case_C02_first_private_selection_verified_by_u12(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    doc, files = synthetic_edition()
    raw = b"".join(files.values())
    second = raw.replace("跳板".encode(), "踏板".encode())
    monkeypatch.setattr(
        books,
        "FIRST",
        {
            doc.work_id: (doc.source_id, doc.author, 2),
            "临时乙": ("临时来源", "自拟乙", 2),
        },
    )
    source = asdict(doc)
    del source["total"], source["chapters"]
    kwargs = dict(
        root=root, signature=sha256(raw).hexdigest(), volume_sizes=(2, 2), check=permit, **source
    )
    for invalid, message in [
        (dict(author="其他"), "study_edition"),
        (dict(volume_sizes=(1, 3)), "volume_sizes"),
        (dict(signature=sha256(second).hexdigest()), "source_changed"),
        (dict(reviewed=doc.chapters[::-1]), "txt_position"),
    ]:
        with pytest.raises(RightsError, match=message):
            prepare_first(raw, **(kwargs | invalid))
    assert not (root / "pack").exists()
    first = prepare_first(raw, **kwargs)
    assert prepare_first(raw, reviewed=doc.chapters, **kwargs) == first
    # A nonstandard postscript stays in the original and gets its own reviewed mark.
    second += "完本感言\n".encode()
    signature = sha256(second).hexdigest()
    params = kwargs | dict(
        work_id="临时乙",
        source_id="临时来源",
        author="自拟乙",
        group="组乙",
        signature=signature,
        evidence=sha256(b"dummy").hexdigest(),
    )
    with pytest.raises(RightsError, match="review_line"):
        prepare_first(second, **params)
    approved = []
    starts = [int(c.key.rsplit(":", 1)[1]) for c in doc.chapters]
    for entry, start, end in zip(doc.chapters, starts, [*starts[1:], len(second)], strict=True):
        part = second[start:end]
        marks = entry.marks
        if end == len(second):
            marks += ((len(part.splitlines()), "postscript"),)
        approved.append(
            replace(
                entry, key=f"txt:{signature}:{start}", sha256=sha256(part).hexdigest(), marks=marks
            )
        )
    other = prepare_first(second, reviewed=approved, **params)
    assert other.locations[-1].kind == "postscript"
    assert not (root / "rights").exists()
    ledger = LocalLedger(root / "rights")
    now = datetime.now(UTC)

    def approve(item, purpose="summary", bounds=None):
        bounds = bounds or item.sections[0]
        grant = Grant(
            item.version + purpose,
            1,
            item.version,
            "甲",
            annotation_book(item) if purpose == "summary" else "工程",
            purpose,
            now - timedelta(hours=1),
            now + timedelta(hours=1),
            item.manifest.evidence,
            tuple(Rule(a, bounds) for a in (Action.READ, Action.RETAIN, Action.PARSE)),
        )
        ledger.issue(grant)
        return item, Selection(grant, bounds)

    a, b = approve(first), approve(other)
    with pytest.raises(RightsError, match="invalid_pins"):
        select_first(root, "双", "甲", (a, a))
    assert not (root / "pair.json").exists()
    pair = select_first(root, "双", "甲", (a, b))
    assert tuple(s.selection for s in pair) == (a[1], b[1])
    with pytest.raises(RightsError, match="study_local_only"):
        books.reviewed(root, "双", "甲")
    pin = a[1]
    opened = reopen_first(pair[0], doc, first.pin, check=permit)
    assert opened == first
    with pytest.raises(RightsError, match="wrong_edition"):
        reopen_first(pair[0], doc, other.pin, check=permit)
    batches = annotation_batches(pair[0], opened)
    work = annotation_book(opened)
    assert work == pin.grant.project == pair[0].reader.project == annotation_book(first)
    assert work != annotation_book(other)
    assert len(work) == 43 and int(work.removeprefix("annotation_"), 16)
    assert [b.chapter for b in batches] == [1, 2, 3, 4]
    with pytest.raises(RightsError, match="wrong_edition"):
        annotation_batches(pair[0], other)
    sample = approve(first, "writer", Window(1, 0, 1, 3))
    with pytest.raises(RightsError, match="wrong_edition"):
        select_first(root, "摘", "甲", ((first, replace(sample[1], grant=b[1].grant)),))
    (item,) = select_first(root, "摘", "甲", (sample,))
    assert item.reader.prepare(item.uses[0], (item.selection,)).citations[0].quote == "许雁回"
    ledger.revoke(a[1].grant)
    with pytest.raises(RightsError, match="permission_inactive"):
        reopen_first(pair[0], doc, first.pin, check=permit)
    with pytest.raises(RightsError, match="study_revoked"):
        books.reviewed(root, "双", "甲", local_only=True)
