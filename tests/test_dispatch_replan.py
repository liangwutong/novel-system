"""T05. Private planning rounds have no external or manuscript authority."""

from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.planning.split.protocol import options
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from tests.test_dispatch_planning import cfg as cfg
from tests.test_dispatch_planning import env as env
from tests.test_gateway_approval import GRANT
from tests.test_inquiry import Fixed
from tests.test_provider_requests import Finding

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "key", [RoundKey("F01"), RoundKey("P02", "replacement"), RoundKey("B03", "F01")]
)
def test_case_T05_local_replan_limits_the_decision_and_execution(env, cfg, key):
    _, broker, q, _ = env
    service = broker.service
    gw = replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=Fixed(service.runtime))
    spec = load_registry().rounds[key]
    fields = tuple(
        Block(s, "本书资料", RecordRef(service.book, s, i, 1), "private")
        for i, s in enumerate(spec.required, 1)
        if s != "操作"
    )
    tools = ("查本书", "回读原段") if key.card == "B03" else ()
    schema = ReplySchema(key, options(tools) if tools else Finding)
    who = replace(q.receiver, role=key.card, provider=spec.route.provider)
    job = Job(q.request, schema, fields, who, "planning", "沈禾", 0, 0, tools=tools)
    assert gw.prepare(job).compiled.template.key == key
    for changes in (
        dict(tools=("申请子任务",)),
        dict(external=object()),
        dict(stream=True),
        dict(purpose="summary"),
    ):
        with pytest.raises(DispatchError):
            gw.prepare(replace(job, **changes))
