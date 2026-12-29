"""Withdraw local or joint permission, including a reply arriving during cleanup."""

import pytest

from novel.gateway.dispatch import DispatchError, journal
from tests.test_library_review import answer
from tests.test_library_review import api as api
from tests.test_library_review import fixture as fixture
from tests.test_library_review import prepare as prepare
from tests.test_library_review import setup as setup

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("joint", [False, True])
def test_case_C07_withdraw_redacts_exact_review_and_requires_new_approval(prepare, joint):
    from novel.library.review.rights import withdraw

    review, issue, replies, _, grant = prepare()
    replies.frames = [("main", answer(issue, "局部重写"))]
    done = review.run(issue)
    stamp = grant.fingerprint if joint else issue.variant.ref.stamp
    call = review.service.latest(done.task_id)
    assert withdraw(review.db, review.book, "1" * 64) == ()
    assert journal.load(review.db, call).result.reply.content
    for _ in range(2):
        assert withdraw(review.db, review.book, stamp) == (done.task_id,)
        with pytest.raises(ValueError, match="revoked"):
            review.run(issue)
    saved = review.db.read(
        lambda c: c.execute(
            "SELECT status,content,result_ref FROM dispatch_replies WHERE task_id=?",
            (done.task_id,),
        ).fetchone()
    )
    assert tuple(saved) == ("revoked", None, call.result_ref)
    with pytest.raises(journal.JournalError, match="revoked"):
        journal.load(review.db, call)
    assert len(replies.calls) == 1


def test_case_C07_withdraw_between_gateway_check_and_reply_write(prepare, monkeypatch):
    from novel.library.review.rights import withdraw

    review, issue, replies, _, _ = prepare()
    replies.frames = [("main", answer(issue, "局部重写"))]
    save = journal.store

    def after_recheck(db, call, *args, **kw):
        assert withdraw(db, review.book, issue.variant.ref.stamp) == (call.task_id,)
        return save(db, call, *args, **kw)

    monkeypatch.setattr(journal, "store", after_recheck)
    with pytest.raises(DispatchError, match="late_reply"):
        review.run(issue)
    row = review.db.read(
        lambda c: (
            c.execute("""SELECT t.state,d.status,d.content FROM tasks t JOIN dispatch_replies d USING(book_id,task_id)
          JOIN late_replies l ON l.book_id=d.book_id AND l.task_id=d.task_id AND l.attempt=d.attempt AND l.result_ref=d.result_ref""").fetchone()
        )
    )
    assert tuple(row) == ("stale", "revoked", None)
    with pytest.raises(ValueError, match="revoked"):
        review.run(issue)
    assert len(replies.calls) == 1
