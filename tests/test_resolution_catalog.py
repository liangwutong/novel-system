"""D03. A shared quote does not reduce the number of candidates to account for."""

import pytest

from novel.book import resolve
from novel.gateway.dispatch import DispatchError
from tests.test_active_commission import batches as batches
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_resolve import response

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("legacy", [True, False])
def test_case_D03_active_coverage_directory_and_frozen_reread(chain, monkeypatch, legacy):
    _, reopen, queue, seen = chain
    with monkeypatch.context() as old:
        if legacy:
            old.setattr(resolve, "LAYOUT", 3)
        with reopen() as (_, _, worker, _):
            assert worker.schedule() == (1,)
            frozen = worker._load(1)[1]

    # Omit a candidate, or record a pending group without member-specific doubts.
    bad = response()
    if legacy:
        bad = dict(关联=[], 未定项=[], 未处理编号=[1, 2])
    else:
        bad["关联"][0].update(决定="暂待辨认", 保留对象=[])
    queue.extend([("I02", bad), ("I02", response())])
    with reopen() as (_, story, worker, _):
        job, expected, _ = worker._load(1)
        assert story.gateway.prepare(job).frozen.fingerprint == expected == frozen
        with pytest.raises(DispatchError, match="schema_error") as rejected:
            worker.execute(1)
        assert rejected.value.diagnostic == "resolution_coverage"
        first = seen[-1][1]
        assert "独立重新核对" not in first
        if legacy:
            assert "本批核对表" not in first
        else:
            assert "本批核对表（全局候选号、原句段号列表）[[1,[1]],[2,[1]],[3,[2]]]" in first
            assert "恰好一条未定项" in first and "不作已发生" in first
    with reopen() as (_, story, worker, _):
        receipt = worker.execute(1, reread_resolution=True)
        assert "独立重新核对" in seen[-1][1]
        assert worker.execute(1) == receipt and not queue
        assert story.gateway.committer.current().memory == 0
