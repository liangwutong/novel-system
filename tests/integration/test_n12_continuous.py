"""N12. Three uninterrupted chapters and a real pre-lock volume-tail repair on replay."""

import pytest

from novel.workflow.continue_book.run import Continuation
from tests.continuation_fixtures import line
from tests.integration.mi.verify import CHAPTER, boundary
from tests.test_volume_boundary import LAST, runner, story
from tests.test_volume_boundary import approved as approved
from tests.test_volume_boundary import assigned as assigned
from tests.test_volume_boundary import base as base
from tests.test_volume_boundary import comparison_for as comparison_for
from tests.test_volume_boundary import first_lock as first_lock
from tests.test_volume_boundary import fixture as fixture
from tests.test_volume_boundary import library as library
from tests.test_volume_boundary import opened as opened
from tests.test_volume_boundary import ordinary_first as ordinary_first
from tests.test_volume_boundary import planned as planned
from tests.test_volume_boundary import ready as ready
from tests.test_volume_boundary import released as released
from tests.test_volume_boundary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_N12_uninterrupted_three_chapters_reuse_window(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    end = run.run(boundary=True)
    assert not script.queue
    assert end.frames[0].receipt == first_lock.receipt_id
    assert [key for key, _, _ in script.calls[:2]] == [("P03", "rolling"), ("P02", "volume")]
    assert [key[0] for key, _, _ in script.calls[2:]] == CHAPTER * 3
    # Check the persisted calls as well as the transport tape. A fresh dispatcher
    # with no spare replies may resume the handoff but never repeat the window.
    resumed = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    boundary(resumed, end, (line(1), line(2), line(3), LAST), replacements=0)


def test_case_N12_return_incomplete_volume_tail_then_verify_new_prose(
    first_lock, opened, library, monkeypatch
):
    run, script = story(opened, first_lock, library)
    incomplete = "沈禾将原账册摊在膝头，水渍遮住了最后一行，船尾已过了渡口。"
    # Remove the required outcome from the actual draft, not from stored lock evidence.
    review = script.queue.pop()
    extract = script.queue.pop()
    write = script.queue.pop()
    assert [call[0][0] for call in (write, extract, review)] == ["W04", "V01", "V02"]
    script.expect("W04", "main", incomplete, "查清3号船")
    script.expect("V01", "main", runner.flow.pickup.answer(), incomplete)
    script.expect("V02", "compare", None, incomplete)
    script.expect("W01", "main", runner.public.PASS)
    script.expect("V04", "main", LAST, incomplete, "查清4号船")
    script.queue.extend((extract, review))

    # Adapt only the fixture's V02 response. The real workflow decides if and
    # how to revise, requests approval, assembles the patch and rechecks it.
    comparison = runner.flow.samples.comparison

    def sample(packet):
        reply = comparison(packet)
        if packet.aggregate.candidate.text == incomplete:
            issue = next(i for i in packet.issues if i.kind == "结果")
            row = reply["逐项裁定"][issue.id - 1]
            row.pop("阅读疑点")
            row.update(
                判定="返修正文",
                已查范围=row["范围"],
                最小范围=row["范围"],
                欠缺条件="水渍遮住最后一行，沈禾没看见船号。",
                通过条件="沈禾须能从原账册查清4号船。",
            )
        return reply

    monkeypatch.setattr(runner.flow.samples, "comparison", sample)
    end = run.run(boundary=True)
    assert end.stage == "F02" and not script.queue
    assert [key[0] for key, _, _ in script.calls[2:]] == CHAPTER * 3 + ["W01", "V04", "V01", "V02"]
    assert [f.request.payload["revision"] for f in end.frames] == [1, 1, 1, 2]
    tail = end.frames[-1]
    assert tail.version.locate(1, LAST).unique().quote == LAST
    assert tail.request.payload["parent_receipt"] == end.frames[-2].receipt
    assert run.run(boundary=True).task == end.task
    assert (
        run.service.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM tasks WHERE acceptance='F02' OR chapter>4"
            ).fetchone()[0]
        )
        == 1
    )
