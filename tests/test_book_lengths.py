"""D09. Original commission to publication, both planning roles and recovered adoption."""

import pytest

from novel.memory.opening import Opening
from novel.planning import bounds
from tests import test_commission_extract as first
from tests import test_commission_resolve as resolve
from tests import test_planning_book as sample
from tests.test_library_fingerprint import fixture as fixture
from tests.test_opening_memory import commission, item
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "line,scope", [("每章正文至少1800字。", "每章"), ("一万字左右短篇。", "全书")]
)
def test_case_D09_approved_layout_survives_reopening_and_both_roles_see_the_source(
    request, monkeypatch, comparison_for, line, scope
):
    from novel.book import extract
    from novel.planning import book
    from novel.planning.book.protocol import project
    from tests.test_length_verification import prefer

    records = [
        item(1, 1, "沈禾守在渡口。", "沈禾", "驻守", "渡口", day="开篇前"),
        prefer(2, line, scope),
        item(1, 2, sample.QUOTE, "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    profiles = [
        resolve.person(1, "沈禾"),
        resolve.person(2, scope, category="事项"),
        resolve.person(3, "沈禾", category="事项"),
    ]
    reference = first.reference

    def scoped(api, service, store, batch):
        if batch != 1:
            return reference(api, service, store, batch)
        rows = service.db.read(lambda c: extract.read(c, service.book, store))
        _, blocks = extract.pack(rows, (1,), service.book)
        assert "预期篇幅" in blocks[0].text and "发展阶段" in blocks[0].text
        with monkeypatch.context() as patch:
            patch.setattr(first, "INFO", blocks[0].text)
            return reference(api, service, store, batch)

    monkeypatch.setattr(first, "reference", scoped)
    svc, store = commission(request, monkeypatch, records, profiles, "保持不同")
    before = Opening(svc, store).publish().actual
    case = request.getfixturevalue("source")
    _, gw = first.connect(extract, case)
    ready = book, case, gw, before
    agent = book.BookPlan(gw, store, sample.ROLES)
    proposal = sample.plan()
    entry = proposal["分卷草案"][0]
    entry["篇幅"] = 700
    action = entry["关键行动"][0]
    action["对象"] = action["预期结果"][0]["对象"] = ["拟议物件:原账册"]
    port = comparison_for(store, svc.book, case[0].subject)
    for role, mode, reply in (("P01", "main", proposal), ("P02", "book", sample.review())):
        (step,) = agent.schedule()
        blocks = agent.job(step).blocks
        assert any(b.text == line for b in blocks)
        if scope == "全书":
            from novel.planning.scale import read_spec

            derived = svc.db.read(lambda c: read_spec(c, svc.book))
            assert derived["form"] == "短篇" and derived["target_chars"] == 10000
            assert any("短篇，全篇预期约10000字" in b.text for b in blocks)
        assert any("叙事规模" in b.text and "字数只供估计" in b.text for b in blocks)
        assert all("正文硬界" not in b.text for b in blocks)
        agent = sample.send(ready, role, mode, reply, comparison=port)
    candidate = agent.candidate()
    assert candidate.graph.requirements == (3,)
    assert candidate.trial.lengths.witness == (700,)
    assert not candidate.trial.problem.length_rules
    receipt = agent.adopt()
    restored = svc.db.read(lambda c: book.results(c, receipt.actual))
    assert restored.layout == candidate.trial.problem.layout
    assert restored.layout.target == 700 and restored.layout.book.high is None
    assert bounds.lengths(restored.layout, candidate=1799).witness == (1799,)
    assert bounds.lengths(restored.layout, candidate=2400).book == bounds.Interval(2400, 2400)

    spec = dict(target_chars=None, chapters=1)
    event = dict(
        actual=((1, 1),),
        absent=(),
        snapshot=receipt.actual,
        scope="锁定前",
        locked=(),
        last_receipt=restored.graph.memory.receipt,
        candidate="舟" * 1799,
    )
    trial = project(restored.proposal, restored.graph, spec, prepare=False, **event)
    assert trial.status == "可行" and trial.lengths.witness == (1799,)
    assert project(restored.proposal, restored.graph, spec, prepare=True, **event) == trial.problem

    for target in (200, 10000, 100000, 1000000):
        variation = dict(spec, target_chars=target)
        result = project(restored.proposal, restored.graph, variation, prepare=False, **event)
        assert result.status == "可行" and result.problem.layout.target == target
        assert result.lengths.deviation == 1799 - target
    # A corrupted adopted plan still cannot be reopened.
    svc.db.write(
        lambda c: c.execute("UPDATE book_plan_adoptions SET digest=?", ("b" * 64,)).rowcount
    )
    with pytest.raises(ValueError, match="candidate_drift"):
        svc.db.read(lambda c: book.results(c, receipt.actual))
