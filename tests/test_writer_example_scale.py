"""Keep the writer's detailed scale outside the L04 learning inquiry."""

import json

import pytest

from tests import test_writer_examples as writer
from tests.test_writer_examples import assigned as assigned
from tests.test_writer_examples import base as base
from tests.test_writer_examples import comparison_for as comparison_for
from tests.test_writer_examples import end as end
from tests.test_writer_examples import fixture as fixture
from tests.test_writer_examples import opened as opened
from tests.test_writer_examples import planned as planned
from tests.test_writer_examples import ready as ready
from tests.test_writer_examples import released as released
from tests.test_writer_examples import source as source

pytestmark = pytest.mark.offline


def test_case_H15_writer_keeps_its_scale_without_forwarding_it_to_l04(assigned):
    run, tape = writer.setup(assigned)
    _, view, _, _ = run._state()
    frame = next(b.text for b in view.blocks if b.slot == "篇幅")
    assert frame and any(frame in b.text for b in view.writer_blocks)
    sample = writer.short.recall().question.model_dump()
    sample["需读范围"]["粒度"] = "场景"
    tape.expect("L04", "main", sample, "白描语体")
    tape.expect("W01", "main", writer.public.PASS, "本地作品学习服务")
    raw = run.execute()
    assert frame not in tape.calls[0][1]
    assert "眼下处境" in tape.calls[0][1] and "完整一篇" not in tape.calls[0][1]
    # With only the chapter count supplied, the book-side inference is private.
    assert json.loads(raw)["眼前写法"] == sample["眼前写法"]
    assert frame not in raw.decode() and run._state()[1].writer_blocks == view.writer_blocks
