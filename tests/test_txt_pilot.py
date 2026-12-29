"""C02. Local single-work pilot intake must require no model profile."""

import pytest

from novel.core.rights import RightsError
from ops.study_txt import ingest_txt
from tests.test_study_range import novel

pytestmark = pytest.mark.offline


def test_case_C02_pilot_single_work_explicit_range_and_full_local_permit(tmp_path):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    from novel.core.rights import Action, Grant, Rule, Use
    from novel.storage.material import LocalMaterialStore
    from novel.storage.rights import LocalLedger
    from ops.annotation import sample_from_txt
    from ops.study_packages import pilot
    from ops.study_txt import annotation_book

    root = tmp_path.resolve()
    proof = sha256(b"synthetic").hexdigest()
    complete = ingest_txt(
        novel(),
        total=22,
        store=lambda k: LocalMaterialStore(root / "pack", k, external=True),
        check=lambda *_: proof,
        work_id="渡牌",
        source_id="自拟",
        revision=1,
        group="甲",
        batch="测试",
        holder="作者",
        withdrawal="本地",
        evidence=proof,
        complete=True,
    )
    partial = complete.for_chapters(9, 11)
    other = complete.for_chapters(8, 12)
    assert (
        partial.pin == complete.pin == other.pin
        and len({annotation_book(w) for w in (partial, complete, other)}) == 3
    )
    now = datetime.now(UTC)
    ledger = LocalLedger(root / "rights")
    for n, bounds in enumerate((partial.sections[0], complete.sections[0]), 1):
        grant = Grant(
            f"单本{n}",
            1,
            complete.version,
            "甲",
            annotation_book(partial),
            "summary",
            now - timedelta(hours=1),
            now + timedelta(hours=1),
            proof,
            tuple(Rule(a, bounds) for a in (Action.READ, Action.RETAIN, Action.PARSE)),
        )
        ledger.issue(grant)
        item = pilot(root, complete, grant, "甲", first=9, last=11)
        sample = sample_from_txt(item, complete, first=9, last=11, neighbor=200)
        assert sample.prepared == partial and [b.chapter for b in sample.batches] == [9, 10, 11]
        assert all(partial.sections[0].covers(b.readable) for b in sample.batches)
        with pytest.raises(RightsError, match="annotation_scope"):
            pilot(root, complete, grant, "甲", first=8, last=12)
        with pytest.raises(RightsError):
            sample_from_txt(item, complete, first=1, last=22)
        with pytest.raises(RightsError):
            sample.reader.prepare(
                Use("甲", sample.book, "summary", Action.ANNOTATE), (item.selection,)
            )
