"""D12. Same-book D01 commission through the actual terminal permit and P08 input."""

import pytest

from novel.bootstrap import config
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import Phase, Scope
from novel.memory.opening import evidence, planning
from novel.planning import chapter, ending
from novel.verify import titles
from novel.workflow import graph
from novel.writing.release.projection import project
from ops.story_intake import opening, ordinal, start, submission
from tests import test_commission_intent as intention
from tests import test_commission_verify as verify
from tests import test_planning_book as book
from tests import test_planning_chapter as one
from tests import test_planning_ending as closing
from tests import test_planning_volume as volume
from tests.integration.learning.replay import Script
from tests.integration.learning.replay import config as replay_config
from tests.test_commission_resolve import group, person, proposal
from tests.test_lease import Clock
from tests.test_library_fingerprint import fixture as fixture
from tests.test_opening_memory import item
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline
ROLES = intention.ROLES | book.ROLES | volume.ROLES | closing.ROLES | one.ROLES
FIRST = "沈禾持有原账册。"
SECOND = "原账册为原件。"


def commission(tape):
    records = [
        item(1, 1, FIRST, "沈禾", "持有", "原账册", public="开篇", day="开篇前"),
        item(2, 1, SECOND, "原账册", "为", "原件", day="开篇前"),
        item(3, 2, book.QUOTE, "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    coverage = [dict(段号=1, 条目序号=[1, 2]), dict(段号=2, 条目序号=[3])]
    tape.expect(
        "I01", "main", dict(条目=records, 段落覆盖=coverage, 待回查=[]), FIRST, SECOND, book.QUOTE
    )
    entities = group(
        [(person(1, "沈禾"), 1, FIRST), (person(2, "原账册", "原件", "物件"), 1, SECOND)]
    )
    action = group([(person(3, "沈禾", category="事项"), 2, book.QUOTE)])
    tape.expect("I02", "main", proposal(entities, action))
    tape.expect(
        "I03",
        "compare",
        verify.report(
            verify.line(1, 1, FIRST), verify.line(1, 2, SECOND), verify.line(2, 3, book.QUOTE)
        ),
    )
    claim = intention.claim(1, 2, book.QUOTE, "明确", "未来硬要求", [3], book.QUOTE)
    tape.expect(
        "I04", "main", dict(整书意图=[claim], 叙述与阅读感受=[], 可变处和待辨处=[], 可见短版=[])
    )


def test_case_D12_unsectioned_submission_resume_to_first_chapter(
    tmp_path, monkeypatch, comparison_for
):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    cfg = replay_config(tmp_path)
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    outline = tmp_path / "大纲.txt"
    outline.write_text(FIRST + SECOND + "\n" + book.QUOTE)
    attachments = tmp_path / "清单.json"
    attachments.write_text("[]")

    def submit():
        return submission(
            cfg,
            "交账工程样书",
            outline,
            attachments,
            tmp_path / "output",
            runtime=runtime,
            presentation={"volume_titles": False, "chapter_titles": False},
        )

    with submit() as (service, store):
        tape = Script(cfg, service)
        commission(tape)
        gw = tape.gateway()
        with pytest.raises(ValueError, match="comparison_required"):
            start(gw, store, ROLES, None)
        assert not tape.calls
        first = opening(gw, store, ROLES)
        assert not tape.queue and first.memory == 1 and not first.plan
        (proof,) = service.db.read(lambda c: evidence(c, store, first, 1))
        assert proof.quote == FIRST and proof.source.owner_id == service.book
        assert service.db.read(lambda c: planning(c, first)).records[-1].state == "待办"

    with submit() as (service, store):
        assert service.book == first.book_id
        tape = Script(cfg, service)
        gw = tape.gateway()
        checks = comparison_for(store, service.book, cfg.subject)
        data = volume.draft((None, (None, (cfg, service, store, clock), gw, first), checks, None))
        plan = one.proposal((data,))
        tape.expect("P01", "main", book.plan(), book.QUOTE)
        tape.expect("P02", "book", book.review())
        tape.expect("P03", "main", data)
        tape.expect("P02", "volume", volume.review(data))
        tape.expect("F03", "main", closing.propose())
        tape.expect("P02", "closing", closing.review())
        tape.expect("P07", "main", plan)
        tape.expect("P02", "chapter", one.report(plan))
        snapshot = start(gw, store, ROLES, checks)
        assert not tape.queue and snapshot.plan == 3 and snapshot.memory == 1
        assert start(tape.gateway(), store, ROLES, checks) == snapshot
        (entry,) = service.db.read(lambda c: titles.directory(c, service.book))
        assert entry.kind == "volume" and service.db.read(
            lambda c: titles.confirm(c, snapshot, entry)
        )
        chapter_title = (
            titles.Titles(gw, ROLES).before_lock(snapshot, "a" * 64, ordinal(service.book)).result()
        )
        assert chapter_title.kind == "chapter" and chapter_title.number == 1 and not tape.queue
        adopted = service.db.read(lambda c: chapter.results(c, snapshot))
        assert adopted.permit and not adopted.pending and adopted.chapter == 1
        assert (
            service.db.read(lambda c: ending.active(c, snapshot, adopted.permit)).duties
            == closing.DUTIES
        )
        task = service.db.read(lambda c: graph.current(c, service.book, adopted.task))
        assert (task["acceptance"], task["state"]) == ("P08", "ready")
        handoff = service.db.read(lambda c: project(c, store, snapshot, adopted))
        assert handoff.start == FIRST and handoff.viewpoint == "沈禾"
        assert SECOND not in "".join(b.text for b in handoff.writer_blocks)

    outline.write_text("另一个故事。")
    with pytest.raises(ValueError, match="changed_submission"), submit():
        pytest.fail("changed commission reopened")


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_D12_resume_ordinary_first_chapter_after_volume_commit(opened):
    _, (_, (cfg, service, store, clock), _, _), checks, _ = opened
    tape = Script(cfg, service)
    data = volume.draft(opened, 3, prep=True)
    plan = one.proposal((data,))
    tape.expect("P03", "main", data)
    tape.expect("P02", "volume", volume.review(data))

    def interrupt(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "adopt_volume":
            raise InterruptedError("lost_ack")

    clock.pause = interrupt
    with pytest.raises(InterruptedError, match="lost_ack"):
        start(tape.gateway(), store, ROLES, checks)
    assert not tape.queue
    clock.pause = lambda _: None
    tape.expect("P07", "main", plan)
    tape.expect("P02", "chapter", one.report(plan))
    snapshot = start(tape.gateway(), store, ROLES, checks)
    assert not tape.queue
    adopted = service.db.read(lambda c: chapter.results(c, snapshot))
    assert adopted.chapter == 1 and not adopted.position.ending and not adopted.permit
    assert (
        service.db.read(lambda c: graph.current(c, service.book, adopted.task)["acceptance"])
        == "P08"
    )
