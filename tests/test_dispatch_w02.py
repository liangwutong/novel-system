"""T05. W02 may request only scoped book lookups, never external editions or prose."""

from dataclasses import replace
from typing import Literal

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from tests.test_gateway_approval import GRANT
from tests.test_gateway_tools import env as env
from tests.test_inquiry import Fixed
from tests.test_inquiry import cfg as cfg

pytestmark = pytest.mark.offline


class Decision(StrictModel):
    操作: Literal["查本书", "回读原段", "结束判定"]


@pytest.mark.parametrize("mode", ["main", "review"])
def test_case_T05_w02_fixed_action_set_only_in_summary_for_original_book(env, cfg, mode):
    _, broker, q, _ = env
    svc = broker.service
    gw = replay_gateway(cfg, svc, Authority(lambda *_: GRANT), replay=Fixed(svc.runtime))
    key = RoundKey("W02", mode)
    schema = ReplySchema(key, Decision, selector="操作")
    fields = "题号 视角 双时点 依据 查询清单 余量".split()
    if mode == "review":
        fields.append("实收结果")
    blocks = tuple(
        Block(name, "核验渡口", RecordRef(svc.book, name, 1, 1), "visible") for name in fields
    )
    job = Job(
        q.request,
        schema,
        blocks,
        replace(q.receiver, role="W02"),
        "summary",
        "内核",
        0,
        0,
    )
    for tools in ((), ("查本书",), ("回读原段",), ("查本书", "回读原段")):
        assert gw.prepare(replace(job, tools=tools)).compiled.tools == tools
    for patch in (dict(external=object()), dict(tools=("扩读原作",)), dict(purpose="writer")):
        with pytest.raises(DispatchError):
            gw.prepare(replace(job, **patch))
