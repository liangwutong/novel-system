"""C03. Self-authored passages, signed library coordinates and real PG constraints."""

import uuid
from dataclasses import replace
from functools import partial

import pytest
from test_library_rights import NOW, PROJECT, PURPOSE, SUBJECT, sample

from novel.core.rights import Action, RightsError, Selection, Use, Window

pytestmark = pytest.mark.offline
PARSE = Use(SUBJECT, PROJECT, PURPOSE, Action.PARSE)
FIND = replace(PARSE, mode=Action.SEARCH)


def publish_sample(tmp_path, builder, publisher, index=0):
    """Rebuild a C01 self-authored sample via C02, never by staging a naked catalog."""
    from hashlib import sha256

    from novel.library.ingest import Chapter, Manifest, ingest
    from novel.storage.material import LocalMaterialStore

    edition, grant, _, text = sample(uuid.uuid4().hex, index)
    catalog = edition.catalog
    lines = text.decode().splitlines()
    files = {str(i): value.encode() for i, value in enumerate(lines, 1)}
    chapters = tuple(
        Chapter(i, str(i), sha256(files[str(i)]).hexdigest(), f"第{i}章", line.volume)
        for i, line in enumerate(catalog.lines, 1)
    )
    doc = Manifest(
        catalog.work_id,
        catalog.source_id,
        catalog.revision,
        edition.group,
        edition.batch,
        edition.holder,
        edition.withdrawal,
        grant.evidence,
        True,
        len(chapters),
        chapters,
    )
    prepared = ingest(
        doc,
        files,
        lambda key: LocalMaterialStore(tmp_path / "pack", key, external=True),
        lambda *_: grant.evidence,
    )
    grant = replace(grant, catalog=prepared.version)
    prepared.publish(builder, publisher, grant)
    return prepared, Selection(grant, prepared.sections[0]), lines


@pytest.fixture
def book(tmp_path):
    from novel.library.evidence import Evidence
    from ops.library import database, sandbox

    with sandbox(SUBJECT, PROJECT, lambda: NOW) as (builder, publisher, library):
        prepared, selection, lines = publish_sample(tmp_path, builder, publisher)
        stage = Evidence(partial(database, "stage"), library)
        query = Evidence(partial(database, "query"), library)
        yield stage, query, selection, lines, publisher, prepared


def labeled(version, lines):
    from novel.library.evidence import (
        Awareness,
        Description,
        Disclosure,
        Event,
        Link,
        Member,
        Name,
        Process,
        Quote,
        Record,
        Scene,
    )

    def mark(n, data, p, text=None, *, verified=True):
        return Record(n, data, (Quote(version, p, text or lines[p - 1]),), verified)

    return (
        mark(1, Scene(narrator="沈禾", participants=("许川", "她"), occasion="河埠"), 3),
        mark(2, Scene(narrator="沈禾", participants=("许川", "她"), occasion="县衙"), 4),
        mark(1, Name(scene=1, person=1, original="许川"), 3, "许川隔墙"),
        mark(2, Name(scene=1, person=2, original="她"), 3, "她翻到"),
        mark(
            1,
            Event(scene=1, actor=1, target="墙内人", choice="报人名", result="翻账"),
            3,
            "许川隔墙报了三户人名，她翻到旧账最后一页",
        ),
        mark(1, Process(question="三处朱圈是什么意思？"), 3, "三处都有朱圈。"),
        mark(2, Process(question="许川在找谁？"), 3, "许川隔墙报了三户人名"),
        mark(1, Member(process=1, position=1, scene=1, event=1), 3),
        mark(2, Member(process=2, position=1, scene=1), 3),
        mark(3, Member(process=1, position=2, scene=2, when="当年", result="三户替还"), 4),
        mark(1, Link(left=3, right=1, relation="before"), 4, "当年替全村还过钱"),
        mark(2, Link(left=1, right=3, relation="echo"), 4, "三家人", verified=False),
        mark(1, Disclosure(member=1, claim="疑为欠钱", scope="推测"), 3, "三处都有朱圈。"),
        mark(
            2,
            Disclosure(member=3, claim="替全村还钱", scope="反证", previous=1),
            4,
            "朱圈记的是当年替全村还过钱的人",
        ),
        mark(
            1,
            Awareness(
                member=3,
                person=2,
                claim="并非欠钱",
                source="现场",
                layer=0,
                basis="亲历",
                when="天亮",
                attitude="明白",
            ),
            4,
            "她这才知道，朱圈记的是当年替全村还过钱的人。",
        ),
        mark(
            1,
            Description(
                target="process",
                object_id=1,
                search="旧账标记另有含义",
                voice="回看",
                revision="自拟1",
            ),
            4,
        ),
    )


def test_case_C03_reverse_lookup_history_and_authority(book):
    from ops.library import database

    stage, query, s, lines, publisher, prepared = book
    data = labeled(s.grant.catalog, lines)
    area = Window(3, 0, 4, len(lines[3]))
    stage.write(PARSE, s, data, prepared=prepared, responsibility=area)
    for condition in (dict(paragraph=3), dict(scene=1), dict(event=1), dict(process=1)):
        members = query.read(FIND, s, kind="member", **condition)
        expected = [1, 3] if "process" in condition else [1] if "event" in condition else [1, 2]
        assert [m.number for m in members] == expected
        assert members[0].quotes[0].text == lines[2]
    before = replace(s, bounds=Window(1, 0, 3, len(lines[2])))
    first = query.read(FIND, before)
    assert {r.data.claim for r in first if r.kind == "disclosure"} == {"疑为欠钱"}
    assert not {r.kind for r in first} & {"link", "awareness", "description"}
    partial_view = replace(s, bounds=Window(1, 0, 4, lines[3].index("朱圈")))
    assert not query.read(FIND, partial_view, kind="awareness")
    assert not query.read(FIND, partial_view, kind="disclosure", number=2)
    assert not query.read(FIND, s, kind="awareness", person=1)
    assert query.read(FIND, s, kind="awareness", person=2)[0].data.when == "天亮"
    assert query.read(FIND, s, kind="disclosure", number=2)[0].data.previous == 1
    verified = query.read(FIND, s, kind="link", verified=True)
    assert [a.number for a in verified] == [1]
    assert verified[0].data.left == 3 and verified[0].data.right == 1
    for member in (3, 1):
        original = query.read(FIND, s, kind="member", number=member)[0]
        assert original.quotes[0].text == lines[3 if member == 3 else 2]
    assert query.read(FIND, s, kind="event", verified=True)[0].data.actor == 1
    with pytest.raises(RightsError):
        query.read(replace(FIND, project="错书"), s)
    publisher.revoke(s.grant)
    with database("query") as db:
        for table in ("visible_evidence", "visible_passages", "visible_dependencies"):
            assert not db.execute(
                f"SELECT 1 FROM archive.{table} WHERE catalog=%s", (s.grant.catalog,)
            ).fetchone()
    with pytest.raises(RightsError):
        query.read(FIND, s)


def test_case_C03_wrong_version_bad_quote_and_batch_failure(book):
    from novel.library.evidence import Quote

    stage, query, s, lines, _, prepared = book
    data = labeled(s.grant.catalog, lines)
    area = Window(3, 0, 4, len(lines[3]))
    with pytest.raises(RightsError, match="wrong_edition"):
        stage.write(PARSE, s, data, prepared=None, responsibility=area)
    for bad in (
        Quote("0" * 64, 4, lines[3]),
        Quote(s.grant.catalog, 4, "不存在"),
        Quote(s.grant.catalog, 4, "人"),
    ):
        with pytest.raises(RightsError):
            stage.write(
                PARSE,
                s,
                (*data[:-1], replace(data[-1], quotes=(bad,))),
                prepared=prepared,
                responsibility=area,
            )
    with pytest.raises(RightsError):
        invalid = data[-1].data.model_copy(update={"object_id": 999})
        stage.write(
            PARSE,
            s,
            (*data[:-1], replace(data[-1], data=invalid)),
            prepared=prepared,
            responsibility=area,
        )
    assert query.read(FIND, s) == ()


def test_case_C03_transactions_history_edges_and_rollback(book, monkeypatch):
    import psycopg

    from novel.library.evidence import Record, Relation
    from ops.library import database

    stage, query, s, lines, _, prepared = book
    data = labeled(s.grant.catalog, lines)
    area = Window(3, 0, 4, len(lines[3]))
    live = stage._library.resolve
    attempts = []

    def deny_last(catalog, name, revision, use, bounds):
        if use.mode == Action.RETAIN:
            attempts.append(use.mode)
            if len(attempts) == 2:
                raise RightsError("not_current")
        return live(catalog, name, revision, use, bounds)

    with monkeypatch.context() as guard:
        guard.setattr(stage._library, "resolve", deny_last)
        with pytest.raises(RightsError, match="not_current"):
            stage.write(PARSE, s, data, prepared=prepared, responsibility=area)
    with database("stage") as db:
        for table in ("evidence", "passages", "dependencies"):
            assert not db.execute(
                f"SELECT 1 FROM archive.{table} WHERE catalog=%s", (s.grant.catalog,)
            ).fetchone()
    assert stage.write(PARSE, s, data, prepared=prepared, responsibility=area) == stage.write(
        PARSE, s, data, prepared=prepared, responsibility=area
    )
    with database("query") as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("SELECT 1 FROM archive.evidence")
    with database("stage") as db, pytest.raises(psycopg.errors.ForeignKeyViolation):
        db.execute(
            """INSERT INTO archive.dependencies VALUES(%s,%s,'member',2,'event','event',99)""",
            (s.grant.catalog, s.grant.fingerprint),
        )
    assert len(query.read(FIND, s, kind="link", verified=False, member=1)) == 2
    relation = Record(
        1,
        Relation(sender=1, recipient=2, before=None, after="报出三户", scope="隔墙"),
        data[7].quotes,
        True,
    )
    stage.write(PARSE, s, (relation,), prepared=prepared)
    rows = query.read(FIND, s, kind="relation", name=2)
    assert [(r.data.sender, r.data.recipient) for r in rows] == [(1, 2)]
    overlap = replace(data[0], number=3)
    with pytest.raises(RightsError, match="scene_overlap"):
        stage.write(
            PARSE, s, (overlap,), prepared=prepared, responsibility=Window(3, 0, 3, len(lines[2]))
        )
    with pytest.raises(RightsError, match="time_cycle"):
        change = data[10].data.model_copy(update={"left": 1, "right": 3})
        stage.write(PARSE, s, (replace(data[10], number=3, data=change),), prepared=prepared)
    with pytest.raises(RightsError, match="invalid_link"):
        stage.write(PARSE, s, (replace(data[10], number=3),), prepared=prepared)
    with pytest.raises(RightsError, match="narrative_order"):
        change = data[9].data.model_copy(update={"position": 4})
        stage.write(PARSE, s, (replace(data[9], number=4, data=change),), prepared=prepared)
    with pytest.raises(RightsError):
        stage.write(PARSE, s, (replace(data[0], number=5),), prepared=prepared, responsibility=area)
    assert [m.number for m in query.read(FIND, s, kind="member", process=1)] == [1, 3]


def test_case_C03_c02_cross_chapter_exact_offsets_and_body(tmp_path):
    from datetime import timedelta
    from hashlib import sha256

    from novel.core.rights import Grant, Rule
    from novel.library.evidence import Evidence, Quote, Record, Scene
    from novel.library.ingest import Chapter, Manifest, ingest
    from novel.storage.material import LocalMaterialStore
    from ops.library import database, sandbox

    code = uuid.uuid4().hex
    proof = sha256(code.encode()).hexdigest()
    files = {"a": "雨🙂还没停。".encode(), "b": "他答，应当等。征船的人到了。\r\n附言".encode()}
    chapters = tuple(
        Chapter(i, k, sha256(content).hexdigest(), k, marks=() if i == 1 else ((2, "note"),))
        for i, (k, content) in enumerate(files.items(), 1)
    )
    doc = Manifest("雨", code, 1, "甲", code, "自拟", "按登记撤回", proof, True, 2, chapters)
    book = ingest(
        doc,
        files,
        lambda key: LocalMaterialStore(tmp_path / "original", key, external=True),
        lambda *_: proof,
    )
    scope = book.sections[0]
    grant = Grant(
        code,
        1,
        book.version,
        SUBJECT,
        PROJECT,
        PURPOSE,
        NOW,
        NOW + timedelta(days=1),
        proof,
        tuple(Rule(a, scope) for a in (Action.READ, Action.PARSE, Action.RETAIN, Action.SEARCH)),
    )
    with sandbox(SUBJECT, PROJECT, lambda: NOW) as (builder, publisher, library):
        book.publish(builder, publisher, grant)
        stage = Evidence(partial(database, "stage"), library)
        query = Evidence(partial(database, "query"), library)
        selection = Selection(grant, scope)
        area = Window(1, 1, 2, len("他答，应当等。"))
        visible = Window(1, 0, 2, len("他答，应当等。征船的人到了。"))
        crossing = Record(
            1,
            Scene(
                narrator="旁白",
                participants=("他",),
                occasion="等船",
                readable=visible,
                response="应当等。",
            ),
            (Quote(book.version, 1, "🙂还没停。"), Quote(book.version, 2, "他答，应当等。")),
            True,
        )
        stage.write(PARSE, selection, (crossing,), responsibility=area, prepared=book)
        rows = query.read(FIND, replace(selection, bounds=area), kind="scene")
        assert rows[0].data.readable is None
        assert query.read(FIND, selection, kind="scene")[0].data.readable == visible
        assert [(q.paragraph, q.start, q.end, q.text) for q in rows[0].quotes] == [
            (1, 1, 6, "🙂还没停。"),
            (2, 0, 7, "他答，应当等。"),
        ]
        assert not query.read(FIND, replace(selection, bounds=Window(1, 1, 2, 6)), kind="scene")
        bad = replace(crossing, number=2, quotes=(Quote(book.version, 3, "附言"),))
        with pytest.raises(RightsError, match="non_body"):
            stage.write(PARSE, selection, (bad,), responsibility=Window(3, 0, 3, 2), prepared=book)
