"""J04. A separate locked chapter for the three additional calls of a successful W02 request."""

from dataclasses import replace

import pytest

from novel.core.material import Request
from novel.gateway.schema import ReplySchema
from novel.writing.questions import Item
from tests import test_gateway_approval as w
from tests import test_memory_inquiry as lookup
from tests.integration.learning.replay import Script
from tests.test_inquiry_approval import cfg as cfg
from tests.test_memory_inquiry import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("source", ["writer"], indirect=True)]


def writer(inp):
    snap = inp.gateway.committer.current()
    # w.A is a frozen example for an earlier adapter. Bind its slots to this replay.
    schema = ReplySchema(w.A.schema.key)
    return replace(
        w.A,
        schema=schema,
        receiver=replace(w.A.receiver, provider=schema.route.provider),
        request=Request(lookup.BOOK, "series", 72, "拟发72", snap, {}),
        blocks=tuple(replace(b, source=replace(b.source, book_id=lookup.BOOK)) for b in w.A.blocks),
        chapter=2,
        cutoff=1,
        viewpoint="老方",
        moment=3,
    )


ITEM = Item(5, "Q-1", 1, "前情疑点", "老方", "原件", "是否归还", (1,), ("补查前情",))


def test_case_J04_two_W02_then_one_review_uses_only_locked_evidence(source, cfg):
    from novel.writing.resolution.evidence import quotes, supplement

    service, fixed, _ = source
    base = writer(service)
    fixed.expected = [
        lookup.batch(lookup.more(1, "原件"), action="查本书"),
        lookup.batch(lookup.ok(1, 1, 1, lookup.ORIGINAL)),
    ]
    script = Script(cfg, service.gateway.service)
    gw = script.gateway()
    proof = supplement(service, 11, 8, ITEM, base)
    assert proof["outcome"] == "充分" and lookup.ORIGINAL not in str(proof)
    enriched = service.db.read(lambda c: quotes(c, service, base, proof))
    prepared = gw.prepare_target(enriched)
    assert (
        lookup.ORIGINAL in prepared.compiled.user
        and "当面交付" not in prepared.compiled.user
        and lookup.COPY not in prepared.compiled.user
    )
    with pytest.raises(PermissionError):
        gw.approval.require(enriched, prepared)

    def private(b):
        return replace(b, source=replace(b.source, book_id=lookup.BOOK))

    request = replace(base.request, task_id=73, request_id="重审73")
    script.expect("W01", "main", dict(条目=[w.ALLOW]), lookup.ORIGINAL)
    review = gw.approval.prepare(
        gw, request, (enriched,), limits=private(w.LIMITS), basis=private(w.BASIS)
    )
    review.submit(
        gw, gw.service.claim(73, "审核", replace(w.KEY, domain=f"{lookup.BOOK}.task", item=73))
    )
    gw.approval.require(enriched, prepared)
    assert len(fixed.sent) == 2 and len(script.calls) == 1
    with pytest.raises(PermissionError):
        gw.approval.require(base, gw.prepare_target(base))
    service.search.authority = lambda *_: None
    with pytest.raises(ValueError):
        service.db.read(lambda c: quotes(c, service, base, proof))


@pytest.mark.parametrize("dec", ["空命中", "矛盾", "错受众"])
def test_case_J04_incomplete_readback_never_approves(source, dec):
    from novel.writing.resolution.evidence import supplement

    service, fixed, _ = source
    base = writer(service)
    if dec == "空命中":
        fixed.expected = [lookup.batch(lookup.unresolved(1, alternate="回到当下动作"))]
        assert supplement(service, 11, 8, ITEM, base)["outcome"] == "无命中"
    else:
        value = lookup.ok(1, 1, 1, lookup.ORIGINAL, "改变前提" if dec == "矛盾" else "仅补证据")
        fixed.expected = [
            lookup.batch(lookup.more(1, "原件"), action="查本书"),
            lookup.batch(value),
        ]
        if dec == "矛盾":
            assert supplement(service, 11, 8, ITEM, base)["outcome"] == "矛盾"
        else:
            with pytest.raises((ValueError, PermissionError)):
                supplement(service, 11, 8, ITEM, replace(base, viewpoint="阿柳"))
