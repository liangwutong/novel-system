"""E11. A frozen delivery starts at the terminal lock, never at a writing proposal."""

import json
from copy import deepcopy

import pytest

from novel.commit.publish import Publisher
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case
from tests.test_review_flow import DONE

pytestmark = pytest.mark.offline


@pytest.fixture
def locked(terminal_case):
    run, request = terminal_case
    receipt = Publisher(run).submit(request)
    return run, receipt


def inspect(run, receipt):
    from novel.delivery.check.manifest import read

    return run.db.read(lambda c: read(c, run.store, receipt.actual))


def test_case_E11_exact_catalog_and_origin(terminal_case):
    from novel.delivery.check.manifest import read

    run, req = terminal_case
    with pytest.raises(ValueError):
        run.db.read(lambda c: read(c, run.store, req.expected))
    receipt = Publisher(run).submit(req)
    doc = inspect(run, receipt)
    assert not doc.missing and doc.digest == inspect(run, receipt).digest
    assert doc.frames[0].receipt == receipt.receipt_id
    assert doc.pages[1, 1] == DONE
    data = json.loads(doc.manifest)
    assert data["words"] == sum(x.isalpha() for x in DONE)
    assert (
        data["chapters"][0]["title"] == "第1章"
        and data["chapters"][0]["sha256"] == req.payload["final"][2]
    )
    assert data["volumes"][0]["title"] == "第1卷"
    assert "沈禾须亲手" in "".join(s for r in doc.requirements for s in r.quotes)
    assert DONE not in doc.manifest
    run.db.write(
        lambda c: c.execute("UPDATE title_approvals SET title='改题' WHERE kind='chapter'").rowcount
    )
    with pytest.raises(ValueError):
        inspect(run, receipt)


def answer(doc):
    return dict(
        逐项=[
            dict(
                要求编号=r.number,
                原话=list(r.quotes),
                核对范围=[1],
                判定="已满足",
                章段和引句=[dict(章号=1, 位置="正文", 段号=1, 引句=DONE)],
                理由="原件已经当面交付。",
                待补动作=[],
                核验号=[doc.frames[0].receipt],
            )
            for r in doc.requirements
        ],
        已核编号=[r.number for r in doc.requirements],
        冲突证据=[],
        复核范围=[1],
    )


def test_case_E11_no_summary_wrong_position_or_duplicate_acceptance(locked):
    from novel.delivery.check.protocol import Report, assess

    doc = inspect(*locked)
    data = answer(doc)
    assert assess(doc, Report(**data)) == "satisfied"
    for changed in (
        dict(原话=["仅有计划摘要"]),
        dict(核验号=["错书"]),
        dict(章段和引句=[]),
        dict(核对范围=[]),
        dict(章段和引句=[dict(章号=1, 位置="正文", 段号=1, 引句="副本")]),
    ):
        bad = deepcopy(data)
        bad["逐项"][0].update(changed)
        with pytest.raises(ValueError):
            assess(doc, Report(**bad))
    data["逐项"] *= 2
    with pytest.raises(ValueError):
        assess(doc, Report(**data))


def test_case_E11_evidence_gap_requests_reread_instead_of_claiming_breach(locked):
    run, receipt = locked
    original = inspect(run, receipt)
    run.db.write(lambda c: c.execute("DELETE FROM chapter_duty_events").rowcount)
    doc = inspect(run, receipt)
    assert doc.missing and doc.pages == original.pages and doc.manifest == original.manifest
    from novel.delivery.check.protocol import Report, assess

    data = answer(doc)
    data["逐项"][0].update(判定="待核实", 章段和引句=[], 待补动作=["重读当面交付"])
    assert assess(doc, Report(**data)) == "evidence"
    data["逐项"][0].update(判定="已确认违反", 理由="漏写", 待补动作=[])
    assert assess(doc, Report(**data)) == "breach"
    data["逐项"][0].update(核验号=[])
    with pytest.raises(ValueError):
        assess(doc, Report(**data))


def test_case_E11_modified_final_blocks_delivery(locked):
    run, receipt = locked
    doc = inspect(run, receipt)
    obj = doc.frames[0].version.text
    path = run.store.root / obj.address
    damaged = path.with_name("corrupt")
    damaged.write_bytes(DONE.replace("原", "副").encode())
    damaged.chmod(path.stat().st_mode & 0o777)
    damaged.replace(path)
    with pytest.raises(ValueError):
        inspect(run, receipt)


def test_case_E11_directory_disclosure_and_preconditions(locked):
    from dataclasses import replace

    from novel.delivery.check.protocol import Report, assess

    doc = inspect(*locked)
    data = answer(doc)
    r = doc.requirements[0]
    ban = replace(doc, requirements=(replace(r, kind="禁令"), *doc.requirements[1:]))
    data["逐项"][0]["章段和引句"] = []
    assert assess(ban, Report(**data)) == "satisfied"
    data["冲突证据"] = [dict(章号=1, 段号=1, 位置="章名", 引句="第1章")]
    assert assess(ban, Report(**data)) == "evidence"
    data["冲突证据"][0]["引句"] = "提案中的题名"
    with pytest.raises(ValueError):
        assess(ban, Report(**data))
    earlier = replace(
        doc, requirements=(replace(r, preparation=(1,), start=2, stop=2), *doc.requirements[1:])
    )
    with pytest.raises(ValueError):
        assess(earlier, Report(**answer(doc)))
