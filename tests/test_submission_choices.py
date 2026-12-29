"""D01 CLI choice provenance and commission restart."""

import json

import pytest

from novel.bootstrap import cli
from novel.bootstrap.database import book_database
from tests.test_intake import local as local

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("explicit", [True, False])
def test_case_D01_preview_keeps_source_of_length_and_cli_choices(
    local, capsys, monkeypatch, explicit
):
    cfg, outline, listing, dest = local
    monkeypatch.setenv("NOVEL_TARGET_CHARS", "120000")
    args = [
        "submit",
        "--request-id",
        "test",
        "--outline",
        str(outline),
        "--attachments",
        str(listing),
        "--output",
        str(dest),
        "--chapters",
        "32",
        "--viewpoint",
        "沈禾限知",
    ]
    if explicit:
        args.extend(["--target-chars", "120000"])
    assert cli.main(args) == 0
    output = capsys.readouterr().out
    assert "沈禾" not in output
    book = json.loads(output)["book_id"]
    with book_database(cfg, book) as db:
        manifest = json.loads(
            db.read(lambda c: c.execute("select manifest from submissions").fetchone()[0])
        )
        assert manifest["chapters"] == 32 and manifest["viewpoint"] == "沈禾限知"
        assert manifest["choices"] == {
            "chapters": "submit",
            "viewpoint": "submit",
            "target_chars": "submit" if explicit else "config",
        }
    assert cli.main(["resume", "--book-id", book]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ready"
