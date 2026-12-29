"""T05. One immutable journal entry per U07 physical attempt."""

from dataclasses import replace
from datetime import timedelta

import pytest

from novel.gateway.providers.response import Result, Usage
from novel.gateway.schema import Reply
from novel.prompts import RoundKey
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from tests.test_lease import BOOK, KEY, Clock, begin, initialize
from tests.test_lease import book as book

pytestmark = pytest.mark.offline
KEY_W04 = RoundKey("W04")
MATERIAL = "7a" * 32
OK = Result(
    "ok",
    Reply("沈禾没松手。\n", "stop"),
    "rid",
    "kimi-k3.1-pro",
    Usage(90, 21, 111, None, 8, None, 11),
    94,
)


@pytest.fixture
def journal():
    from novel.gateway.dispatch import journal

    return journal


def save(journal, db, call, result=OK, *, status="accepted", retain=True):
    return journal.store(db, call, KEY_W04, MATERIAL, result, status=status, retain=retain)


def test_case_T05_restart_between_journal_and_lease_receipt(tmp_path, journal):
    path = tmp_path / "book.db"
    rt = Clock().runtime()
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        initialize(db, rt)
        service = LeaseService(db, rt)
        lease = service.claim(1, "甲", KEY)
        call = begin(service, lease)
        assert journal.load(db, call) is None
        ref = save(journal, db, call)
        assert ref and OK.reply.content not in ref

    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        service = LeaseService(db, Clock(90).runtime())
        (step,) = service.recover().ready
        assert step.action == "reconcile" and step.call.state == "unknown"
        fresh = service.claim(1, "乙", KEY)
        saved = journal.load(db, step.call)
        assert (saved.status, saved.result_ref, saved.result) == ("accepted", ref, OK)
        assert (saved.key, saved.fingerprint) == (KEY_W04, MATERIAL)
        assert service.reconcile(fresh, step.call, saved.result_ref)
        assert save(journal, db, call) == ref
        assert journal.load(db, service.recover().tasks[0].call) == saved
        with pytest.raises(journal.JournalError):
            save(journal, db, call, replace(OK, reply=Reply("另一份", "stop")))
        assert journal.load(db, call) == saved


def test_case_T05_journal_rejects_wrong_identity_or_modified_reply(book, journal):
    _, service = book
    db = service.db
    call = begin(service, service.claim(1, "甲", KEY))
    for change in (
        {"book_id": "别书"},
        {"task_id": 2},
        {"attempt": 2},
        {"call_id": "call2"},
        {"input_sha256": MATERIAL},
        {"reservation": "other"},
        {"deadline": call.deadline + timedelta(seconds=1)},
    ):
        bad = replace(call, **change)
        with pytest.raises(journal.JournalError):
            save(journal, db, bad)
        with pytest.raises(journal.JournalError):
            journal.load(db, bad)
    assert journal.load(db, call) is None
    save(journal, db, call)
    db.write(lambda c: c.execute("UPDATE dispatch_replies SET content='换文'").rowcount)
    with pytest.raises(journal.JournalError):
        journal.load(db, call)
    with pytest.raises(journal.JournalError):
        save(journal, db, call)


def test_case_T05_journal_retains_only_authorized_content(book, journal):
    _, service = book
    db = service.db
    call = begin(service, service.claim(1, "甲", KEY))
    reply = Reply("禁止保存的片段", "stop", tool_calls=({"arguments": "禁止保存的工具"},))
    mixed = replace(OK, status="mixed", reply=reply)
    save(journal, db, call, mixed, status="revoked", retain=False)
    saved = journal.load(db, call)
    assert saved.status == "revoked" and saved.result == replace(mixed, reply=None)
    rows = db.read(lambda c: [tuple(row) for row in c.execute("SELECT * FROM dispatch_replies")])
    assert len(rows) == 1 and "禁止保存" not in str(rows)
    with pytest.raises(journal.JournalError):
        save(journal, db, call, OK)
    assert journal.load(db, call) == saved


def test_case_T05_fragment_cannot_become_accepted_on_redelivery(book, journal):
    clock, service = book
    db = service.db
    lease = service.claim(1, "甲", KEY)
    call = begin(service, lease)
    partial = replace(OK, status="interrupted", reply=Reply("半句", "interrupted"), usage=None)
    with pytest.raises(journal.JournalError):
        save(journal, db, call, partial)
    with pytest.raises(journal.JournalError):
        save(journal, db, call, OK, retain=False)
    ref = save(journal, db, call, partial, status="interrupted")
    assert service.receive(lease, call, ref, complete=False)
    clock.seconds = 90
    (step,) = service.recover().ready
    assert step.action == "fragment"
    saved = journal.load(db, step.call)
    assert saved.result == partial and saved.status == "interrupted"
    with pytest.raises(journal.JournalError):
        save(journal, db, call, OK)
    assert journal.load(db, step.call) == saved


def test_case_T05_lease_fragment_cannot_replay_as_a_completed_candidate(book, journal):
    _, service = book
    lease = service.claim(1, "甲", KEY)
    call = begin(service, lease)
    ref = save(journal, service.db, call)
    assert service.receive(lease, call, ref, complete=False)
    with pytest.raises(journal.JournalError):
        journal.load(service.db, call)
