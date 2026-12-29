"""D01. Optional title instructions stay in the signed commission, outside P01."""

import json
import sys
from io import StringIO

import pytest

from novel.book.intake.documents import InputError, read_submission, title_rules
from novel.bootstrap import cli, intake
from novel.bootstrap.database import book_database
from novel.planning.book.materials import specification
from tests.test_intake import local as local

pytestmark = pytest.mark.offline


def test_case_D01_title_rules_are_frozen_without_changing_legacy_choices(local):
    cfg, outline, listing, output = local
    legacy = read_submission(
        outline,
        listing,
        output,
        subject=cfg.subject,
        target_chars=cfg.target_chars,
        target_origin="config",
    )
    old = json.loads(legacy.manifest)
    assert (
        title_rules(old) == {} and "title_rules" not in old and "title_rules" not in old["choices"]
    )
    rules = {
        "volume": {"given": {"1": "白帆"}},
        "chapter": {
            "mode": "拟题",
            "request": "只取江边景物",
            "basis": "不得透露东家身份",
            "images": ["江面"],
            "banned": ["东家"],
            "given": {"2": "夜航"},
            "fallback": False,
        },
    }

    def submit(values):
        return intake.submit(cfg, "R1", outline, listing, output, title_rules=values)

    accepted = submit(rules)
    assert submit(dict(reversed(rules.items()))) == accepted
    book = accepted["book_id"]
    assert intake.resume(cfg, book)["last_chapter"] == 0
    with book_database(cfg, book) as db:
        row = db.read(
            lambda c: c.execute("SELECT manifest,input_sha256 FROM submissions").fetchone()
        )
        data = json.loads(row["manifest"])
        assert title_rules(data) == rules
        assert data["choices"].pop("title_rules") == "submit"
        del data["title_rules"]
        assert (
            legacy.manifest
            == json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        )
        spec = specification(row)
        assert "title_rules" not in spec and "title_rules" not in spec["choices"]
        assert "东家" not in str(spec)
    rules["chapter"]["given"]["2"] = "夜行"
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        submit(rules)


def test_case_D01_title_rules_cannot_change_during_attachment_recovery(local):
    cfg, outline, listing, output = local
    listing.write_text('["missing.txt"]')
    rules = {"chapter": {"given": {"2": "渡口"}}}
    with pytest.raises(InputError, match="input_unavailable"):
        intake.submit(cfg, "R1", outline, listing, output, title_rules=rules)
    listing.with_name("missing.txt").write_text("江边")
    with pytest.raises(InputError, match="changed_submission"):
        intake.submit(cfg, "R1", outline, listing, output)
    assert not cfg.catalog_db.exists()
    assert intake.submit(cfg, "R1", outline, listing, output, title_rules=rules)["book_id"]


def test_case_D01_invalid_title_rules_cannot_reserve_books(local):
    cfg, *paths = local
    for rules in (
        {"part": {}},
        {"chapter": {"mode": "指定"}},
        {"chapter": {"fallback": 1}},
        {"chapter": {"given": {"01": "夜航"}}},
        {"chapter": {"given": {1: "夜航"}}},
        {"volume": {"images": "白帆"}},
        {"volume": {"basis": " "}},
        {"volume": {"baned": ["身份"]}},
    ):
        with pytest.raises(InputError, match="invalid_title_rules"):
            intake.submit(cfg, "R1", *paths, title_rules=rules)
    for kind in ("chapter", "volume"):
        layout = {"volume_titles": True, "chapter_titles": True, f"{kind}_titles": False}
        for rule in ({"mode": "拟题"}, {"given": {"1": "夜航"}}):
            with pytest.raises(InputError, match="invalid_title_rules"):
                intake.submit(cfg, "R1", *paths, presentation=layout, title_rules={kind: rule})
    assert not cfg.catalog_db.exists()


def test_case_D01_private_title_rules_via_stdin(local, monkeypatch, capsys):
    cfg, outline, listing, output = local
    args = [
        "submit",
        "--request-id",
        "R1",
        "--outline",
        str(outline),
        "--attachments",
        str(listing),
        "--output",
        str(output),
        "--no-volume-titles",
        "--title-rules-stdin",
    ]
    monkeypatch.setattr(sys, "stdin", StringIO('{"chapter":{"basis":"暗号","basis":"另一个"}}'))
    assert cli.main(args) == 2
    err = capsys.readouterr().err
    assert "暗号" not in err and json.loads(err)["code"] == "invalid_title_rules"
    assert not cfg.catalog_db.exists()
    rules = {"volume": {"mode": "序号"}, "chapter": {"mode": "拟题", "basis": "暗号"}}
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(rules, ensure_ascii=False)))
    assert cli.main(args) == 0
    streams = capsys.readouterr()
    assert "暗号" not in streams.out + streams.err
    with book_database(cfg, json.loads(streams.out)["book_id"]) as db:
        data = db.read(lambda c: c.execute("SELECT manifest FROM submissions").fetchone()[0])
        assert title_rules(json.loads(data)) == rules
