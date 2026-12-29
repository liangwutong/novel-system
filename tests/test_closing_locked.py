"""Verify signed E09 result links independently of the next F03 call."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.memory import continuity
from novel.planning import ending
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case

pytestmark = pytest.mark.offline


def test_case_K05_recover_exact_approved_fulfillment_after_lock(terminal_case, approved):
    gate, request = terminal_case
    lock = Publisher(gate).submit(request)
    snapshot = lock.actual
    position = replace(approved[3].position, start_receipt=lock.receipt_id)

    def verify(c):
        chain = continuity.read(c, gate.store, snapshot)
        claims = ending.fulfilled(c, gate.store, snapshot, position, chain=chain)
        assert set(claims) == {3} and "许川" in claims[3][-1].quote
        (duty,) = chain.duties
        assert duty.evidence[0].row.source in claims[3]
        forged = replace(chain, duties=(replace(duty, evidence=()),))
        with pytest.raises(ValueError, match="changed_delivery_links"):
            ending.fulfilled(c, gate.store, snapshot, position, chain=forged)
        early = replace(chain, duties=(replace(duty, chapter=2),))
        with pytest.raises(ValueError, match="wrong_delivery_window"):
            ending.fulfilled(c, gate.store, snapshot, position, chain=early)

    gate.db.read(verify)
