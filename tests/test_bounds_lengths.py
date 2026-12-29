"""D08. Freeze the published owner and each axis even when a narrower cap is redundant."""

from dataclasses import asdict, replace
from hashlib import sha256

import pytest

from novel.planning import bounds
from novel.planning.bounds import Interval, Layout
from novel.prompts.compile.model import canonical
from tests.test_action_lengths import rule
from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def test_case_D08_verified_preferences_keep_provenance_without_veto(archive):
    from novel.planning.actions import Graph

    api, svc, issued = archive
    base = svc.db.read(lambda c: api.build(c, issued.actual, 1, [dict(step(), 依据=["记录1"])]))
    raw = Layout((2, 4), (Interval(1),) * 4, (Interval(),) * 2, target=12000)
    legacy = asdict(bounds.prepare(base, raw))
    legacy.pop("length_rules", None)
    legacy.pop("length_conflict", None)
    assert bounds.prepare(base, raw).fingerprint == sha256(canonical(legacy).encode()).hexdigest()
    rules = (
        rule(4, "全书正文", 10000, 10000),
        rule(5, "每章正文", 1000, 4000),
        rule(6, "每卷正文", 2500, 8000),
        rule(7, "第2卷正文", high=4500),
        rule(8, "第1章正文", 1200),
        rule(9, "每章正文", 700, 3500),
    )

    def build(items):
        rows = tuple(replace(base.memory.records[-1], id=r.owner) for r in items)
        m = replace(base.memory, records=base.memory.records + rows, conditions=tuple(items))
        g = Graph(base.snapshot, 1, m, base.data, set())
        g.digest = base.digest
        return g

    g = build(rules)
    result = bounds.solve(g, raw)
    assert result.status == "可行"
    assert result.problem.length_rules == rules
    assert bounds.prepare(g, raw).fingerprint == result.problem.fingerprint
    shifted = build([*rules[:-1], rule(10, "每章正文", 700, 3500)])
    assert bounds.prepare(shifted, raw).fingerprint != result.problem.fingerprint
    for n in (500, 1900, 12000):
        received = bounds.solve(g, raw, candidate="云" * n, actual=((1, 1),))
        assert received.status == "可行" and received.lengths.witness[0] == n
    overlap = bounds.solve(build([*rules, rule(10, "第2章正文", high=700)]), raw)
    assert overlap.status == "可行"
    absent = bounds.solve(build([rule(11, "第3卷正文", high=8000)]), raw)
    assert absent.status == "可行" and absent.problem.layout.ends == (2, 4)
    unknown = bounds.solve(build([rule(11, "每节正文", high=500)]), raw)
    assert unknown.status == "待算"
