"""K05. A real first-chapter lock followed by a new closing decision."""

from copy import deepcopy
from dataclasses import replace

import pytest

from tests.test_closing_evidence import close, prior_answer
from tests.test_last_volume import approved as approved
from tests.test_last_volume import assigned as assigned
from tests.test_last_volume import base as base
from tests.test_last_volume import comparison_for as comparison_for
from tests.test_last_volume import fixture as fixture
from tests.test_last_volume import last_root as last_root
from tests.test_last_volume import library as library
from tests.test_last_volume import opened as opened
from tests.test_last_volume import planned as planned
from tests.test_last_volume import ready as ready
from tests.test_last_volume import released as released
from tests.test_last_volume import source as source
from tests.test_planning_ending import ROLES

pytestmark = pytest.mark.offline


def test_case_K05_second_chapter_keeps_previous_result_without_repeating_it(last_root):
    from novel.planning.ending.protocol import Breach, Terminal, assess

    ending, (_, svc, store, _), gw, s, p = last_root
    data = prior_answer(last_root)
    inputs, turns = ending.Closing(gw, store, ROLES)._load()
    assert inputs.fulfilled[3] and not turns
    late = Breach.model_validate(
        data | dict(决定="硬期限已无法兑现", 违约原话=data["必要结果"][0]["原句"], 锁定章位=1)
    )
    with pytest.raises(ValueError, match="no_locked_deadline"):
        svc.db.read(lambda c: assess(c, inputs, turns, {"mode": "main"}, late))
    # Loss of the link alone cannot make an adopted plan slot an explicit user deadline.
    missing = replace(inputs, fulfilled={})
    decision, _ = svc.db.read(lambda c: assess(c, missing, turns, {"mode": "main"}, late))
    assert decision["next"] == "read"
    payload = "".join(b.text for b in ending.blocks(inputs, ()))
    assert '"待兑现要求":[]' in payload and "约定" in payload
    for bad in [
        dict(已有位置="第2章第1段"),
        dict(已有原句="许川答应日后收账。"),
        dict(已有位置="无", 已有原句="无"),
    ]:
        wrong = deepcopy(data)
        wrong["必要结果"][0].update(bad)
        with pytest.raises(ValueError, match="invented_delivery"):
            svc.db.read(
                lambda c, wrong=wrong: assess(
                    c, inputs, turns, {"mode": "main"}, Terminal.model_validate(wrong)
                )
            )
    with pytest.raises(ValueError, match="wrong_parent_receipt"):
        svc.db.read(
            lambda c: ending.fulfilled(
                c, store, s, replace(p, start_receipt="过期"), chain=inputs.chain
            )
        )
    assert close(last_root).chapter == 2

    def stale(c):
        changed = c.execute("UPDATE chapter_duties SET result_no=2 WHERE requirement=3").rowcount
        assert changed == 1
        ending.approval(c, s, p)

    with pytest.raises(ValueError, match="changed_delivery_links"):
        svc.db.write(stale)
    assert svc.db.read(lambda c: ending.approval(c, s, p)).chapter == 2
