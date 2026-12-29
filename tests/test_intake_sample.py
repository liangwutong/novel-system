"""Fixed independent sample only. No permit, no registered release or external request."""

import sys

import pytest

from novel.bootstrap.database import catalog_database
from ops import intake_sample as sample
from tests.test_active_intake import commission  # noqa: F401

pytestmark = pytest.mark.offline


def test_case_D01_sword_identity(commission, monkeypatch):  # noqa: F811
    cfg, rt, submit = commission
    other = submit()["book_id"]
    book = sample._submit(cfg, rt)
    assert other != book and book == sample._submit(cfg, rt)
    assert not (cfg.book_dir(book) / "commission.toml").exists()
    with catalog_database(cfg) as db:
        assert sample._sample(cfg, db)[0] == book
        with pytest.raises(PermissionError, match="D06_required"):
            sample._sample(cfg, db, preview=True)
        monkeypatch.setattr(sample, "REQUEST", "委托")
        with pytest.raises(PermissionError, match="changed_sample"):
            sample._sample(cfg, db)


@pytest.mark.parametrize("name", ["大纲.txt", "清单.json"])
def test_case_D01_sword_changed(commission, name):  # noqa: F811
    cfg, rt, _ = commission
    sample._submit(cfg, rt)
    (cfg.run_dir / sample.REQUEST / name).write_text("非原件")
    with pytest.raises(PermissionError, match="changed_sample"):
        sample._submit(cfg, rt)


@pytest.mark.parametrize(
    "args",
    [
        ["--release", "synthetic", "--send"],
        ["--through", "P01", "--send"],
        ["--through", "D09"],
        ["--through", "I01", "--book-id", "other"],
        ["--release", "confirmed"],
    ],
)
def test_case_D01_sword_scope(args, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["intake_sample", *args])
    with pytest.raises(SystemExit) as error:
        sample.main()
    assert error.value.code == 2
