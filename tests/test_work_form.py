"""Submission, planning and initial book constraints use the same work, independent of any stop."""

import json

import pytest

from novel.book.intake.documents import InputError, presentation, read_submission
from novel.bootstrap import cli, intake
from novel.bootstrap.database import book_database
from novel.planning.book.materials import specification
from tests.test_intake import local as local

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("form", ["短篇", "中篇", "长篇", "超长篇", "独立故事单元", None])
def test_case_D01_form_does_not_invent_chapters_or_hard_bounds(local, form):
    cfg, outline, listing, export = local
    item = read_submission(
        outline,
        listing,
        export,
        subject=cfg.subject,
        target_chars=30000,
        target_origin="config",
        form=form,
    )
    doc = json.loads(item.manifest)
    assert doc.get("form") == form and doc["chapters"] is None
    assert doc["choices"]["target_chars"] == "config"
    assert "min_chars" not in doc and "max_chars" not in doc
    assert "presentation" not in doc and all(presentation(doc).values())
    if form is None:
        assert doc["choices"] == {"target_chars": "config"}


def test_case_U08_hidden_titles_preserve_long_serial_without_a_chapter_cap(local, capsys):
    cfg, outline, listing, output = local
    args = [
        "submit",
        "--request-id",
        "form1",
        "--outline",
        str(outline),
        "--attachments",
        str(listing),
        "--output",
        str(output),
        "--form",
        "长篇",
        "--target-chars",
        "1500000",
        "--no-volume-titles",
        "--no-chapter-titles",
    ]
    assert cli.main(args) == 0
    b = json.loads(capsys.readouterr().out)["book_id"]
    with book_database(cfg, b) as db:
        row = db.read(
            lambda c: c.execute("SELECT manifest,input_sha256 FROM submissions").fetchone()
        )
        spec = specification(row)
        assert spec["form"] == "长篇" and spec["chapters"] is None
        assert (
            spec["target_chars"] == 1500000 and "min_chars" not in spec and "max_chars" not in spec
        )
        assert presentation(json.loads(row["manifest"])) == dict(
            volume_titles=False, chapter_titles=False
        )
        assert "presentation" not in spec and "output" not in spec
    for tail, code in [
        (["--chapters", "1"], "changed_submission"),
        (["--unsectioned", "--chapters", "2"], "invalid_arguments"),
    ]:
        assert cli.main(args[:-1] + tail) == 2
        assert json.loads(capsys.readouterr().err)["code"] == code
    assert cli.main(args[:-3] + ["1200000", "--no-volume-titles", "--no-chapter-titles"]) == 2
    assert json.loads(capsys.readouterr().err)["code"] == "changed_submission"


def test_case_D01_invalid_form_or_ambiguous_presentation_does_not_reserve(local):
    cfg, outline, listing, output = local
    for options in [
        dict(form="未知"),
        dict(presentation={"chapter_titles": False}),
        dict(presentation=dict(volume_titles=0, chapter_titles=False)),
    ]:
        with pytest.raises(InputError):
            intake.submit(cfg, "invalid", outline, listing, output, **options)
    assert not cfg.catalog_db.exists()


def test_case_D01_story_unit_case_U08_story_unit_entry_and_resume(local, capsys):
    cfg, outline, listing, output = local
    args = [
        "submit",
        "--request-id",
        "unit1",
        "--outline",
        str(outline),
        "--attachments",
        str(listing),
        "--output",
        str(output),
        "--no-volume-titles",
        "--target-chars",
        "12000",
        "--form",
        "独立故事单元",
    ]
    assert cli.main(args) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert cli.main(args) == 0 and json.loads(capsys.readouterr().out) == receipt
    book = receipt["book_id"]
    with intake._opened(cfg, book) as (_, row):
        assert row["config_fingerprint"] == cfg.fingerprint
        spec = specification(row)
        assert spec["form"] == "独立故事单元" and spec["target_chars"] == 12000
        assert spec["choices"] == {"form": "submit", "target_chars": "submit"}
        assert spec["chapters"] is None and "min_chars" not in spec and "max_chars" not in spec
        assert presentation(json.loads(row["manifest"])) == dict(
            volume_titles=False, chapter_titles=True
        )
    assert intake.resume(cfg, book)["status"] == "ready"
    assert cli.main(args[:-1] + ["长篇"]) == 2
    assert json.loads(capsys.readouterr().err)["code"] == "changed_submission"


def test_case_D13_story_unit_context_respects_scene_boundary_and_soft_extent():
    from novel.planning import scale

    spec = dict(form="独立故事单元", target_chars=12000)
    for stage in ("主笔", "审校", "返修", "终局核验", "重规划", "学习"):
        note = scale.guidance(spec, stage=stage)
        assert "独立故事单元" in note and "在单元内落地" in note
        assert "字数只供估计" in note and "远期只定必要方向" not in note
        assert ("12000" in note) == (stage != "学习")
    assert "起因、转折和后果" in scale.guidance(spec, stage="学习")
    assert "承接定稿" in scale.guidance(spec, stage="重规划")
    beginning = scale.scene_context(spec, None, 1, 1, 1, 2, False)
    assert "局部停点" in beginning and "获准终章" not in beginning
    assert "难题" in scale.scene_focus(spec, opening=True, closing=False, more=True)
    assert "获准终章" in scale.scene_context(spec, None, 3, 1, 1, 1, True)
    assert "独立故事单元" not in scale.guidance(dict(target_chars=12000))
