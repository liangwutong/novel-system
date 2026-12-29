"""C06. Synthetic geometry, real local receipts and citations. No model calls."""

from dataclasses import replace
from math import sqrt

import pytest

from novel.core.rights import Window
from novel.library.evidence.records import Event, Name
from novel.library.fingerprint import compare
from novel.library.index import Hit, IndexRef, event_text
from tests.test_library_fingerprint import USE
from tests.test_library_fingerprint import fixture as fixture

pytestmark = pytest.mark.offline
VERSION = "a" * 64


@pytest.fixture
def api():
    from novel.library import alignment

    return alignment


def unit(d):
    return (0.0,) * d + (1.0,) + (0.0,) * (1023 - d)


@pytest.fixture
def data(api, fixture):
    local, package = fixture

    def vector(d):
        return api.Vector(VERSION, unit(d))

    def scene(n, doc, v):
        return api.Step(n, n, doc, vector(v), 10 + n, 20)

    def own(lines, coords, chapter=2):
        doc = local("\n".join(lines), chapter)
        return tuple(
            scene(i, doc.excerpt(i, 0, i, len(line)), v)
            for i, (line, v) in enumerate(zip(lines, coords, strict=True), 1)
        )

    def source(lines, coords, rev=1, group="渡口"):
        item, reader, sel, _ = package(*lines, revision=rev)
        ref = IndexRef(
            item.version,
            sel.grant.fingerprint,
            "b" * 64,
            USE.purpose,
            "compare",
            VERSION,
            "c" * 64,
            sel.bounds,
            len(lines),
        )
        readings = tuple(
            reader.prepare(USE, (replace(sel, bounds=Window(i, 0, i, len(line))),))
            for i, line in enumerate(lines, 1)
        )
        steps = tuple(
            scene(i, r.citations[0], v)
            for i, (r, v) in enumerate(zip(readings, coords, strict=True), 1)
        )
        return api.Source(ref, group, steps, readings)

    bg = api.Background(
        "悬疑",
        tuple(
            (vector(0), api.Vector(VERSION, (x, sqrt(1 - x * x)) + (0.0,) * 1022))
            for x in (0.1, 0.5, 0.9)
        ),
    )
    return own, source, dict(encoder=VERSION, genre="悬疑", background=bg)


def test_case_C06_renamed_choice_skip_and_merge_ordered_roles(api, data):
    own, source, opts = data
    (past,) = own(["程保替掌印人存下半枚铜印。"], [0], 1)
    steps = own(["起早出门。", "阿岚以弃籍为代价赎回另外一半。"], [2, 1])
    local = (
        replace(past, rare=("弃籍赎印",), beneficiary=31, liable=32),
        replace(steps[0], scene=2, action=2, common=True),
        replace(steps[1], scene=3, action=3),
    )
    lines = ["吴江匿起半枚印。", "吴江为换回残印自削籍贯。"]
    versions = []
    for v in (1, 2):
        src = source(lines, [0, 1], v)
        versions.append(
            replace(
                src,
                steps=(
                    replace(
                        src.steps[0], actor=4, target=5, beneficiary=9, liable=6, rare=("弃籍赎印",)
                    ),
                    replace(src.steps[1], actor=4, target=6),
                ),
            )
        )
    result = api.align(local, tuple(versions), **opts)
    (case,) = [c for c in result.cases if c.kind == "action"]
    assert case.local == tuple(s.evidence for s in local)
    assert case.group == "渡口" and len(case.variants) == 2 and not result.seams
    for src, v in zip(versions, case.variants, strict=True):
        assert v.ref == src.ref and v.readings == src.readings
        assert v.external == tuple(r.citations[0] for r in src.readings)
        assert v.pairs == ((1, 1), (3, 2)) and v.rare == ("弃籍赎印",)
        assert {"merge", "split"} == set(v.changes)
        assert ("liable", 32, 6) in v.roles and ("beneficiary", 31, 9) in v.roles


def test_case_C06_separate_disclosure_order_and_ordinary_clues(api, data):
    own, source, opts = data
    local = own(["信误送", "明白来由"], [0, 1])
    src = source(["取信", "拆信"], [0, 1])
    common = tuple(replace(x, common=True) for x in local)
    report = api.align(common, (src,), **opts)
    assert report.clues and not report.cases

    def reversed_vectors(steps):
        return tuple(replace(s, disclosure=s.vector, reveal=3 - s.action) for s in steps)

    left = reversed_vectors(local)
    right = tuple(
        replace(s, vector=api.Vector(VERSION, unit(6))) for s in reversed_vectors(src.steps)
    )
    (case,) = api.align(left, (replace(src, steps=right),), **opts).cases
    assert case.kind == "disclosure" and case.local == (left[1].evidence, left[0].evidence)
    assert case.variants[0].external == (right[1].evidence, right[0].evidence)


def test_case_C06_force_continuous_receipts_and_independent_seam(api, data):
    own, source, opts = data
    local = own(["取消任命", "偏以亲信代行"], [0, 1])
    first = source(["弃官", "变装出行", "过河"], [0, 3, 4])
    second = source(["托付旧识"], [1], 2, "水巷")
    third = replace(source(["渡船收费", "接续航程", "闭市"], [5, 6, 7], 3, "市集"), joined=(1, 2))
    report = api.align(local, (first, second, third), **opts)
    (scene,) = report.seams
    assert (scene.left_scene, scene.right_scene) == (1, 2)
    assert scene.first.variants[0].external == (first.steps[0].evidence,)
    assert scene.second.variants[0].external == (second.steps[0].evidence,)
    (continuous,) = [c for c in report.cases if c.kind == "continuity"]
    assert continuous.local == (local[0].evidence, local[1].evidence)
    assert continuous.variants[0].readings[-2:] == third.readings[-2:]


def test_case_C06_calibration_and_explicit_missing_periods(api, data):
    own, source, opts = data
    local = own(["抄经", "颂经", "焚经", "封寺", "驱客"], [0, 1, 2, 3, 4])
    src = source(["录书", "背书", "焚书", "闭院", "逐客"], [0, 1, 2, 3, 4])
    gap = api.Gap("external", "missing", 3, 3, src.ref.version)
    src = replace(
        src, steps=src.steps[:2] + src.steps[3:], readings=src.readings[:2] + src.readings[3:]
    )
    report = api.align(local, (src,), gaps=(gap,), **opts)
    assert report.gaps == (gap,) and {c.variants[0].pairs for c in report.cases} == {
        ((1, 1), (2, 2)),
        ((4, 4), (5, 5)),
    }
    for bad in (
        {"genre": "玄幻"},
        {"encoder": "0" * 64},
        {"background": api.Background("悬疑", ())},
    ):
        with pytest.raises(ValueError):
            api.align(local, (src,), **(opts | bad))
    with pytest.raises(ValueError):
        api.Vector(VERSION, (1.0,))
    with pytest.raises(ValueError):
        api.align(local, (replace(src, readings=src.readings[1:]),), **opts)
    with pytest.raises(ValueError):
        api.align(local, (replace(src, ref=replace(src.ref, stamp="e" * 64)),), **opts)
    with pytest.raises(ValueError):
        api.align(local, (replace(src, ref=replace(src.ref, mode="read")),), **opts)


def test_case_C06_index_text_anonymized_and_exact_c05_evidence(api, fixture, data):
    _, source, opts = data
    local, package = fixture
    lines = ["沈禾让许川在最后一刻归还凭据"]
    src = source(lines, [1])
    (r,) = src.readings
    hit = Hit(src.ref, "event", 2, 1, 1, src.ref.bounds, (1,), (1, 2), 0.8, r)
    event = Event(scene=1, actor=1, target="许川", target_name=2, choice="归还凭据", result="停工")
    names = {
        1: Name(scene=1, person=2, original="沈禾"),
        2: Name(scene=1, person=1, original="许川"),
    }

    class Encoder:
        version = VERSION

        def encode(self, items):
            assert items == (event_text(event, names),) and "沈禾" not in items[0]
            return (unit(1),)

    step = api.event_step(Encoder(), event, names, hit, action=8)
    assert step.actor == 2 and step.target == 1 and step.evidence == r.citations[0]
    with pytest.raises(ValueError):
        api.event_step(
            Encoder(), event, names, replace(hit, ref=replace(src.ref, encoder="0" * 64)), action=8
        )
    item, reader, sel, _ = package(*lines, revision=2)
    text = local(lines[0])
    matches = compare(text, item, reader, USE, sel)
    ref = replace(src.ref, version=item.version, stamp=sel.grant.fingerprint)
    ext = api.Source(ref, "渡口", (), (reader.prepare(USE, (sel,)),))
    (case,) = api.align((), (ext,), wording=matches, **opts).cases
    assert case.kind == "wording" and case.variants[0].readings == (matches[0].reading,)
    assert case.local == matches[0].local and case.variants[0].external == (matches[0].external,)


def test_case_C06_rare_exception_survives_low_similarity_and_gaps_stay_explicit(api, data):
    own, source, opts = data
    (step,) = own(["师兄不得赎印，除非自削名籍。"], [0])
    src = source(["持钥人须弃籍方可重取。"], [1])
    rule = ("禁赎例外:自削名籍",)
    rare = replace(step, rare=rule)
    other = replace(src, steps=(replace(src.steps[0], rare=rule),))
    result = api.align((rare,), (other,), **opts)
    (case,) = result.cases
    assert case.kind == "rule" and case.variants[0].rare == rule
    assert api.align((rare,), (), **opts).gaps[0].reason == "no_sources"
    with pytest.raises(ValueError):
        api.align((rare,), (src, replace(src, group="冒充第二组")), **opts)
    with pytest.raises(ValueError):
        api.align(
            (rare,),
            (src,),
            **(
                opts
                | dict(
                    background=api.Background(
                        "悬疑", ((step.vector, replace(step.vector, encoder="9" * 64)),)
                    )
                )
            ),
        )


def test_case_C06_background_median_restarts_after_jump_cost(api, data):
    own, source, opts = data
    local = own(["一", "二", "三", "四", "五"], [0, 1, 6, 3, 4])
    src = source(["甲", "乙", "丙", "丁", "戊"], [0, 1, 7, 3, 4])

    def weak(v, i, similarity):
        return replace(
            v,
            vector=api.Vector(
                VERSION,
                tuple(
                    similarity if j == i else sqrt(1 - similarity**2) if j == 17 else 0.0
                    for j in range(1024)
                ),
            ),
        )

    seq = tuple(weak(s, i, 0.56) for i, s in enumerate(src.steps))
    result = api.align(local, (replace(src, steps=seq),), **opts)
    assert {c.variants[0].pairs for c in result.cases} == {((1, 1), (2, 2)), ((4, 4), (5, 5))}
