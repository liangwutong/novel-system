"""H07. Preflight must use the specific sibling's binding, not an assumed default account."""

from dataclasses import replace

import pytest

from novel.bootstrap.database import book_database, catalog_database
from novel.core.rights import Receiver
from novel.gateway.budget import Accounting, BudgetError, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.planning.compare.protocol import SCHEMA
from novel.planning.proposals.protocol import Another, Decline
from novel.planning.proposals.run import eligible
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH, PRO
from novel.workflow.lease import LeaseService
from ops.story_gateway import Role, assemble
from tests.test_active_intake import commission as commission

pytestmark = pytest.mark.offline


def test_case_H07_active_branch_reserve_is_specific_to_binding(commission):
    cfg, rt, submit = commission
    book = submit(target_chars=1_500_000)["book_id"]
    who = Receiver("A01", "deepseek", "cn", 3600, True, True)
    idea, judge = RoundKey("A01"), RoundKey("A02")
    roles = (
        Role(ReplySchema(idea, (Decline, Another)), "planning", who),
        Role(ReplySchema(judge, SCHEMA), "planning", replace(who, role="A02")),
    )
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))

    class NoSend:
        runtime = rt

        def __call__(self, *args, **kwargs):
            pytest.fail("budget preflight dispatched a request")

    with book_database(cfg, book) as db, catalog_database(cfg) as cat:
        service = LeaseService(db, rt)
        meter = Ledger(cat, rt)
        for protected in (0, 1000, 100):
            account = Accounting(meter, policies, protected_fen=protected)
            story = assemble(
                cfg, service, Authority(lambda *_: "c" * 64), account, roles, replay=NoSend()
            )
            with pytest.raises(DispatchError, match="unbound_profile"):
                eligible(story.gateway, idea, story.profiles[judge])
            for key in (idea, judge):
                if protected:
                    assert eligible(story.gateway, key, story.profiles[key]) == (protected == 100)
                else:
                    with pytest.raises(BudgetError, match="missing_creative_reserve"):
                        eligible(story.gateway, key, story.profiles[key])
        assert meter.balance(book).held == meter.balance(book).settled == 0
