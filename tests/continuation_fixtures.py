"""E14. Local locked origin whose witness explicitly perceived the result."""

import pytest

from novel.verify import overlap, review
from tests import test_terminal_flow as sample
from tests.test_preflight import gate
from tests.test_transfer import action


def line(n):
    return {
        1: "沈禾翻开原账册，当着许川的面查验名册，查清1号船已靠过岸，便站在渡口目送渡船。",
        2: "沈禾把原账册往许川面前推了推，指着湿墨查清2号船，抬头时，渡船的篷顶正从桥下出来。",
        3: "许川递过一支秃笔。沈禾循着原账册末行查清3号船，才把笔搁下，望着最后一班渡船离岸。",
    }[n]


@pytest.fixture
def ordinary_first(approved, library):
    _, case, s, _ = approved
    flow = sample.flow
    event = action(line(1), "沈禾", "原账册", "查验", "已查清", "查清1号船")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    draft = flow.setup_review(approved, line(1), [event]).candidate
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    full = audit.gateway.prepare(audit.job(1))
    reply = flow.samples.comparison(audit.packet(1))
    replay, client = flow.pickup.transport(case, 1, full.frozen, reply)
    flow.audit(approved, client).execute(1)
    replay.finish()
    check = sample.compare.run(overlap, approved, library, effective=review.assessed)
    title = sample.named(case, s, draft.version.text.sha256)
    run = gate(approved, (audit.result(), check, check.run(), title), False)
    return run, run.prepare("首章").request
