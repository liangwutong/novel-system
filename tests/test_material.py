"""U03 · Exercise both sides of material hand-offs without the database."""

import hashlib
import json
from dataclasses import FrozenInstanceError, replace

import pytest

from novel.core.material import (
    AliasTable,
    Domain,
    Kind,
    MaterialError,
    RecordRef,
    Request,
    Response,
    Source,
    Span,
    Status,
    Stored,
    TextVersion,
    Versions,
)

pytestmark = pytest.mark.offline
SOURCE = Source(Domain.FINAL, "书_1", 1, 3)
VECTOR = Versions("书_1", "快照1", 1, 2, 3, 4, 5, 6, 7)
EXAMPLE = "😀开场。取书。甲去。取书。乙留。\r\n甲归来。\n\n书已旧。"


def stored(source, kind, data):
    digest = hashlib.sha256(data).hexdigest()
    return Stored(source, kind, f"{kind.value}/{digest}", digest, len(data))


def extract(source=SOURCE, body=EXAMPLE, raw=b"archive"):
    return TextVersion.from_stored(
        stored(source, Kind.ORIGINAL, raw),
        stored(source, Kind.TEXT, body.encode()),
        body.encode(),
    )


@pytest.mark.parametrize(
    "updates",
    [
        {"local_id": 0},
        {"revision": -1},
        {"revision": True},
        {"domain": "final"},
        {"owner_id": "../book"},
        {"domain": Domain.CANDIDATE},
        {"branch": "A"},
    ],
)
def test_case_U03_source_rejects_invalid_identity(updates):
    with pytest.raises(MaterialError):
        replace(SOURCE, **updates)


def test_case_U03_scope_and_evidence():
    SOURCE.check_scope("书_1", final_evidence=True)
    candidate = Source(Domain.CANDIDATE, "书_1", 2, 0, "甲案")
    candidate.check_scope("书_1", branch="甲案")
    for wrong in ("乙案", None):
        with pytest.raises(MaterialError):
            candidate.check_scope("书_1", branch=wrong)
    for source in (
        candidate,
        replace(SOURCE, domain=Domain.COMMISSION),
        replace(SOURCE, domain=Domain.EXTERNAL),
        replace(SOURCE, owner_id="书_2"),
    ):
        with pytest.raises(MaterialError):
            source.check_scope("书_1", branch="甲案", final_evidence=True)


@pytest.mark.parametrize("address", ["", "/file", "../file", "a/../b", "x//y", "a\\x", "b\x00"])
def test_case_U03_controlled_address(address):
    with pytest.raises(MaterialError):
        replace(stored(SOURCE, Kind.TEXT, b""), address=address)


def test_case_U03_location_and_ambiguity():
    version = extract()
    both = version.locate(1, "取书。")
    assert both.status is Status.AMBIGUOUS
    assert [c.spans for c in both.candidates] == [(Span(1, 4, 7),), (Span(1, 10, 13),)]
    with pytest.raises(MaterialError):
        both.unique()
    selected = version.locate(1, "取书。", before="甲去。", after="乙留。")
    assert selected.status is Status.OK
    assert selected.unique() == both.candidates[1]
    assert version.locate(1, "取书。", before="不存在。").status is Status.EMPTY
    assert version.locate(1, "取書。").status is Status.EMPTY
    assert extract(body="甲甲甲").locate(1, "甲甲").status is Status.AMBIGUOUS


def test_case_U03_cross_paragraph_and_codepoints():
    version = extract()
    citation = version.locate(1, "乙留。\r\n甲归来。\n\n书已").unique()
    assert citation.spans == (Span(1, 13, 16), Span(2, 0, 4), Span(3, 0, 0), Span(4, 0, 2))
    assert version.verify(citation) == "乙留。\r\n甲归来。\n\n书已"
    assert citation.sha256 == hashlib.sha256(citation.quote.encode()).hexdigest()
    assert version.verify(version.cite((Span(1, 0, 1),))) == "😀"
    assert "甲归来" not in repr(version) + repr(citation)
    for spans in [
        (),
        (Span(1, 1, 100),),
        (Span(1, 0, 1), Span(2, 0, 1)),
        (Span(2, 0, 4), Span(4, 0, 2)),
        (Span(4, 0, 2), Span(2, 0, 1)),
        (Span(3, 0, 0),),
    ]:
        with pytest.raises(MaterialError):
            version.cite(spans)


def test_case_U03_version_and_binary_revalidation():
    version = extract()
    citation = version.locate(2, "甲归来。").unique()
    for other in (
        extract(replace(SOURCE, revision=4)),
        extract(replace(SOURCE, owner_id="书_2")),
        extract(raw=b"new"),
        extract(body=EXAMPLE + "变"),
    ):
        with pytest.raises(MaterialError):
            other.verify(citation)
    with pytest.raises(MaterialError):
        version.verify(replace(citation, quote="被改动"))
    with pytest.raises(MaterialError):
        TextVersion.from_stored(version.original, version.text, b"tampered")
    with pytest.raises(MaterialError):
        TextVersion.from_stored(version.text, version.original, b"archive")
    with pytest.raises(MaterialError):
        TextVersion.from_stored(
            replace(version.original, source=replace(SOURCE, revision=4)),
            version.text,
            EXAMPLE.encode(),
        )


def test_case_U03_aliases_are_visible_call_local_ranges():
    version = extract()
    excerpt = version.cite((Span(1, 10, 16),))
    aliases = AliasTable("调用1", (("段1", excerpt),))
    assert aliases.resolve("调用1", "段1") == excerpt
    visible = aliases.locate("调用1", "段1", version, 1, "取书。")
    assert visible.unique().spans == (Span(1, 10, 13),)
    assert aliases.locate("调用1", "段1", version, 1, "甲去。").status is Status.EMPTY
    assert (
        aliases.locate("调用1", "段1", version, 1, "取书。", before="甲去。").status is Status.EMPTY
    )
    for call, alias in (("调用2", "段1"), ("调用1", "段2")):
        with pytest.raises(MaterialError):
            aliases.resolve(call, alias)
    with pytest.raises(MaterialError):
        AliasTable("调用1", (("段1", excerpt), ("段1", excerpt)))
    with pytest.raises(MaterialError):
        aliases.locate("调用1", "段1", extract(replace(SOURCE, revision=5)), 1, "取书。")


def request(payload):
    return Request("书_1", "运行1", 8, "请求1", VECTOR, payload)


def test_case_U03_snapshot_and_message_roundtrip():
    payload = {"a": 2, "b": ["甲", {"乙": "不公开"}]}
    sent = request(payload)
    original = sent.to_bytes()
    assert Request.from_bytes(original) == sent
    assert request(dict(reversed(list(payload.items())))).to_bytes() == original
    payload["b"][1]["乙"] = "改动"
    assert sent.to_bytes() == original
    assert request(payload).to_bytes() != original
    assert request({"a": 2, "b": [1, 2]}).to_bytes() != request({"a": 2, "b": [2, 1]}).to_bytes()
    assert "不公开" not in repr(sent)
    with pytest.raises(FrozenInstanceError):
        sent.expected.memory = 2
    with pytest.raises(MaterialError):
        replace(VECTOR, memory=True)
    with pytest.raises(MaterialError):
        replace(sent, expected=replace(VECTOR, book_id="书_2"))


@pytest.mark.parametrize(
    ("status", "outputs", "error"),
    [
        (Status.OK, (SOURCE,), None),
        (Status.EMPTY, (), None),
        (Status.AMBIGUOUS, (SOURCE, replace(SOURCE, local_id=2)), None),
        (Status.DENIED, (), "no_access"),
        (Status.UNAVAILABLE, (), "unavailable"),
        (Status.TIMEOUT, (), "deadline"),
        (Status.STALE, (), "revision"),
    ],
)
def test_case_U03_response_roundtrip(status, outputs, error):
    message = Response.for_request(request({}), status, outputs, error)
    result = Response.from_bytes(message.to_bytes())
    assert message == result
    result.check_request(request({}))
    with pytest.raises(MaterialError):
        result.check_request(replace(request({}), request_id="请求2"))
    if status == Status.DENIED:
        assert result.model_notice() == "无可用依据"


def test_case_U03_message_rejections():
    sent = request({})
    for field, value in (
        ("protocol", 2),
        ("protocol", True),
        ("extra", 1),
        ("task_id", "8"),
        ("payload", []),
    ):
        decoded = json.loads(sent.to_bytes())
        decoded[field] = value
        with pytest.raises(MaterialError):
            Request.from_bytes(json.dumps(decoded).encode())
    with pytest.raises(MaterialError):
        Request.from_bytes(sent.to_bytes().replace(b'"payload":{}', b'"payload":{"a":1,"a":2}'))
    with pytest.raises(MaterialError):
        Request.from_bytes(b"{}")
    for status in (Status.DENIED, Status.EMPTY, Status.AMBIGUOUS, Status.STALE):
        with pytest.raises(MaterialError):
            Response.for_request(request({}), status, (SOURCE,), None)
    with pytest.raises(MaterialError):
        Response.for_request(request({}), Status.OK, (replace(SOURCE, owner_id="书_2"),), None)
    with pytest.raises(MaterialError):
        Response.for_request(sent, Status.OK, (SOURCE,), actual=replace(VECTOR, plan=3))


def test_case_U03_revalidate_bytes_and_positions():
    original = stored(SOURCE, Kind.ORIGINAL, b"archive")
    text = stored(SOURCE, Kind.TEXT, EXAMPLE.encode())
    raw = {original: b"archive", text: EXAMPLE.encode()}

    class Reader:
        def read(self, ref: Stored) -> bytes:
            return raw[ref]

    positions = ("page:1", "table:2/cell:C3", "page:3", "page:4")
    version = TextVersion.load(Reader(), original, text, locations=positions)
    assert [p.location for p in version.paragraphs] == list(positions)
    assert version.paragraphs[1].sha256 == hashlib.sha256("甲归来。".encode()).hexdigest()
    assert version.excerpt(1, 13, 2, 2).quote == "乙留。\r\n甲归"
    for coords in [(1, 0, 2, 99), (1, -1, 2, 1), (2, 0, 1, 0), (0, 0, 4, 1)]:
        with pytest.raises(MaterialError):
            version.excerpt(*coords)
    with pytest.raises(MaterialError):
        TextVersion.load(Reader(), original, text, locations=positions[:-1])
    for key in (original, text):
        clean = raw[key]
        raw[key] = b"broken"
        with pytest.raises(MaterialError):
            TextVersion.load(Reader(), original, text)
        raw[key] = clean
    with pytest.raises(MaterialError):
        TextVersion.from_stored(original, stored(SOURCE, Kind.TEXT, b"\xff"), b"\xff")


def test_case_U03_spans_are_reversible():
    # Exhaust all nonblank endpoints, including decomposed text and emoji sequences.
    raw = "e\u0301\r\n👩‍💻\n\n灯\r夜。灯\r"
    version = extract(body=raw)
    for start, ch in enumerate(raw):
        if ch in "\r\n":
            continue
        line = next(p for p in version.paragraphs if p.start <= start < p.end)
        for end in range(start + 1, len(raw) + 1):
            if raw[end - 1] in "\r\n":
                continue
            matches = version.locate(line.number, raw[start:end])
            match = next(c for c in matches.candidates if c.spans[0].start == start - line.start)
            assert version.verify(match) == raw[start:end]


def test_case_U03_pending_and_non_text_result():
    pending = Response.for_request(request({}), Status.PENDING, missing=("chapter_count",))
    assert Response.from_bytes(pending.to_bytes()) == pending
    receipt = RecordRef("书_1", "receipt", 11, 2)
    result = Response.for_request(request({}), Status.OK, (receipt,))
    Response.from_bytes(result.to_bytes()).check_request(request({}))
    with pytest.raises(MaterialError):
        replace(pending, missing=())
    with pytest.raises(MaterialError):
        replace(result, missing=("x",))
    with pytest.raises(MaterialError):
        replace(result, outputs=(replace(SOURCE, domain=Domain.EXTERNAL),))
    with pytest.raises(MaterialError):
        replace(result, outputs=(replace(receipt, book_id="书_2"),))
    candidate = replace(SOURCE, domain=Domain.CANDIDATE, branch="甲")
    sent = replace(request({}), branch="甲")
    draft = Response.for_request(sent, Status.OK, (candidate,))
    draft.check_request(sent)
    with pytest.raises(MaterialError, match="^wrong_branch$"):
        replace(draft, outputs=(replace(candidate, branch="乙"),)).check_request(sent)
    with pytest.raises(MaterialError):
        draft.check_request(replace(request({}), branch="乙"))
    with pytest.raises(MaterialError):
        replace(draft, outputs=(candidate, candidate))


def test_case_U03_replay_and_new_snapshot():
    current = replace(VECTOR, snapshot_id="新快照", memory=4)
    assert not VECTOR.matches(current)
    assert not VECTOR.matches(current, frozenset({"memory"}))
    assert VECTOR.matches(current, frozenset({"commission", "permission"}))
    assert not VECTOR.matches(replace(current, book_id="书_2"), frozenset({"permission"}))
    for wrong in (frozenset(), frozenset({"typo"})):
        with pytest.raises(MaterialError):
            VECTOR.matches(current, wrong)
    Response.for_request(request({}), Status.STALE, actual=current, error="stale").check_request(
        request({})
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "\ud800", {1: "key"}])
def test_case_U03_reject_noncanonical_payload(value):
    with pytest.raises(MaterialError):
        request({"key": value})


def test_case_U03_reject_unrecognized_reply():
    reply = Response.for_request(request({}), Status.OK, (SOURCE,))
    obj = json.loads(reply.to_bytes())
    for bad in ({"status": "not_ok"}, {"actual": {}}, {"error": "secret value"}, {"outputs": {}}):
        with pytest.raises(MaterialError):
            Response.from_bytes(json.dumps(obj | bad).encode())
    obj["outputs"][0]["domain"] = "unknown"
    with pytest.raises(MaterialError):
        Response.from_bytes(json.dumps(obj).encode())


@pytest.mark.parametrize("status", [Status.OK, Status.EMPTY])
def test_case_U03_bind_full_request_even_for_empty_and_record_refs(status):
    req = replace(request({"order": ["甲", "乙"]}), branch="甲案", parent=2)
    outputs = (RecordRef("书_1", "receipt", 1, 1),) if status == Status.OK else ()
    reply = Response.for_request(req, status, outputs)
    parsed = Response.from_bytes(reply.to_bytes())
    assert parsed.request_fingerprint == hashlib.sha256(req.to_bytes()).hexdigest()
    parsed.check_request(Request.from_bytes(req.to_bytes()))
    for change in (
        {"run_id": "运行2"},
        {"task_id": 9},
        {"parent": 3},
        {"branch": "乙案"},
        {"payload": {"order": ["乙", "甲"]}},
    ):
        with pytest.raises(MaterialError, match="^unmatched_request$"):
            parsed.check_request(replace(req, **change))
    obj = json.loads(reply.to_bytes())
    del obj["request_fingerprint"]
    with pytest.raises(MaterialError, match="^wrong_fields$"):
        Response.from_bytes(json.dumps(obj).encode())
    with pytest.raises(MaterialError, match="^invalid_digest$"):
        replace(parsed, request_fingerprint="not_a_digest")
    with pytest.raises(MaterialError, match="^unmatched_request$"):
        replace(parsed, request_fingerprint="0" * 64).check_request(req)


def test_case_U03_rejects_deep_payload_without_recursion_leak():
    nested = "私密内容"
    for _ in range(63):
        nested = [nested]
    boundary = request({"x": nested})
    assert Request.from_bytes(boundary.to_bytes()) == boundary
    for depth in (64, 500, 2000):
        value = "私密内容"
        for _ in range(depth):
            value = [value]
        with pytest.raises(MaterialError, match="^payload_too_deep$"):
            request({"x": value})
        raw = (
            request({})
            .to_bytes()
            .replace(
                b'"payload":{}', b'"payload":{"x":' + b"[" * depth + b"1" + b"]" * depth + b"}"
            )
        )
        with pytest.raises(MaterialError, match="^payload_too_deep$"):
            Request.from_bytes(raw)
    cyclic = {}
    cyclic["self"] = cyclic
    with pytest.raises(MaterialError, match="^payload_too_deep$"):
        request(cyclic)
