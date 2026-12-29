import json
from dataclasses import replace
from pathlib import Path

import pytest

from novel.bootstrap import cli, config
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.core.material import Domain, Source
from novel.storage.sqlite.sources import load

pytestmark = pytest.mark.offline


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    cfg = config.load_config(environ={})
    outline = tmp_path / "大纲.txt"
    outline.write_bytes("第一段\r\n航线取消。".encode())
    (tmp_path / "设定.txt").write_text("停航当晚，港里有雾。")
    listing = tmp_path / "list.json"
    listing.write_text('["设定.txt"]')
    output = tmp_path / "export"
    return cfg, outline, listing, output


def test_case_U08_commands_preserve_input_and_contain_no_private_text(local, capsys):
    cfg, outline, listing, output = local

    def call(*args, exit_code=0):
        assert cli.main(list(map(str, args))) == exit_code
        streams = capsys.readouterr()
        assert "港里" not in streams.out + streams.err and "航线" not in streams.out + streams.err
        assert not (streams.out and streams.err)
        return json.loads(streams.err or streams.out)

    args = (
        "submit",
        "--request-id",
        "R1",
        "--outline",
        outline,
        "--attachments",
        listing,
        "--output",
        output,
        "--target-chars",
        120000,
    )
    accepted = call(*args)
    assert accepted["status"] == "accepted" and accepted["receipt_id"]
    b = accepted["book_id"]
    assert call(*args) == accepted
    with book_database(cfg, b) as db:
        version = db.read(lambda c: load(c, book_store(cfg, b), Source(Domain.COMMISSION, b, 2, 1)))
        assert version.excerpt(1, 0, 1, 4).quote == "停航当晚"
        raw = db.read(lambda c: c.execute("SELECT manifest FROM submissions").fetchone()[0])
        assert json.loads(raw)["target_chars"] == 120000
        assert db.read(lambda c: c.execute("SELECT count(*) FROM tasks").fetchone()[0]) == 1
    assert call("status", "--book-id", b)["last_chapter"] == 0
    progress = call("resume", "--book-id", b)
    assert progress["status"] == "ready" and progress["reason"] is None
    assert call("collect", "--book-id", b, exit_code=4)["code"] == "not_published"
    assert call("status", "--book-id", "未知书", exit_code=4)["code"] == "not_found"
    assert call(*args[:-1], 120001, exit_code=2)["code"] == "changed_submission"
    assert not output.exists()


def test_case_U08_no_catalog_no_creation(local):
    from novel.bootstrap import intake

    cfg, *_ = local
    for action in ("status", "resume", "collect"):
        with pytest.raises(intake.IntakeError, match="not_found"):
            getattr(intake, action)(cfg, "未知书")
    assert not cfg.workspace.exists()


def test_case_U08_subject_and_permitted_settings(local):
    from novel.bootstrap import intake

    cfg, *paths = local
    item = intake.submit(cfg, "req", *paths)
    b = item["book_id"]
    other = replace(cfg, _identity=("development", cfg._identity[1] + 1))
    for action in ("status", "resume", "collect"):
        with pytest.raises(intake.IntakeError, match="not_found"):
            getattr(intake, action)(other, b)
    assert intake.status(cfg, b)["receipt_id"] == item["receipt_id"]
    changed = replace(cfg, budget_fen=100)
    with pytest.raises(intake.IntakeError, match="changed_configuration"):
        intake.resume(changed, b)
    assert not (Path(paths[2]) / "书稿").exists()


def test_case_U08_lost_book_is_not_recreated(local):
    from novel.bootstrap import intake

    cfg, *paths = local
    book = intake.submit(cfg, "r", *paths)["book_id"]
    original = cfg.book_dir(book) / "book.sqlite3"
    original.rename(original.with_suffix(".missing"))
    with pytest.raises(intake.IntakeError, match="restore_required"):
        intake.submit(cfg, "r", *paths)
    assert not original.exists()


def test_case_U08_missing_catalog_cannot_assign_new_identity(local):
    from novel.bootstrap import intake

    cfg, *paths = local
    book = intake.submit(cfg, "r", *paths)["book_id"]
    cfg.catalog_db.rename(cfg.catalog_db.with_suffix(".saved"))
    with pytest.raises(intake.IntakeError, match="restore_required"):
        intake.submit(cfg, "r", *paths)
    assert not cfg.catalog_db.exists()
    assert list((cfg.workspace / "books").iterdir()) == [cfg.book_dir(book)]


def test_case_U08_resume_requires_retained_originals(local):
    from novel.bootstrap import intake

    cfg, *paths = local
    b = intake.submit(cfg, "r", *paths)["book_id"]
    with book_database(cfg, b) as db:
        obj = db.read(
            lambda c: c.execute("SELECT original_address FROM sources WHERE local_id=1").fetchone()[
                0
            ]
        )
    source = cfg.book_dir(b) / obj
    source.rename(source.with_suffix(".unavailable"))
    assert intake.status(cfg, b)["last_chapter"] == 0
    with pytest.raises(intake.IntakeError, match="restore_required"):
        intake.resume(cfg, b)
