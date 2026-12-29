"""C04. Approved samples, PG simple + pgvector, and a real local CPU encoder."""

from dataclasses import replace
from functools import partial

import pytest
from test_library_evidence import FIND, PARSE, labeled, publish_sample
from test_library_rights import NOW, PROJECT, SUBJECT

from novel.core.rights import Action, RightsError, Window

pytestmark = pytest.mark.offline


@pytest.fixture(scope="module")
def api():
    from novel.library import index

    return index


@pytest.fixture(scope="module")
def encoded(api, tmp_path_factory):
    from novel.library.evidence import Evidence
    from ops.encoder import Encoder
    from ops.library import database, sandbox

    path = tmp_path_factory.mktemp("index")
    with (
        Encoder() as encoder,
        sandbox(SUBJECT, PROJECT, lambda: NOW) as (builder, publisher, library),
    ):
        source, s, lines = publish_sample(path, builder, publisher)
        stage_conn = partial(database, "stage")
        query_conn = partial(database, "query")
        rows = labeled(source.version, lines)
        Evidence(stage_conn, library).write(
            PARSE, s, rows, prepared=source, responsibility=Window(3, 0, 4, len(lines[3]))
        )
        evidence = Evidence(query_conn, library)
        lex = api.Lexicon(("澜", "主簿", "许川", "沈禾", "县衙", "开闸"))
        stage = api.Index(stage_conn, library, encoder, lex)
        query = api.Index(query_conn, library, encoder, lex)
        ref = stage.build(FIND, s, prepared=source, evidence=evidence)
        yield stage, query, ref, s, lines, source, evidence, encoder, publisher, builder


def test_case_C04_same_version_terms_and_direction(api):
    from novel.library.evidence import Event, Name

    lex = api.Lexicon(("澜", "渔市", "渔市口"))
    assert lex.tokens("澜，北风起。渔市口") == ("澜", "北风", "风起", "渔市口")
    assert lex.version == api.Lexicon(("渔市口", "澜", "渔市")).version
    assert lex.version != api.Lexicon(("渔市口", "澜")).version
    names = {
        1: Name(scene=1, person=2, original="沈禾"),
        2: Name(scene=1, person=1, original="许川"),
    }
    event = Event(
        scene=1, actor=1, target="许川", target_name=2, choice="交给许川账簿", result="许川收下"
    )
    text = api.event_text(event, names)
    assert "沈禾" not in text and "许川" not in text
    assert text.index("角色2") < text.index("角色1")
    reverse = event.model_copy(update={"actor": 2, "target_name": 1, "target": "沈禾"})
    assert text != api.event_text(reverse, names) and "未明" not in text


def test_case_C04_original_phrase_and_unannotated_semantic(encoded):
    _, query, ref, s, lines, *_ = encoded
    hits = query.keyword(FIND, s, ref, "主簿")
    assert {h.number for h in hits} == {2, 5}
    assert all(
        h.citation.quote == lines[h.number - 1] and h.version == s.grant.catalog and h.score > 0
        for h in hits
    )
    assert [
        h.number for h in query.keyword(FIND, s, ref, "主簿", phrase="主簿在檐下", limit=1)
    ] == [5]
    assert not query.keyword(FIND, s, ref, "主簿", phrase="主簿从桥上走过")
    (match,) = query.semantic(FIND, s, ref, "小孩在河边玩耍，回家做饭前意外发现一张债据。", limit=1)
    assert match.number == 6 and match.kind == "original" and match.scenes == ()
    assert match.bounds == Window(6, 0, 6, len(lines[5])) and match.citation.quote == lines[5]


def test_case_C04_verified_channels_co_presence_and_cutoff(encoded):
    _, query, ref, s, lines, *_ = encoded
    records = query.ordered(FIND, s, ref)
    assert [h.number for h in records] == list(range(1, 7))
    (hit,) = query.ordered(FIND, s, ref, scene=1, people=(1, 2))
    assert hit.number == 3 and hit.scenes == (1,) and hit.people == (1, 2)
    assert not query.ordered(FIND, s, ref, scene=2, people=(1, 2))
    early = replace(s, bounds=Window(1, 0, 3, len(lines[2])))
    assert [h.number for h in query.keyword(FIND, early, ref, "主簿")] == [2]
    assert all(h.number <= 3 for h in query.semantic(FIND, early, ref, lines[5]))
    assert not query.semantic(FIND, early, ref, "旧账标记", kind="description")
    for kind, target in (("scene", "河埠"), ("event", "报人名"), ("description", "旧账标记")):
        (hit,) = query.semantic(FIND, s, ref, target, kind=kind, limit=1)
        assert hit.kind == kind and hit.number == 1
        assert hit.reading.selections[0].grant == s.grant


def test_case_C04_pg_generation_dimensions_and_no_version_mixing(encoded):
    from ops.library import database

    stage, query, ref, s, _, source, evidence, encoder, *_ = encoded
    assert stage.build(FIND, s, prepared=source, evidence=evidence) == ref
    assert ref.encoder == encoder.version
    with database("query") as db:
        row = db.execute(
            """SELECT count(*), min(vector_dims(embedding)),max(abs(vector_norm(embedding)-1)),
                 max(tokens) FROM archive.visible_parts WHERE catalog=%s AND stamp=%s AND build=%s""",
            (ref.version, s.grant.fingerprint, ref.build),
        ).fetchone()
        assert row[0] == 10 and row[1] == 1024 and row[2] < 1e-5 and row[3] <= 1024
        assert db.execute(
            "SELECT position('USING gin' in indexdef)>0 FROM pg_indexes WHERE schemaname='archive' AND indexname='index_terms'"
        ).fetchone()[0]
    for bad in (
        replace(ref, encoder="a" * 64),
        replace(ref, lexicon="b" * 64),
        replace(ref, build="c" * 64),
    ):
        with pytest.raises(RightsError):
            query.semantic(FIND, s, bad, "账册")
    with pytest.raises(RightsError):
        query.ordered(replace(FIND, mode=Action.COMPARE), s, ref)


def test_case_C04_scope_and_withdrawal(encoded, tmp_path):
    from ops.library import database

    stage, query, ref, s, _, _, evidence, _, publisher, builder = encoded
    source, other, lines = publish_sample(tmp_path, builder, publisher, index=3)
    with pytest.raises(RightsError):
        query.keyword(FIND, other, ref, "主簿")
    with pytest.raises(RightsError):
        stage.build(FIND, s, prepared=source, evidence=evidence)
    fresh = stage.build(FIND, other, prepared=source, evidence=evidence)
    assert [h.citation.quote for h in query.ordered(FIND, other, fresh)] == lines
    publisher.revoke(other.grant)
    with pytest.raises(RightsError):
        query.semantic(FIND, other, fresh, "土地")
    with database("query") as db:
        for view in ("visible_builds", "visible_parts", "visible_people"):
            assert not db.execute(
                f"SELECT 1 FROM archive.{view} WHERE catalog=%s", (fresh.version,)
            ).fetchone()
    assert query.keyword(FIND, s, ref, "主簿")


def test_case_C04_actual_token_boundary_maps_to_parent_and_scene(api, encoded):
    from novel.library.index.documents import Document, parts

    _, _, _, _, _, source, _, encoder, *_ = encoded
    text = "春。" * 4095
    assert encoder.count((text,)) == (8193,)
    bounds = Window(2, 5, 2, 5 + len(text))
    doc = Document(
        "original", 2, bounds, text, ((1, Window(2, 5, 2, 50)), (2, Window(2, 8000, 2, bounds.end)))
    )
    groups = list(parts(encoder, api.Lexicon(()), [doc], source.edition.catalog.lines))
    assert len(groups) > 1 and "".join(piece for _, piece in groups) == text
    assert groups[0][0][8] == [1] and groups[-1][0][8] == [2]
    cursor = 5
    for i, (key, piece) in enumerate(groups, 1):
        assert key[:5] == ("original", 2, i, 2, 2) and key[5:8] == (cursor, 2, cursor + len(piece))
        assert key[9] == encoder.count([piece])[0] <= 1024
        cursor += len(piece)


def test_case_C04_generation_survives_new_annotation_and_blocks_late_revoke(encoded, tmp_path):
    from novel.library.evidence import Evidence, Name, Quote, Record, Scene
    from ops.library import database

    stage, query, _, _, _, _, evidence, encoder, publisher, builder = encoded
    source, s, lines = publish_sample(tmp_path, builder, publisher, index=4)
    old = stage.build(FIND, s, prepared=source, evidence=evidence)
    body = Window(1, 0, 1, len(lines[0]))
    records = (
        Record(
            1,
            Scene(narrator="外部", participants=("老陈",), occasion="车厢"),
            (Quote(source.version, 1, lines[0]),),
            True,
        ),
        Record(
            1, Name(scene=1, person=1, original="老陈"), (Quote(source.version, 1, "老陈"),), True
        ),
    )
    Evidence(partial(database, "stage"), stage.library).write(
        PARSE, s, records, prepared=source, responsibility=body
    )
    fresh = stage.build(FIND, s, prepared=source, evidence=evidence)
    assert old.build != fresh.build
    assert not query.ordered(FIND, s, old, scene=1)
    assert not query.ordered(FIND, s, old, people=(1,))
    earlier = query.ordered(FIND, s, old)
    newer = query.ordered(FIND, s, fresh)
    assert [x.citation for x in earlier] == [x.citation for x in newer] and len(newer) == 6
    assert newer[0].people == (1,) and newer[0].scenes == (1,)
    assert not query.semantic(FIND, s, fresh, "维修", kind="event")
    local = replace(FIND, mode=Action.COMPARE)
    with pytest.raises(RightsError):
        query.keyword(local, s, fresh, "维修")

    # Both generations must coexist until withdrawal. Managed revocation then removes
    # the two generations as well as blocking the in-flight third generation.
    def builds():
        with database("stage") as db:
            return {
                r[0]
                for r in db.execute(
                    "SELECT build FROM archive.index_builds WHERE catalog=%s", (source.version,)
                )
            }

    assert builds() == {old.build, fresh.build}

    class Withdraw:
        version = encoder.version
        split = encoder.split

        def encode(self, texts):
            vectors = encoder.encode(texts)
            publisher.revoke(s.grant)
            return vectors

    with pytest.raises(RightsError):
        api_stage = type(stage)(
            partial(database, "stage"), stage.library, Withdraw(), stage.lexicon
        )
        api_stage.build(local, s, prepared=source, evidence=evidence)
    assert builds() == set()
    for ref in (old, fresh):
        with pytest.raises(RightsError):
            query.ordered(FIND, s, ref)
