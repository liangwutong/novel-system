"""Planning a rebuild uses the bound roles' own ledger and cap, without reserving or sending."""

import pytest

from novel.bootstrap.dispatch import Gateways
from novel.gateway.approval.document import Verdicts
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from tests.test_cross_profile import pair as pair
from tests.test_gateway_approval import REVIEWER, WRITER, A
from tests.test_gateway_approval import setup as setup
from tests.test_role_bindings import configured

pytestmark = pytest.mark.offline


def test_case_T10_accounting_observer_uses_same_bound_gateway(pair):
    writer, check, replay, ledger = pair(profiles=True)
    w = configured(writer, WRITER, "work", "writer", A.schema)
    v = configured(check, REVIEWER, "check", "review", ReplySchema(RoundKey("W01"), Verdicts))
    group = Gateways(((w, writer), (v, check)))
    for profile, provider in ((w, writer), (v, check)):
        meter, limit = group.billing(profile.key, profile)
        assert meter is provider.accounting and limit == provider.budget
    with pytest.raises(PermissionError):
        group.billing(w.key, v)
    assert not replay.receipts() and ledger.balance("甲").held == 0
