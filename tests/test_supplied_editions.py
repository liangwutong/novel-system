"""Verified customer editions and receipt paths. No commercial text in these fixtures."""

import json
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from novel.core.rights import Action, Grant, RightsError, Rule, Selection
from novel.core.rights.policy import encode, fingerprint
from novel.library.ingest import ingest
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage
from ops import study_packages as books
from ops.study_txt import (
    annotation_book,
    prepare_first,
    reopen_first,
    select_first,
    synthetic_edition,
)
from tests.test_library_ingest import permit
from tests.test_study_packages import site as site

pytestmark = pytest.mark.offline


def test_case_U10_study_customer_original_is_pinned_for_pair_and_excerpt(site, monkeypatch):
    root, ledger, create, check = site
    names = ("渡灯", "海客")
    monkeypatch.setattr(books, "FIRST", {s: ("对照目录" + s, s + "作者", 2) for s in names})
    a, b = (create(s) for s in names)
    item = create(names[0], excerpt=True)
    assert not check("双", a, b)["ready"] and not check("摘", item)["ready"]
    reviews = {}
    for name, p in zip(names, (a, b), strict=True):
        key = p.directory.sha256
        catalog = LocalPackage(root / "pack", (p.directory,)).directory(key)
        store = LocalMaterialStore(root / "pack", p.directory.source.owner_id, external=True)
        with ZipFile(BytesIO(store.read(catalog.original))) as z:
            manifest = json.loads(z.read("manifest.json"))["source"]
        reviews[name] = dict(
            source_id=catalog.source_id, manifest=fingerprint(manifest), catalog=key
        )
    path = root / "reviewed-txt.json"
    data = encode(reviews)
    path.write_bytes(data)
    assert check("双", a, b)["ready"] and check("摘", item)["ready"]
    reviews[names[0]]["catalog"] = "a" * 64
    path.write_bytes(encode(reviews))
    assert not check("双", a, b)["ready"] and not check("摘", item)["ready"]
    path.write_bytes(data)
    assert not check("双", a, create(names[1], outbound=False))["ready"]
    assert not check("摘", create(names[0], excerpt=True, omit=(Action.JOINT, "W01")))["ready"]
    assert check("双", a, b)["ready"]
    ledger.revoke(b.grant)
    assert check("双", a, b)["invalidated"]


def test_case_C02_reviewed_delivery_pinned_across_intake_selection_and_reopen(
    tmp_path, monkeypatch
):

    root = tmp_path.resolve()
    doc, files = synthetic_edition()
    raw = b"".join(files.values())
    old = doc.source_id
    doc = replace(doc, source_id="user-txt-" + sha256(raw).hexdigest()[:18])
    monkeypatch.setattr(books, "FIRST", {doc.work_id: (old, doc.author, 2)})
    source = asdict(doc)
    del source["total"], source["chapters"]
    kwargs = dict(
        root=root,
        signature=sha256(raw).hexdigest(),
        volume_sizes=(2, 2),
        check=permit,
        reviewed=doc.chapters,
        **source,
    )
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        prepare_first(raw, **kwargs)
    # A custodian compares the original and pins only the particular checked delivery.
    prepared = ingest(
        doc, files, lambda owner: LocalMaterialStore(root / "pack", owner, external=True), permit
    )
    rule = dict(
        source_id=doc.source_id, manifest=fingerprint(asdict(doc)), catalog=prepared.version
    )
    register = root / "reviewed-txt.json"
    register.write_bytes(encode({doc.work_id: rule}))
    assert prepare_first(raw, **kwargs) == prepared
    for change in (
        dict(revision=2),
        dict(group="换版"),
        dict(evidence="a" * 64),
        dict(source_id="user-txt-other"),
        dict(source_id=old),
        dict(author="乙"),
        dict(reviewed=(replace(doc.chapters[0], title="另一章"), *doc.chapters[1:])),
    ):
        with pytest.raises(RightsError):
            prepare_first(raw, **(kwargs | change))
    bounds = prepared.sections[0]
    now = datetime.now(UTC)
    ledger = LocalLedger(root / "rights")

    def pick(purpose, code):
        grant = Grant(
            purpose,
            1,
            prepared.version,
            "甲",
            annotation_book(prepared) if code == "双" else "样稿",
            purpose,
            now - timedelta(hours=1),
            now + timedelta(hours=2),
            doc.evidence,
            tuple(Rule(a, bounds) for a in (Action.READ, Action.RETAIN, Action.PARSE)),
        )
        ledger.issue(grant)
        return grant, books.Pin(prepared.pin, grant, bounds)

    grant, pin = pick("summary", "双")
    writer, excerpt = pick("writer", "摘")
    (src,) = select_first(root, "摘", "甲", ((prepared, Selection(writer, bounds)),))
    assert src.selection.grant.catalog == prepared.version
    with pytest.raises(RightsError, match="study_local_only"):
        books.reviewed(root, "摘", "甲")
    src = books.pilot(root, prepared, grant, "甲", first=1, last=4)
    assert reopen_first(src, doc, pin.directory, check=permit) == prepared
    register.write_bytes(encode({doc.work_id: rule | dict(catalog="0" * 64)}))
    with pytest.raises(RightsError):
        books.reviewed(root, "摘", "甲", local_only=True)
    with pytest.raises(RightsError):
        reopen_first(src, doc, pin.directory, check=permit)


def test_case_U10_study_extensible_private_sources_keep_original_pair(site, monkeypatch):
    from ops.study_windows import Need, reread, search
    from tests.test_study_windows import Local

    root, ledger, create, check = site
    titles = ("渡灯", "海客")
    monkeypatch.setattr(books, "FIRST", {s: (s + "来源", s + "作者", 2) for s in titles})
    a, b = (create(s) for s in titles)
    assert check("双", a, b)["ready"]
    pair = (root / "pair.json").read_bytes()
    subject = a.grant.subject
    reviews = {}
    items = []
    for name in ("月色", "行路", "归舟"):
        p = create(name)
        catalog = LocalPackage(root / "pack", (p.directory,)).directory(p.grant.catalog)
        store = LocalMaterialStore(root / "pack", p.directory.source.owner_id, external=True)
        with ZipFile(BytesIO(store.read(catalog.original))) as z:
            doc = json.loads(z.read("manifest.json"))["source"]
        reviews[name] = dict(
            source_id=catalog.source_id,
            manifest=fingerprint(doc),
            catalog=p.grant.catalog,
            author=doc["author"],
            volumes=2,
        )
        items.append(p)
    selection = root / "library.json"
    selection.write_bytes(encode([asdict(p) for p in items]))
    with pytest.raises(RightsError):
        books.reviewed(root, "库", subject)
    register = root / "reviewed-library.json"
    register.write_bytes(encode(reviews))
    with monkeypatch.context() as clean:
        clean.setattr(books, "FIRST", {})
        try:
            assert check("双", *items[:2])["ready"]
            assert not check("双", items[0], items[0])["ready"]
            assert not check("双", items[0], a)["ready"]
        finally:
            (root / "pair.json").write_bytes(pair)
    sources = books.reviewed(root, "库", subject)
    assert len(sources) == 3
    combined = books.reviewed(root, "全", subject)
    assert len(combined) == 5 and all(
        s.reader.package is combined[0].reader.package for s in combined
    )
    questions = {"相遇": Need("旅人初至", "来到", "山下")}
    for sample in (sources[:1], combined):
        hits = search(sample, questions, encoder=Local, reranker=Local)
        by_version = {source.selection.grant.catalog: source for source in sample}
        assert len(by_version) == len(sample)
        matches = hits["actions"]["相遇"]
        assert {hit["version"] for hit in matches} == set(by_version)
        for hit in matches:
            assert reread(by_version[hit["version"]], hit).quote
    with pytest.raises(RightsError):
        books.reviewed(root, "库", "其他主体")
    register.write_bytes(encode(reviews | {"月色": reviews["月色"] | {"volumes": 3}}))
    with pytest.raises(RightsError):
        books.reviewed(root, "全", subject)
    register.write_bytes(encode(reviews))
    ledger.revoke(items[0].grant)
    with pytest.raises(RightsError, match="study_revoked"):
        books.reviewed(root, "全", subject)
    assert len(books.reviewed(root, "双", subject)) == 2
    assert (root / "pair.json").read_bytes() == pair


def test_case_C02_new_selection_requires_current_edition_and_local_grant(tmp_path):
    root = tmp_path.resolve()
    doc, files = synthetic_edition()
    raw = b"".join(files.values())
    prepared = ingest(
        doc, files, lambda owner: LocalMaterialStore(root / "pack", owner, external=True), permit
    )
    source = asdict(doc)
    del source["total"], source["chapters"]
    args = dict(
        root=root, signature=sha256(raw).hexdigest(), volume_sizes=(2, 2), check=permit, **source
    )
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        prepare_first(raw, **args)
    register = root / "reviewed-library.json"
    register.write_bytes(
        encode(
            {
                doc.work_id: dict(
                    source_id=doc.source_id,
                    author=doc.author,
                    volumes=2,
                    manifest=fingerprint(asdict(doc)),
                    catalog=prepared.version,
                )
            }
        )
    )
    assert prepare_first(raw, **args) == prepared
    now = datetime.now(UTC)
    (bounds,) = prepared.sections
    grant = Grant(
        "新资料",
        1,
        prepared.version,
        "甲",
        annotation_book(prepared),
        "summary",
        now - timedelta(minutes=1),
        now + timedelta(hours=1),
        doc.evidence,
        tuple(Rule(a, bounds) for a in (Action.READ, Action.PARSE, Action.RETAIN)),
    )
    pair = ((prepared, Selection(grant, bounds)),)
    with pytest.raises(RightsError):
        select_first(root, "库", "甲", pair)
    assert not (root / "library.json").exists()
    LocalLedger(root / "rights").issue(grant)
    (local,) = select_first(root, "库", "甲", pair)
    assert reopen_first(local, doc, prepared.pin, check=permit) == prepared
    with pytest.raises(RightsError, match="study_local_only"):
        books.reviewed(root, "库", "甲")
    with pytest.raises(FileExistsError):
        select_first(root, "库", "甲", pair)
