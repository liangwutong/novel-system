"""R05/X12. Internal commissions through D01/D02 and independent source scope at G05."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.book import extract
from novel.book.extract.materials import boundaries, pack
from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.core.material import Request, Versions
from novel.core.rights import Action, RightsError, Selection, Use
from novel.gateway.schema import ReplySchema
from novel.library.retrieve import Access, Retriever, Source
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from novel.prompts.routes import flash_replay
from ops.reading_cases import ROOM, TIDE
from ops.study_sources import Origin, StudyScope
from tests import test_library_retrieve as library
from tests import test_library_rights as rights
from tests.test_commission_extract import WHO
from tests.test_intake import local as local

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "name,level",
    [("port", "regular"), ("port", "short"), ("port", "detailed"), ("stage", "regular")],
)
def test_case_R05_reader_notes_stay_out_of_the_commission_and_extraction(local, name, level):
    brief = TIDE if name == "port" else ROOM
    _, outline, listing, export = local
    cfg = config.load_config(environ={}, target_chars=6000)
    outline.write_bytes(brief.text(level).encode())
    # A nearby file is not an attachment and must never enter the packet.
    listing.with_name("reading.md").write_text("本地读后感，原作分析。")
    listing.write_text("[]")

    def accept(request):
        return intake.submit(
            cfg, request, outline, listing, export / request, chapters=2, viewpoint=brief.viewpoint
        )

    first = accept("r1")
    assert first == accept("r1")
    other = accept("r2")
    assert first["book_id"] != other["book_id"]
    for response in (first, other):
        book = response["book_id"]
        with book_database(cfg, book) as db:
            data = json.loads(
                db.read(lambda c: c.execute("SELECT manifest FROM submissions").fetchone()[0])
            )
            assert (
                data["scope"] == "local"
                and data["chapters"] == 2
                and data["viewpoint"] == brief.viewpoint
            )
            assert [x["name"] for x in data["files"]] == [outline.name]
            rows = db.read(lambda c, book=book: extract.read(c, book, book_store(cfg, book)))
            assert {r.file for r in rows.values()} == {1}
            assert rows[1].version.original.sha256 == brief.digest(level)
            assert [r.citation.quote for r in rows.values()] == brief.text(level).splitlines()
            key = RoundKey("I01")
            schema = ReplySchema(key, extract.Extract)
            start = 1
            batch = 0
            while start <= len(rows):
                batch += 1
                end = boundaries(rows, start, schema.route.max_output)[0]
                owned = range(start, end + 1)
                manifest, blocks = pack(rows, owned, book)
                req = Request(
                    book,
                    "intake",
                    batch + 1,
                    f"I01_{batch + 1}",
                    Versions(book, "intake1", 1, 0, 0, 0, 1, 0, 0),
                    {"batch": batch, "manifest": sha256(manifest.encode()).hexdigest()},
                    parent=1,
                )
                p = compile_prompt(
                    req,
                    key,
                    blocks,
                    receiver=WHO,
                    purpose="summary",
                    cutoff=0,
                    moment=0,
                    output_format=schema.output_format,
                )
                assert p.usage.fits and not p.reading
                assert all(rows[i].citation.quote in p.user for i in owned)
                assert not any(
                    t in p.user + p.system
                    for t in (
                        "本地读后感",
                        "对照作品甲",
                        "对照作品乙",
                        "对照作者甲",
                        "对照作者乙",
                        "对照人物甲",
                        "对照人物乙",
                        "对照平台甲",
                        "对照平台乙",
                        "读后再看",
                        "市场表现",
                        "http://",
                        "https://",
                    )
                )
                start = end + 1
    if level == "regular" and brief == TIDE:
        outline.write_text(brief.text("detailed"))
        with pytest.raises(intake.IntakeError, match="changed_submission"):
            accept("r1")


def test_case_X12_exclude_reprints_aliases_and_unknown_works_before_opening_any_source():
    base, grant, _, _ = rights.sample("对照", 0)
    variant, _, _, _ = rights.sample("修订", 1)
    different, allowed, _, _ = rights.sample("独立", 3)
    held = Origin(base, ("人甲",), ("系列甲",))
    other = Origin(different, ("人乙",), (), use="创作")
    alias = replace(base, group="其他", catalog=replace(base.catalog, work_id="别名"))
    for bad in (
        base,
        variant,
        alias,
        replace(different, group=base.group),
        replace(variant, group="其他"),
    ):
        with pytest.raises(RightsError, match="study_reference_overlap"):
            StudyScope.reviewed([replace(other, edition=bad)], held_out=[held])
    for relation in (replace(other, authors=("人乙", "人甲")), replace(other, series=held.series)):
        with pytest.raises(RightsError, match="study_reference_overlap"):
            StudyScope.reviewed([relation], held_out=[replace(held, edition=None)])
    with pytest.raises(RightsError, match="missing_study_origin"):
        StudyScope.reviewed([replace(other, authors=())], held_out=[held])
    with pytest.raises(RightsError, match="missing_study_edition"):
        StudyScope.reviewed([replace(other, edition=None)], held_out=[held])

    a = Source(Selection(grant, rights.MID))
    b = Source(Selection(allowed, rights.MID))
    use = Use(rights.SUBJECT, rights.PROJECT, rights.PURPOSE, Action.SEARCH)
    current = Access(library.ID, library.TOKEN, use, (b,))
    scope = StudyScope.reviewed([other], held_out=[held])
    read = scope.access(lambda _: current)
    assert read("x") is current
    current = replace(current, sources=(b, a))
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        Retriever(None, None, None, read).search(library.query())
    current = replace(current, sources=(b,))
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        StudyScope.reviewed([], held_out=[held]).access(lambda _: current)("x")
    current = None
    with pytest.raises(RightsError, match="unapproved_question"):
        Retriever(None, None, None, read).search(library.query())


def test_case_X12_cached_or_manual_example_still_needs_independence_and_current_rights(tmp_path):
    from novel.library.rights import Edition
    from tests import test_rights as u

    catalog, pin = u.bundle(tmp_path / "pack")
    reader, ledger = u.reader(tmp_path, (pin,))
    grant = u.grant(catalog)
    ledger.issue(grant)
    selection = (Selection(grant, u.MID),)
    origin = Origin(Edition("批", "同源甲", "施权人", "撤回途径", catalog), ("甲",), (), use="创作")
    active = StudyScope.reviewed([origin], held_out=[]).reader(reader)
    reading = active.prepare(u.USE, selection)
    hidden = StudyScope.reviewed([], held_out=[origin]).reader(reader)
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        hidden.prepare(u.USE, selection)
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        hidden.recheck(reading, reading.fingerprint, u.USE)
    assert active.recheck(reading, reading.fingerprint, u.USE) == reading
    ledger.revoke(grant)
    with pytest.raises(RightsError):
        active.prepare(u.USE, selection)


def test_case_R05_one_arc_long_book_scales_remain_independent(local):
    from novel.planning.scale import guidance, read_spec
    from ops.reading_cases import ROAD, ROAD_SCALES

    assert ROAD.digest() == "0d6724d0045e16d8d3106069d85306ba3667323550e06435d6a0846417e1ded4"
    assert ROAD_SCALES == (("长篇", 300_000), ("长篇", 1_500_000), ("超长篇", 3_000_000))
    _, outline, listing, export = local
    outline.write_bytes(ROAD.text().encode())
    listing.write_text("[]")
    books = set()
    for n, (form, target) in enumerate(ROAD_SCALES):
        cfg = config.load_config(environ={}, target_chars=target)
        key = f"road{n}"
        result = intake.submit(
            cfg,
            key,
            outline,
            listing,
            export / key,
            form=form,
            target_chars=target,
            viewpoint=ROAD.viewpoint,
        )
        b = result["book_id"]
        assert b not in books
        books.add(b)
        with book_database(cfg, b) as db:
            spec = db.read(lambda c, b=b: read_spec(c, b))
            assert spec == dict(
                form=form,
                target_chars=target,
                chapters=None,
                viewpoint=ROAD.viewpoint,
                choices=dict(form="submit", target_chars="submit", viewpoint="submit"),
            )
            for stage in ("规划", "主笔", "终局核验"):
                context = guidance(spec, stage=stage)
                assert form in context and f"约{target}字" in context
            rows = db.read(lambda c, b=b, cfg=cfg: extract.read(c, b, book_store(cfg, b)))
            assert rows[1].version.original.sha256 == ROAD.digest()
            _, blocks = pack(rows, tuple(rows), b)
            for row in rows.values():
                assert row.citation.quote in ROAD.text()
            assert all(
                x not in ROAD.text()
                for x in ("through", "停点", "试读", "对照", "研究", form, str(target))
            )
            req = Request(
                b, "intake", 2, "I01_2", Versions(b, "intake1", 1, 0, 0, 0, 1, 0, 0), {}, parent=1
            )
            key_i = RoundKey("I01")
            p = compile_prompt(
                req,
                key_i,
                blocks,
                receiver=WHO,
                purpose="summary",
                cutoff=0,
                moment=0,
                output_format=ReplySchema(key_i, extract.Extract).output_format,
            )
            assert (
                p.usage.fits
                and not p.reading
                and all(r.citation.quote in p.user for r in rows.values())
            )
        with pytest.raises(intake.IntakeError, match="changed_submission"):
            intake.submit(
                cfg,
                key,
                outline,
                listing,
                export / key,
                form=form,
                target_chars=target,
                viewpoint=ROAD.viewpoint,
                chapters=2,
            )


def test_case_R05_choose_a_reading_excerpt_after_lock_without_forcing_an_ending():
    from ops.reading_cases import opening_span

    # Use the actual finished length. An incomplete opening cannot be called comparable.
    assert opening_span(8700, (2800, 3200, 2300)) is None
    assert opening_span(8700, (2800, 3200, 2300, 2400)) == (3, 8300)
    assert opening_span(10500, (2800, 3200, 2300, 2400)) == (4, 10700)
    assert opening_span(9000, (6000, 2000, 2000)) == (2, 8000)
    assert opening_span(9000, (10500,)) == (1, 10500)
    for short, parts in ((0, (1200,)), (True, (1200,)), (1500, (1200, 0, 800))):
        with pytest.raises(ValueError):
            opening_span(short, parts)


@pytest.mark.parametrize("role", ["工程", "候选", "对照", "停用"])
def test_case_X12_quality_review_precedes_the_first_search_even_with_valid_grants(role):
    edition, grant, *_ = rights.sample("试验", 0)
    candidate = Origin(edition, ("作者",), ())
    assert candidate.use == "候选"
    with pytest.raises(RightsError, match="not_creative_source"):
        StudyScope.reviewed([replace(candidate, use=role)], held_out=[])
    # Removing the title from the current list also closes a previously valid permit.
    source = Source(Selection(grant, rights.MID))
    use = Use(rights.SUBJECT, rights.PROJECT, rights.PURPOSE, Action.SEARCH)
    permit = Access(library.ID, library.TOKEN, use, (source,))
    scope = StudyScope.reviewed([], held_out=[])
    with pytest.raises(RightsError, match="unreviewed_study_source"):
        Retriever(None, None, None, scope.access(lambda _: permit)).search(library.query())


def test_case_X12_change_only_the_learning_work():
    first, _, *_ = rights.sample("原题", 0)
    second, _, *_ = rights.sample("换书", 3)
    alias, _, *_ = rights.sample("重印", 1)
    a = Origin(first, ("甲",), (), use="创作")
    b = Origin(second, ("乙",), (), use="创作")
    before = StudyScope.reviewed([a], held_out=[])
    after = StudyScope.reviewed([b], held_out=[])
    after.check_swap(before, original=before.allowed, changed=after.allowed)
    with pytest.raises(RightsError, match="swap_not_in_context"):
        after.check_swap(before, original=before.allowed, changed=frozenset())
    for invalid in ([a], [replace(a, edition=alias)], [a, b], []):
        trial = StudyScope.reviewed(invalid, held_out=[])
        with pytest.raises(RightsError, match="not_a_work_swap"):
            trial.check_swap(before, original=before.allowed, changed=trial.allowed)


def test_case_X12_check_received_example_instead_of_the_requested_arm(tmp_path):
    from novel.library.rights import Edition
    from tests.test_learning_compose import scene

    # Reuse the same recorded Flash requests as test_learning_compose.
    with flash_replay(), scene(tmp_path, RoundKey("W04"), expanded=True) as d:
        package = d.prepare()
        reading = package.compiled.reading
        cat = d.catalog()
        origin = Origin(Edition("批", "甲", "权属", "撤回", cat), ("作家",), (), use="创作")
        active = StudyScope.reviewed([origin], held_out=[])
        blank = StudyScope.reviewed([], held_out=[])
        pinned = reading.selections[0].bounds
        with pytest.raises(RightsError, match="example_not_off"):
            blank.check_input("A", d.prepare(withdraw=True))
        assert active.check_input("B", package, expected=pinned) == active.allowed
        assert active.check_input("D", package, selected=d.selection()) == active.allowed
        with pytest.raises(RightsError):
            blank.check_input("A", package)
        with pytest.raises(RightsError):
            active.check_input("C", package, expected=pinned)
        with pytest.raises(RightsError):
            active.check_input("D", package)
        with pytest.raises(RightsError):
            active.check_input("D", package, selected=replace(d.selection(), parts=()))
        with pytest.raises(RightsError):
            active.check_input("B", package, expected=d.records[0].compact)
        with pytest.raises(RightsError):
            active.check_input("B", d.prepare(withdraw=True), expected=pinned)
        d.target = replace(d.target, offers=())
        assert blank.check_input("A", d.prepare()) == frozenset()


def test_case_X12_continuous_reading_reaches_planner_and_cannot_be_partial(tmp_path):
    from novel.library.rights import Edition
    from tests.test_learning_compose import scene

    # Reuse the same recorded Flash requests as test_learning_compose.
    with flash_replay(), scene(tmp_path, RoundKey("P01", "alternate"), continuous=True) as d:
        package = d.prepare()
        origin = Origin(Edition("批", "甲", "权属", "撤回", d.catalog()), ("甲",), (), use="创作")
        active = StudyScope.reviewed([origin], held_out=[])
        (process,) = d.outcomes
        (expected,) = process.part.windows
        assert expected.first == 1 and expected.last == 3
        active.check_input("C", package, expected=expected, process=process)
        with pytest.raises(RightsError, match="not_a_complete_process"):
            active.check_input(
                "C", package, expected=expected, process=replace(process, status="局部")
            )
        with pytest.raises(RightsError):
            active.check_input("B", package, expected=expected)


@pytest.mark.parametrize("name", ["ROOM", "TIDE"])
def test_case_X12_reverse_commission_is_local_and_source_is_automatically_held_out(local, name):
    from ops import reading_cases, reverse_cases
    from ops.flash_voice import NAMES

    reference = reverse_cases.Reference(
        "自拟作者", ("自拟系列",), "长篇", 1_000_000, getattr(reading_cases, name)
    )
    edition = rights.sample("对照", 0)[0]
    same_author = Origin(edition, (reference.author,), (), use="创作")
    with pytest.raises(RightsError, match="study_reference_overlap"):
        reference.scope([same_author])
    if reference.series:
        with pytest.raises(RightsError, match="study_reference_overlap"):
            reference.scope([replace(same_author, authors=("其他",), series=reference.series)])
    assert not reference.scope([]).allowed
    brief = reference.brief
    _, outline, listing, export = local
    listing.write_text("[]")
    cfg = config.load_config(environ={}, target_chars=reference.target_chars)
    levels = ["short", "regular"] + (["detailed"] if brief.detail else [])
    last = ""
    for level in levels:
        text = brief.text(level)
        assert not last or text.startswith(last + "\n")
        assert not any(word in text for word in (reference.author, "https://", "读者评价", "原作"))
        assert all(text not in sample.basis for sample, _ in NAMES.values())
        last = text
        key = name.lower() + "_" + level
        outline.write_text(text)
        result = intake.submit(
            cfg, key, outline, listing, export / key, form=reference.form, viewpoint=brief.viewpoint
        )
        b = result["book_id"]
        with book_database(cfg, b) as db:
            rows = db.read(lambda c, b=b: extract.read(c, b, book_store(cfg, b)))
            assert rows[1].version.original.sha256 == brief.digest(level)
            assert all(row.citation.quote in text for row in rows.values())
    assert brief.text() == brief.text("regular")
