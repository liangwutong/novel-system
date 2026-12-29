"""C01. Only synthetic fixtures and the isolated local service are used."""

import hashlib
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from novel.core.material import Domain, Kind, Source, Stored, TextVersion
from novel.core.rights import Action as A
from novel.core.rights import Catalog, Grant, Receiver, RightsError, Rule, Use, Window
from novel.core.rights.policy import fingerprint

pytestmark = pytest.mark.offline
NOW = datetime(2026, 12, 15, tzinfo=UTC)
SUBJECT = "独立测试主体"
PROJECT = "独立测试项目"
PURPOSE = "选段"
PEN = Receiver("W04", "写作端", "cn", 300, True, False)
AUDIT = Receiver("W01", "核验端", "cn", 3600, False, True)
JOINT = Receiver("L07", "核验端", "cn", 3600, False, True)
TAG = Receiver("L01", "标注端", "cn", 300, True, False)
SHOW = Use(SUBJECT, PROJECT, PURPOSE, A.EXAMPLE, PEN, AUDIT)
COMPARE = Use(SUBJECT, PROJECT, PURPOSE, A.COMPARE, JOINT)
MID = Window(3, 1, 4, 6)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def sample(batch, index):
    from novel.library.rights import Edition

    books = json.loads((Path(__file__).parent / "fixtures/C01/books.json").read_text())
    work = tuple(books)[max(0, index - 2)]
    lines = list(books[work])
    if index == 1:
        lines[3] = lines[3].replace("天一亮", "天刚蒙蒙亮")
    source = Source(Domain.EXTERNAL, batch + "-edition" + str(index), 1, 1 + int(index == 1))
    text = "\n".join(lines).encode()
    original = b"\xef\xbb\xbf" + text

    def ref(kind, data):
        return Stored(source, kind, kind.value + "/" + sha(data), sha(data), len(data))

    version = TextVersion.from_stored(ref(Kind.ORIGINAL, original), ref(Kind.TEXT, text), text)
    catalog = Catalog.build(
        work,
        batch + "-source" + str(index),
        source.revision,
        version,
        tuple((i // 3 + 1, i + 1, 1) for i in range(6)),
    )
    edition = Edition(batch, work, "自拟授权人", "联系本地资料管理员撤权", catalog)
    whole = Window(1, 0, 6, len(lines[-1]))
    rules = [Rule(a, whole) for a in (A.READ, A.RETAIN, A.PARSE, A.EMBED, A.SEARCH, A.COMPARE)]
    for role, actions in (
        (TAG, [A.ANNOTATE]),
        (JOINT, [A.COMPARE, A.JOINT]),
        (PEN, [A.DISPLAY]),
        (AUDIT, [A.JOINT]),
    ):
        if index == 2 and role in (PEN, AUDIT) or index == 1 and role == AUDIT:
            continue
        rules.extend(Rule(a, MID, role) for a in (*actions, A.SEND, A.RETAIN))
    grant = Grant(
        batch + str(index),
        1,
        catalog.fingerprint,
        SUBJECT,
        PROJECT,
        PURPOSE,
        NOW,
        NOW + timedelta(days=2),
        fingerprint([batch, index]),
        tuple(rules),
    )
    return edition, grant, original, text


@pytest.fixture(scope="module")
def stores():
    from ops.library import sandbox

    with sandbox(SUBJECT, PROJECT, lambda: NOW) as adapters:
        yield adapters


@pytest.fixture(scope="module")
def versions(stores):
    build, publish, library = stores
    batch = uuid.uuid4().hex
    works = [sample(batch, i) for i in range(5)]
    for edition, grant, original, text in works:
        build.stage(edition)
        with pytest.raises(RightsError):
            library.resolve(grant.catalog, grant.name, 1, COMPARE, MID)
        publish.approve(edition, grant, original, text)
    return works


def resolve(library, g, use=COMPARE, bounds=MID):
    return library.resolve(g.catalog, g.name, g.revision, use, bounds)


def test_case_C01_three_works_five_editions(stores, versions):
    _, publish, library = stores
    assert len({e.catalog.work_id for e, *_ in versions}) == 3
    assert len({e.catalog.text.sha256 for e, *_ in versions}) == 4
    assert len({g.catalog for _, g, *_ in versions}) == 5
    for edition, grant, _original, text in versions:
        assert [line.volume for line in edition.catalog.lines] == [1, 1, 1, 2, 2, 2]
        receipt = resolve(library, grant)
        assert receipt.edition == edition and receipt.selection.grant.evidence == grant.evidence
        assert receipt.selection.bounds == MID and receipt.selection.grant.revision == 1
        reading = library.prepare(COMPARE, (receipt.selection,))
        lines = text.decode().splitlines()
        assert reading.citations[0].quote == lines[2][1:] + "\n" + lines[3][:6]
        assert library.recheck(reading, reading.fingerprint, COMPARE) == reading
    publish.approve(*versions[0])


def test_case_C01_same_text_no_authority_substitution(stores, versions):
    library = stores[2]
    original, missing_reviewer, compare_only = [entry[1] for entry in versions[:3]]
    resolve(library, original, SHOW)
    for g in (missing_reviewer, compare_only):
        resolve(library, g, COMPARE)
        with pytest.raises(RightsError):
            resolve(library, g, SHOW)
    with pytest.raises(RightsError):
        library.resolve(compare_only.catalog, original.name, 1, SHOW, MID)
    forged = replace(
        resolve(library, original, SHOW).selection,
        grant=replace(original, catalog=compare_only.catalog),
    )
    with pytest.raises(RightsError):
        library.prepare(SHOW, (forged,))
    with pytest.raises(RightsError):
        resolve(library, replace(original, revision=2))


def test_case_C01_endpoint_subject_and_range(stores, versions):
    library = stores[2]
    g = versions[3][1]
    for mode in (A.PARSE, A.EMBED, A.RETAIN, A.SEARCH):
        resolve(library, g, Use(SUBJECT, PROJECT, PURPOSE, mode))
    resolve(library, g, Use(SUBJECT, PROJECT, PURPOSE, A.ANNOTATE, TAG))
    for changed in (
        replace(SHOW, subject="他人"),
        replace(SHOW, project="其他项目"),
        replace(SHOW, receiver=replace(PEN, region="us")),
        replace(SHOW, receiver=replace(PEN, cache=False)),
        replace(SHOW, reviewer=replace(AUDIT, retention_seconds=7200)),
    ):
        with pytest.raises(RightsError):
            resolve(library, g, changed)
    with pytest.raises(RightsError):
        resolve(library, g, SHOW, Window(3, 0, 4, 6))


def test_case_C01_revoke_replay_and_cross_version(stores):
    build, publish, library = stores
    e, g, raw, text = sample(uuid.uuid4().hex, 0)
    build.stage(e)
    with pytest.raises(RightsError):
        publish.approve(e, g, raw + b"!", text)
    with pytest.raises(RightsError):
        publish.approve(
            e, replace(g, rules=tuple(r for r in g.rules if r.action != A.RETAIN)), raw, text
        )
    with pytest.raises(RightsError):
        publish.approve(e, replace(g, until=NOW, start=NOW - timedelta(days=1)), raw, text)
    publish.approve(e, g, raw, text)
    original = resolve(library, g, SHOW)
    read = library.prepare(SHOW, (original.selection,))
    assert publish.revoke(g) == (read.fingerprint,)
    with pytest.raises(RightsError):
        library.recheck(read, read.fingerprint, SHOW)
    with pytest.raises(RightsError):
        publish.approve(e, g, raw, text)
    with pytest.raises(RightsError):
        resolve(library, g)


def test_case_C01_bound_u12_reader_survives_subset_without_scope_swap(stores, versions):
    from novel.core.rights import Reader

    library = stores[2]
    a, b = (resolve(library, versions[i][1], SHOW).selection for i in (0, 4))
    reader = library.reader(SHOW, (a, b))
    assert type(reader) is Reader
    both = reader.prepare(SHOW, (a, b))
    subset = reader.prepare(SHOW, (a,))
    assert reader.recheck(subset, subset.fingerprint, SHOW) == subset
    assert both.citations[0] == subset.citations[0]
    with pytest.raises(RightsError):
        reader.package.read(a.grant.catalog, Window(3, 0, 4, 6))
    with pytest.raises(RightsError):
        reader.prepare(SHOW, (replace(a, bounds=Window(3, 2, 4, 5)),))


def test_case_C01_role_separation(stores):
    from contextlib import closing

    import psycopg
    from botocore.exceptions import ClientError

    from ops.library import BUCKET, client, database

    for role, sql in (
        ("stage", "SELECT * FROM archive.permits LIMIT 1"),
        ("query", "UPDATE archive.permits SET status='active' WHERE false"),
        ("query", "SELECT * FROM archive.staged LIMIT 1"),
        ("publish", "INSERT INTO archive.staged SELECT * FROM archive.staged WHERE false"),
    ):
        with database(role) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(sql)
    with closing(client("query")) as s3, pytest.raises(ClientError) as error:
        s3.put_object(Bucket=BUCKET, Key="denied", Body=b"denied")
    assert error.value.response["Error"]["Code"] == "AccessDenied"


def test_case_C01_upload_interruption_recovery_and_withdrawal(stores, monkeypatch):
    from botocore.exceptions import ReadTimeoutError

    build, publish, library = stores
    e, g, raw, text = sample(uuid.uuid4().hex, 0)
    build.stage(e)
    assert build.stage(e) == g.catalog
    with pytest.raises(RightsError):
        build.stage(replace(e, holder="未核实的其他授权方"))
    with monkeypatch.context() as patch:
        old = publish._s3.put_object

        def uncertain(**kwargs):
            old(**kwargs)
            raise ReadTimeoutError(endpoint_url="synthetic")

        patch.setattr(publish._s3, "put_object", uncertain)
        with pytest.raises(RightsError):
            publish.approve(e, g, raw, text)
        with pytest.raises(RightsError):
            resolve(library, g)
    publish.approve(e, g, raw, text)
    selection = resolve(library, g).selection
    with monkeypatch.context() as patch:
        old_read = library._s3.get_object
        count = 0

        def withdrawing(**kwargs):
            nonlocal count
            response = old_read(**kwargs)
            count += 1
            if count == 2:
                publish.revoke(g)
            return response

        patch.setattr(library._s3, "get_object", withdrawing)
        with pytest.raises(RightsError):
            library.prepare(COMPARE, (selection,))
        assert count == 2
    assert publish.revoke(g) == ()
    renewed = replace(g, revision=2)
    publish.approve(e, renewed, raw, text)
    assert resolve(library, renewed).selection.grant.revision == 2
    with pytest.raises(RightsError):
        library.prepare(COMPARE, (selection,))


def test_case_C01_expiry_before_upload_and_partial_clean(stores, monkeypatch):
    from botocore.exceptions import ReadTimeoutError

    build, publish, library = stores
    e, g, raw, text = sample(uuid.uuid4().hex, 3)
    build.stage(e)
    with monkeypatch.context() as patch:
        times = iter((NOW, g.until))
        patch.setattr(publish, "_now", lambda: next(times, g.until))
        patch.setattr(publish._s3, "put_object", lambda **kw: pytest.fail("expired before upload"))
        with pytest.raises(RightsError, match="not_current"):
            publish.approve(e, g, raw, text)
    publish.approve(e, g, raw, text)
    resolved = resolve(library, g)
    new = replace(g, revision=2)
    with monkeypatch.context() as patch:

        def missing_receipt(**kwargs):
            raise ReadTimeoutError(endpoint_url="synthetic")

        patch.setattr(publish._s3, "head_object", missing_receipt)
        with pytest.raises(RightsError):
            publish.revoke(g)
        with pytest.raises(RightsError):
            library.prepare(COMPARE, (resolved.selection,))
        with pytest.raises(RightsError):
            publish.approve(e, new, raw, text)
    assert publish.revoke(g) == ()
    publish.approve(e, new, raw, text)
    assert resolve(library, new).selection.grant.revision == 2
