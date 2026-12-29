"""J08. A real local reading may be attached only to its selected W04 receipt."""

from contextlib import contextmanager

import pytest

from novel.core.rights import Receiver
from novel.learning.question import Desk
from novel.learning.receipts import choose_packet
from novel.planning.trial import Trials
from novel.writing.examples import Examples
from novel.writing.select import Selection
from novel.writing.trials import TrialRun
from tests import test_release as public
from tests import test_trial_examples as links
from tests import test_trial_run as demo
from tests import test_trials as pair
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = demo.pytestmark


@pytest.mark.parametrize("wins", [True, False])
def test_case_J08_reference_follows_only_the_real_winner(
    opened, tmp_path, request, monkeypatch, wins
):
    flow, old, data = pair.opening(opened)
    flow.plan.comparison = links.same_edition(flow.plan, tmp_path / "comparison")
    raw, other = pair.variants(data)
    old.expect("P07", "trial", raw)
    old.expect("P02", "pair", pair.reply(data, other))
    trial = Trials(flow)
    branches = trial.review().branches
    tape = demo.BranchStream(old.cfg, old.service)
    gw = tape.gateway()
    desk = Desk(
        gw,
        gw,
        lambda _: links.sample.PERMIT,
        Receiver("L04", "deepseek", "cn", 0, False, False),
        public.REVIEWER,
    )

    def run(gateway, examples):
        return TrialRun(trial, gateway, dict(public.ROLES, V02=demo.WHO), examples={"乙": examples})

    work = run(gw, Examples(desk))
    demo.expect(tape, demo.A)
    work.step()
    _, (_, second), _ = work._prepare()
    tape.expect("P08", "trial", dict(给主笔的任务=demo.MESSAGE + "采用白描语体。"))
    second.execute()
    question = links.short.recall().question.model_dump()
    question["需读范围"]["粒度"] = "场景"
    tape.expect("L04", "main", question)
    tape.expect("W01", "main", public.PASS)
    anonymous = second.execute()
    with contextmanager(links.sample.channel.__wrapped__)(
        (second, tape, anonymous), tmp_path, monkeypatch, request
    ) as (resume, _, study, reader, display):
        examples = resume().examples
        _, (_, second), _ = run(tape.gateway(reader), examples)._prepare()
        pin = second.execute()
        ((_, packet),) = second.job().review_items
        tape.expect("W01", "main", public.PASS)
        second.execute()
        monkeypatch.setattr(links.sample.draft, "PROSE", demo.B)
        writer, reply = links.sample._story(
            (None, (old.cfg, flow.s, flow.plan.store, None), flow.snap, None), packet, reader
        )
        run(writer, examples).run()
        reply.finish()
        selector = Selection(run(tape.gateway(reader), examples))
        order = selector.order()
        quoted = ["蓝布角" if k == branches[0].branch else "艄公" for k in order]
        decision = "甲乙"[order.index(branches[int(wins)].branch)]
        tape.expect("W01", "main", public.PASS)
        tape.expect(
            "W05",
            "trial",
            dict(
                决定=decision, 甲引句=quoted[0], 乙引句=quoted[1], 决定性差别="当场的动作更连贯。"
            ),
        )
        selector.adopt()
        assert examples.ledger.trace(pin).state == "已发送"
        assert links.short.TEXT[0] not in tape.calls[-1][1]
        with pytest.raises(PermissionError, match="cannot_choose"):
            flow.db.write(lambda c: choose_packet(c, flow.b, pin, lambda *_: None))
        doc = selector.handoff()
        entry = examples.ledger.trace(pin)
        if wins:
            assert entry.state == "已选" and entry.adoption.candidate.local_id == doc.writer
            assert entry.adoption.candidate.category == "试稿" and not entry.chapters
        else:
            assert entry.state == "已发送" and not entry.adoption
        study.ledger.revoke(display)
        assert examples.ledger.stop(display.catalog, display.fingerprint, "display") == (pin,)
        if wins:
            with pytest.raises(PermissionError, match="draft_quarantined"):
                selector.handoff()
        else:
            assert selector.handoff() == doc
        assert not tape.queue
