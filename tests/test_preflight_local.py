"""A local observation can support a later premise without closing a book obligation."""

from dataclasses import replace

import pytest

from novel.core.rights.policy import fingerprint
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_E08_local_outcome_is_pinned_separately(ordinary_first):
    service, request = ordinary_first
    state = service.confirm(request)
    assert state.evidence == {} and request.payload["proof"]["actual"] == ()
    assert state.local_evidence == {(1, 1): (1,)}
    assert request.payload["result_proof"] == fingerprint([[], [((1, 1), (1,))]])
    with pytest.raises(ValueError, match="changed_preflight"):
        service.confirm(
            replace(request, payload=dict(request.payload) | {"result_proof": "0" * 64})
        )
