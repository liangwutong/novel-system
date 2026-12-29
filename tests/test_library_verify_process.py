# ruff: noqa: F811
"""G02 extensions used by G03. Only a comparison receives an inference."""

from dataclasses import replace

import pytest

from novel.core.rights import RightsError, Window
from tests.test_library_verify import ALL, TEXT, initial, pair, setup, verdict  # noqa: F401

pytestmark = pytest.mark.offline


def test_case_G03_L03_new_inference_never_enters_independent_reading(setup):
    service, version, r, _, _ = setup
    support = pair(version, kind="归纳", left=("scene", 1), right=("scene", 5))
    item = replace(
        support,
        claim="只在转述中提及船桨",
        samples=(Window(1, 0, 1, len(TEXT[0])), Window(5, 0, 5, len(TEXT[4]))),
    )
    first = initial(late=True)
    first["观察"] = [first["观察"][0], first["观察"][-1]]
    r.frames = [("initial", first), ("verify", verdict(1, 5, identity="非身份"))]
    assert service.run((item,)).approved
    assert item.claim not in r.calls[0][1] and item.claim in r.calls[1][1]
    assert all(TEXT[2] not in body for _, body in r.calls)
    with pytest.raises(RightsError):
        service.run((replace(item, samples=(item.samples[0],)),))
    with pytest.raises(RightsError):
        service.run((replace(item, samples=(ALL, ALL)),))
    assert len(r.calls) == 2


def test_case_G03_story_time_cannot_be_inferred_from_narrative_order(setup):
    service, version, r, _, _ = setup
    reverse = pair(version, kind="因果", left=("event", 3), right=("event", 1))
    r.frames = [("initial", initial(late=True)), ("verify", verdict(1, 4, identity="非身份"))]
    assert service.run((reverse,)).pending
