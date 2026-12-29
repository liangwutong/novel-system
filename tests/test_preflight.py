"""E08. The lock gate rechecks the selected writer, all verdicts and the actual text."""

from dataclasses import replace

import pytest

from novel.core.material import Request
from novel.planning import ending
from novel.workflow import graph
from tests import test_terminal_flow as terminal
from tests.test_terminal_flow import approved as approved
from tests.test_terminal_flow import assigned as assigned
from tests.test_terminal_flow import base as base
from tests.test_terminal_flow import closing as closing
from tests.test_terminal_flow import comparison_for as comparison_for
from tests.test_terminal_flow import end as end
from tests.test_terminal_flow import fixture as fixture
from tests.test_terminal_flow import library as library
from tests.test_terminal_flow import opened as opened
from tests.test_terminal_flow import planned as planned
from tests.test_terminal_flow import ready as ready
from tests.test_terminal_flow import released as released
from tests.test_terminal_flow import source as source

pytestmark = pytest.mark.offline


def gate(approved, checks, extra=True):
    from novel.commit.preflight import Preflight

    t = terminal.worker(approved, checks) if extra else None
    return Preflight(terminal.flow.pickup.prepare(approved), *checks[1:], terminal=t)


@pytest.fixture
def passed(approved, library):
    checks = terminal.ordinary(approved, library)
    terminal.send(approved, checks)
    return checks


def test_case_E08_locked_intent_has_no_publication_effect(approved, passed):
    gates = gate(approved, passed)
    _, (_, svc, _, _), s, plan = approved
    a = gates.prepare("首章")
    assert a.status == "可行" and a.request
    req = a.request
    assert req.expected == s and Request.from_bytes(req.to_bytes()) == req
    assert (
        req.payload["parent_receipt"]
        == plan.start_receipt
        == plan.position.volume.book.graph.memory.receipt
    )
    assert req.payload["changes"] == passed[0].aggregate.digest
    assert req.payload["terminal"]["permit"] == plan.permit
    assert req.payload["final"] == (1, 1, passed[2].candidate.version.text.sha256)
    assert req.payload["proof"]["words"] == (passed[2].candidate.chars,)
    assert req.payload["proof"]["actual"] == ((1, 1),)
    assert terminal.flow.DONE.encode() not in req.to_bytes()
    with pytest.raises(TypeError):
        req.payload["proof"]["words"] = (0,)
    second = gate(approved, passed)
    assert second.prepare("首章").request == req
    assert second.restore("首章") == req
    assert second.confirm(req).review == passed[0]
    assert svc.db.read(lambda c: second.fence(c, req)).candidate == passed[2].candidate
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == s
    assert svc.db.read(lambda c: ending.active(c, s, plan.permit))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def test_case_E08_changed_approval_missing_source_and_permission_loss(approved, passed, library):
    service = gate(approved, passed)
    req = service.prepare("本次").request
    for field, value in (
        ("changes", "a" * 64),
        ("sources", ()),
        ("terminal", None),
        ("parent_receipt", "9"),
        ("writers", ()),
    ):
        bad = replace(req, payload=dict(req.payload) | {field: value})
        with pytest.raises(ValueError):
            service.confirm(bad)
    with pytest.raises(ValueError):
        gate(approved, passed, False).prepare("遗漏终审")
    library.outage = True
    with pytest.raises(ValueError):
        service.confirm(req)
    library.outage = False
    svc = approved[1][1]
    assert service.confirm(req)
    svc.db.write(
        lambda c: c.execute("UPDATE candidate_reviews SET effective=?", ("a" * 64,)).rowcount
    )
    with pytest.raises(ValueError):
        svc.db.read(lambda c: service.fence(c, req))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def test_case_E08_does_not_treat_permission_as_approval(approved, library):
    checks = terminal.ordinary(approved, library)
    run = gate(approved, checks)
    with pytest.raises(ValueError):
        run.prepare("缺终审")
    terminal.send(approved, checks, "revision")
    with pytest.raises(ValueError):
        run.prepare("待修改")
    assert not run.db.read(lambda c: c.execute("SELECT 1 FROM chapter_preflights").fetchone())
