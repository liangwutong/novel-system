"""T05. Book planning never authorizes a tool, prose round or reference transfer."""

from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from tests.test_gateway_approval import GRANT, URLS
from tests.test_gateway_tools import env as env
from tests.test_inquiry import Fixed
from tests.test_provider_requests import Finding

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg(tmp_path):
    base, run = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    run.write_text('space="replay"\nbudget_fen=100\npurposes=["planning","summary","review"]')
    return load_config(run, base=base, environ={})


@pytest.mark.parametrize(
    "card,mode", [("P01", "main"), ("P01", "merge"), ("P01", "replan"), ("P02", "book")]
)
def test_case_T05_book_design_and_check_scope(env, cfg, card, mode):
    _, broker, q, _ = env
    service = broker.service
    gw = replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=Fixed(service.runtime))
    key = RoundKey(card, mode)
    spec = load_registry().rounds[key]
    fields = tuple(
        Block(k, "交给许川", RecordRef(service.book, k, i, 1), "private")
        for i, k in enumerate(spec.required, 1)
    )
    who = replace(q.receiver, role=card, provider=spec.route.provider)
    job = Job(q.request, ReplySchema(key, Finding), fields, who, "planning", "内核", 0, 0)
    assert "交给许川" in gw.prepare(job).compiled.user
    for patch in (
        dict(tools=("查本书",)),
        dict(external=object()),
        dict(purpose="summary"),
        dict(reviewer=who),
    ):
        with pytest.raises(DispatchError):
            gw.prepare(replace(job, **patch))
