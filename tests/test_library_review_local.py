"""The local comparison grant and L07 joint grant may have independent custodians."""

import pytest

from tests.test_library_review import answer
from tests.test_library_review import api as api
from tests.test_library_review import fixture as fixture
from tests.test_library_review import prepare as prepare
from tests.test_library_review import setup as setup

pytestmark = pytest.mark.offline


def test_case_C08_C07_local_permit_is_rechecked_without_gateway_grant_swap(prepare):
    from novel.library.review import Review

    reviewer, issue, replies, *_ = prepare()
    seen = []

    class Local:
        def recheck(self, reading, expected, use):
            assert use.receiver is None and use.purpose == "核对"
            seen.append(expected)
            return reviewer.reader.recheck(reading, expected, use)

    split = Review(
        reviewer.gateway, reviewer.reader, reviewer.use, reviewer.grant, local_reader=Local()
    )
    replies.frames = [("main", answer(issue, "局部重写"))]
    assert split.run(issue).status == "rewrite"
    assert seen and set(seen) == {issue.variant.readings[0].fingerprint}
