"""T02. Context remeasurement is independent of the byte-denominated charge ceiling."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef
from novel.gateway.providers import compile_request
from novel.prompts import RoundKey
from novel.prompts.compile import Block, CompileError
from tests.test_active_limits import build
from tests.test_active_limits import gateway as gateway
from tests.test_active_limits import roles as roles
from tests.test_dispatch_authority import REQUEST

pytestmark = pytest.mark.offline


def test_case_T02_active_context_recount_keeps_charge_and_rechecks_modified_request(
    roles, gateway, monkeypatch
):
    from ops import context_counter

    # A deterministic test meter simulates component counts. Runtime uses the pinned BPE.
    monkeypatch.setattr(context_counter, "counts", lambda values: [len(v) for v in values])
    role = roles[RoundKey("W04")]
    old = Block(
        "本书原段",
        "夜渡后，老周在等回信。" * 2300,
        RecordRef(REQUEST.book_id, "旧段", 10, 1),
        trim="old",
    )
    assert build(role, old) == build(role)
    with context_counter.capacity():
        full = build(role, old)
        wire = compile_request(gateway, full, stream=True)
        assert old.text in full.user and full.usage.fits
        assert wire.input_bound == len(wire.body) > full.usage.window > full.usage.input_tokens
        with pytest.raises(CompileError, match="split_required"):
            compile_request(gateway, replace(full, user=full.user + "改" * 1000), stream=True)
        with pytest.raises(CompileError, match="split_required"):
            build(role, replace(old, trim="keep", text=old.text * 4))
    with pytest.raises(CompileError, match="split_required"):
        compile_request(gateway, full, stream=True)


def test_case_T02_nested_recount_reuses_only_complete_successful_inputs(monkeypatch):
    from novel.prompts.compile.render import recount
    from ops import context_counter

    batches = []

    def count(texts):
        batches.append(tuple(texts))
        if len(batches) == 2:
            raise CompileError("v4_counter_unavailable")
        return [len(v) for v in texts]

    monkeypatch.setattr(context_counter, "counts", count)
    with context_counter.capacity():
        first = recount("原请求", ("甲", "乙乙", "甲"))
        assert first == (131, [1, 2, 1])
        with context_counter.capacity():
            assert recount("原请求", ("乙乙", "甲")) == (131, [2, 1])
            with pytest.raises(CompileError, match="v4_counter_unavailable"):
                recount("新请求", ("甲", "丙"))
        assert recount("新请求", ("甲", "丙")) == (131, [1, 1])
        assert batches == [("原请求", "甲", "乙乙"), ("新请求", "丙"), ("新请求", "丙")]
        with monkeypatch.context() as other:
            other.setenv("NOVEL_EXECUTION", "other-test-space")
            assert recount("原请求") == (131, [])
        assert recount("原请求", ("甲", "乙乙", "甲")) == first
        assert len(batches) == 4
    assert recount("原请求") is None
    with context_counter.capacity():
        assert recount("原请求") == (131, [])
    assert batches[-2:] == [("原请求",), ("原请求",)] and len(batches) == 5
