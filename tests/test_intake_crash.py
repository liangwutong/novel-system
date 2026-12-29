"""U08. Independent submitters across catalog and book transactions."""

import hashlib
import multiprocessing
import os
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest

from novel.bootstrap import config

pytestmark = pytest.mark.offline
CTX = multiprocessing.get_context("spawn")
TEXT = "甲把原账册交给乙。\r\n乙核印。".encode()
EXIT = 83


def inputs(root):
    return root / "outline.txt", root / "attachments.json", root / "output"


def configured(root):
    cfg = config.load_config(environ={})
    assert cfg.workspace == root / "workspace/development"
    assert not cfg.gateway.outbound
    return cfg


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(config, "_project_root", lambda: root)
    outline, attachments, output = inputs(root)
    outline.write_bytes(TEXT)
    attachments.write_text("[]", encoding="utf-8")
    output.mkdir(mode=0o700)
    return root, configured(root)


def child(root, *, stop=None, gate=None, replies=None):
    with patch.object(config, "_project_root", lambda: root):
        from novel.bootstrap import intake

        cfg = configured(root)
        if stop:
            with patch.object(intake, stop, side_effect=lambda *a, **kw: os._exit(EXIT)):
                intake.submit(cfg, "R1", *inputs(root))
            raise AssertionError("commit boundary was not reached")
        gate.wait(timeout=10)
        result = intake.submit(cfg, "R1", *inputs(root))
        replies.put((result["book_id"], result["receipt_id"]))


def finish(proc):
    proc.join(timeout=20)
    if proc.is_alive():
        proc.kill()
        proc.join(timeout=5)
        pytest.fail("submission did not finish")
    return proc.exitcode


def catalog(cfg):
    with closing(sqlite3.connect(cfg.catalog_db.as_uri() + "?mode=ro", uri=True)) as c:
        return c.execute(
            """SELECT r.request_id,r.book_id,f.receipt_id FROM reservations r
            LEFT JOIN confirmations f USING(subject,request_id,input_sha256,book_id)
            WHERE r.subject=? ORDER BY r.request_id""",
            (cfg.subject,),
        ).fetchall()


def saved(cfg, book_id):
    path = cfg.book_dir(book_id) / "book.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
        assert c.execute("SELECT book_id,domain,original_sha256 FROM sources").fetchall() == [
            (book_id, "commission", hashlib.sha256(TEXT).hexdigest())
        ]
        assert c.execute("SELECT count(*) FROM source_paragraphs").fetchone() == (2,)
        assert c.execute("SELECT book_id FROM tasks").fetchall() == [(book_id,)]
        (receipt,) = c.execute(
            "SELECT CAST(receipt_id AS TEXT),book_id,operation,input_sha256,committed_utc FROM receipts"
        ).fetchall()
        assert receipt[1:3] == (book_id, "accept")
        return receipt


@pytest.mark.parametrize("stop", ["_accept_book", "_confirm"])
def test_case_U08_restart_from_partial_acceptance(case, stop):
    from novel.bootstrap import intake

    root, cfg = case
    proc = CTX.Process(target=child, args=(root,), kwargs={"stop": stop})
    proc.start()
    assert finish(proc) == EXIT
    ((request, book_id, confirmation),) = catalog(cfg)
    assert request == "R1" and confirmation is None
    if stop == "_confirm":
        committed = saved(cfg, book_id)
    else:
        assert not (cfg.book_dir(book_id) / "book.sqlite3").exists()
        committed = None

    outline, attachments, output = inputs(root)
    outline.write_bytes(TEXT.replace("甲".encode(), "丙".encode()))
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        intake.submit(cfg, "R1", outline, attachments, output)
    assert catalog(cfg) == [("R1", book_id, None)]

    outline.write_bytes(TEXT)
    result = intake.submit(cfg, "R1", outline, attachments, output)
    assert result["book_id"] == book_id
    original = saved(cfg, book_id)
    assert original[0] == result["receipt_id"]
    if committed is not None:
        assert original == committed
    duplicate = intake.submit(cfg, "R1", outline, attachments, output)
    assert (duplicate["book_id"], duplicate["receipt_id"]) == (book_id, original[0])
    assert catalog(cfg) == [("R1", book_id, original[0])]
    assert saved(cfg, book_id) == original


def test_case_U08_simultaneous_submissions_and_intentional_new_book(case):
    from novel.bootstrap import intake

    root, cfg = case
    replies = CTX.Queue()
    gate = CTX.Barrier(3)
    workers = [
        CTX.Process(target=child, args=(root,), kwargs={"gate": gate, "replies": replies})
        for _ in range(3)
    ]
    for proc in workers:
        proc.start()
    assert [finish(proc) for proc in workers] == [0, 0, 0]
    (identity,) = {replies.get(timeout=5) for _ in workers}
    replies.close()
    book_id, receipt_id = identity
    assert catalog(cfg) == [("R1", book_id, receipt_id)]
    original = saved(cfg, book_id)
    assert original[0] == receipt_id
    assert list((cfg.workspace / "books").iterdir()) == [cfg.book_dir(book_id)]

    other = intake.submit(cfg, "R2", *inputs(root))
    assert other["book_id"] != book_id
    assert catalog(cfg) == [
        ("R1", book_id, receipt_id),
        ("R2", other["book_id"], other["receipt_id"]),
    ]
    assert saved(cfg, other["book_id"])[0] == other["receipt_id"]
    assert saved(cfg, book_id) == original
