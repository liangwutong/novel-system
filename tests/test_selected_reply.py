"""T05. Local consumers must bind the role and bytes even after U07 chose an attempt."""

import pytest

from novel.gateway.dispatch import journal
from novel.prompts import RoundKey
from tests.test_dispatch_journal import BOOK, KEY, KEY_W04, OK, begin, save
from tests.test_lease import book as book

pytestmark = pytest.mark.offline


def test_case_T05_confirm_selected_inside_transaction(book):
    _, svc = book
    lease = svc.claim(1, "甲", KEY)
    call = begin(svc, lease)
    ref = save(journal, svc.db, call)

    def read(key=KEY_W04):
        return svc.db.read(lambda c: journal.selected(c, BOOK, 1, ref, key))

    with pytest.raises(journal.JournalError, match="unselected_reply"):
        read()
    assert svc.receive(lease, call, ref)
    assert read() == OK.reply.content
    with pytest.raises(journal.JournalError, match="wrong_reply"):
        read(RoundKey("F04"))
    svc.db.write(lambda c: c.execute("UPDATE dispatch_replies SET content=content||' '").rowcount)
    with pytest.raises(journal.JournalError, match="corrupt_reply"):
        read()
