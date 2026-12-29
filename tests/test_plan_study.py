"""Opening learning never widens ordinary plan or anonymous ballot grants."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef, Request, Versions
from novel.prompts.compile import Block
from ops import story_baseline as road
from ops import story_planning as planning

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    ("n", "role", "origin", "round_name"),
    [(0, "P01", "开书记忆", "全书轮"), (1, "P03", "全书计划", "卷方案轮")],
)
def test_case_H06_active_study_disclosure(n, role, origin, round_name):
    head = Versions("委托", "计划", 1, 0, 1, n, 1, 1, 1)
    pin = "d" * 64
    req = Request(head.book_id, "planning", 9, "alternate_9", head, {}, parent=4)
    block = Block("任务", "只写获准本书内容", RecordRef(head.book_id, origin, 1, 1), "private")
    author = replace(road.RECEIVER, role=role)
    audit = replace(author, role="W01")
    assert planning._authority(head, None, pin).lookup(req, block, author, "planning") is None
    lookup = planning._authority(head, None, pin, study_role=role).lookup
    assert lookup(req, block, author, "planning") == lookup(req, block, audit, "planning") == pin
    assert not lookup(req, block, replace(author, role="P02"), "planning")
    assert not lookup(req, block, audit, "review")
    assert not lookup(replace(req, request_id="alternate_8"), block, author, "planning")
    assert not lookup(
        req, replace(block, source=RecordRef("另书", origin, 1, 1)), author, "planning"
    )
    other = replace(block, source=RecordRef(head.book_id, round_name, 1, 4))
    assert not lookup(req, other, author, "planning")
    assert (
        lookup(replace(req, request_id="L04_9"), other, replace(author, role="L04"), "planning")
        == pin
    )
    assert not lookup(
        replace(req, request_id="decision_9"), other, replace(author, role="P09"), "planning"
    )
    dispute = replace(block, source=RecordRef(head.book_id, "择案", 7, 1))
    mode = "volume" if n else "book"
    question = replace(
        req,
        request_id=mode + "_9",
        payload={"scope": {"mode": mode, "ballot": 7, "doubt": "先后次序"}},
    )
    p02 = replace(author, role="P02")
    assert lookup(question, dispute, p02, "planning") == pin
    assert not lookup(
        question, replace(dispute, source=replace(dispute.source, local_id=6)), p02, "planning"
    )
    assert not planning._authority(head, None, pin).lookup(question, dispute, p02, "planning")
