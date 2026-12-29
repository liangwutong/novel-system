"""H02. Reopen the locked chapter and enforce review on the actual replacement packet."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import Request
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from tests.test_gateway_approval import ALLOW, BASIS, GRANT, KEY, LIMITS, URLS, A, digest, frame
from tests.test_memory_inquiry import BOOK, COPY, ORIGINAL, batch, more, ok
from tests.test_memory_inquiry import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg(tmp_path):
    base, conf = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["summary","writer","review"]')
    return load_config(conf, base=base, environ={})


@pytest.mark.parametrize("source", ["writer"], indirect=True)
def test_case_H02_visible_supplement_requires_its_own_approval(source, cfg):
    svc, fixed, topic = source
    service = svc.gateway.service
    snap = svc.gateway.committer.current()
    approvals = Approvals(service)
    calls = []

    def review_only(data, *, fingerprint, verified):
        assert verified and digest(data) == fingerprint
        item = json.loads(data)
        assert item["locator"]["card"] == "W01"
        calls.append(item["body"])
        reply = json.loads(frame("W01", [ALLOW]))
        reply["model"] = "deepseek-flash"
        return (json.dumps(reply, ensure_ascii=False).encode(),)

    review_only.runtime = service.runtime
    gateway = replay_gateway(
        cfg, service, Authority(lambda *_: GRANT), replay=review_only, approval=approvals
    )

    def request(i):
        return Request(BOOK, "series", i, f"拟发{i}", snap, {})

    def local(block):
        return replace(block, source=replace(block.source, book_id=BOOK))

    def review(i, job):
        packet = approvals.prepare(
            gateway,
            request(i),
            (job,),
            limits=local(LIMITS),
            basis=local(BASIS),
            step=1 if i == 71 else 2,
        )
        packet.submit(
            gateway, service.claim(i, "审核", replace(KEY, domain=f"{BOOK}.task", item=i))
        )
        approvals.require(job, gateway.prepare_target(job))

    original = replace(
        A,
        request=request(72),
        schema=ReplySchema(A.schema.key),
        receiver=replace(A.receiver, provider="deepseek"),
        blocks=tuple(map(local, A.blocks)),
        chapter=2,
        cutoff=1,
        viewpoint="老方",
        moment=3,
    )
    review(71, original)
    fixed.expected = [batch(more(4, "原件"), action="查本书"), batch(ok(4, 1, 1, ORIGINAL))]
    result = svc.run(11, "前提", (topic(4, "原件"),))
    changed = result.for_writer(original)
    prepared = gateway.prepare_target(changed)
    text = prepared.compiled.user
    assert ORIGINAL in text and COPY not in text and "当面交付" not in text
    with pytest.raises(PermissionError, match="missing_approval"):
        approvals.require(changed, prepared)
    assert len(calls) == 1
    review(73, changed)
    assert len(calls) == 2 and ORIGINAL not in calls[0] and ORIGINAL in calls[1]
    with pytest.raises(PermissionError, match="missing_approval"):
        approvals.require(original, gateway.prepare_target(original))
