"""J07. Only the second independent opening may consume one authorized scene."""

from contextlib import contextmanager
from dataclasses import replace

import pytest

from novel.core.rights import Action, Receiver, Rule, Selection, Window
from novel.learning.question import Desk
from novel.learning.receipts import guard_candidate
from novel.planning.trial import Trials
from novel.writing.examples import Examples
from tests import test_library_selection as short
from tests import test_plan_comparison as checks
from tests import test_release as public
from tests import test_trial_run as demo
from tests import test_trials as pair
from tests import test_writer_examples as sample
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def same_edition(plan, root):
    """Keep the comparison grant and the anonymous display grant separate."""
    root.mkdir()
    with short.workspace(root, chapters=short.TEXT, project=plan.book, allow=False) as (
        (gateway, prepared, base, _),
        _,
        ledger,
    ):
        view = Window(1, 0, len(short.TEXT), len(short.TEXT[-1]))
        source = replace(
            base,
            name="试读比对",
            purpose=checks.USE.purpose,
            rules=tuple(Rule(a, view) for a in (Action.READ, Action.SEARCH, Action.COMPARE)),
        )

        def package(_):
            return prepared, gateway.authority.reader, Selection(source, view), ledger

        port, *_ = checks._comparison(
            (None, package), plan.store, plan.book, plan.db.identity.subject
        )
        return port


def test_case_J07_single_branch_example_is_bound_to_real_send_and_cannot_survive_revocation(
    opened, tmp_path, request, monkeypatch
):
    from novel.writing.trials import TrialRun

    flow, old, data = pair.opening(opened)
    flow.plan.comparison = same_edition(flow.plan, tmp_path / "comparison")
    raw, other = pair.variants(data)
    old.expect("P07", "trial", raw)
    old.expect("P02", "pair", pair.reply(data, other))
    pair_run = Trials(flow)
    assert pair_run.review().status == "ready"

    script = demo.BranchStream(old.cfg, old.service)
    gateway = script.gateway()
    desk = Desk(
        gateway,
        gateway,
        lambda _: sample.PERMIT,
        Receiver("L04", "deepseek", "cn", 0, False, False),
        public.REVIEWER,
    )
    roles = dict(public.ROLES, V02=demo.WHO)
    trial = TrialRun(pair_run, gateway, roles, examples={"乙": Examples(desk)})
    demo.expect(script, demo.A)
    first = trial.step()
    assert first.text == demo.A and not script.queue
    earlier = len(script.calls)
    _, (_, second), _ = trial._prepare()
    script.expect("P08", "trial", dict(给主笔的任务=demo.MESSAGE + "采用白描语体。"))
    second.execute()
    question = short.recall().question.model_dump()
    question["需读范围"]["粒度"] = "场景"
    script.expect("L04", "main", question, "白描语体")
    script.expect("W01", "main", public.PASS, "本地作品学习服务")
    anonymous = second.execute()
    assert second.status() == "L05" and "沈禾" not in anonymous.decode()

    with contextmanager(sample.channel.__wrapped__)(
        (second, script, anonymous), tmp_path, monkeypatch, request
    ) as channel:
        resume, _, study, reader, display = channel
        assert display.catalog == flow.plan.comparison.sources[0].ref.version
        examples = resume().examples

        def work(gw):
            return TrialRun(pair_run, gw, roles, examples={"乙": examples})

        _, (_, second), _ = work(script.gateway(reader))._prepare()
        pin = second.execute()
        assert pin and second.status() == "W01" and not study.tape.frames
        ((job, packet),) = second.job().review_items
        assert packet.compiled.template.parts == ("B02", "W04", "L08")
        assert job.request.branch != first.branch and job.schema.key.mode == "trial"
        assert short.TEXT[0] in packet.compiled.user and "半枚雪花" not in packet.compiled.user
        script.expect("W01", "main", public.PASS, packet.compiled.user)
        second.execute()
        assert not script.queue
        assert all("半枚雪花" not in msg for _, msg, _ in script.calls[earlier:])
        assert all("半枚雪花" not in msg for _, msg in study.tape.calls)
        monkeypatch.setattr(sample.draft, "PROSE", demo.B)
        assigned = (None, (old.cfg, flow.s, flow.plan.store, None), flow.snap, None)
        writer, tape = sample._story(assigned, packet, reader)
        result = work(writer).run()
        tape.finish()
        left, right = result.entries
        assert result.status == "compare" and left.packet == first.packet and right.packet == pin
        assert right.text == demo.B and right.branch == job.request.branch
        assert (
            flow.db.read(lambda c: guard_candidate(c, flow.b, job.request.task_id, trial=True))
            == pin
        )
        ledger = examples.ledger
        receipt = ledger.trace(pin)
        assert receipt.state == "已发送" and not receipt.adoption and not receipt.chapters
        assert receipt.manifest["reading"] == packet.compiled.reading.fingerprint
        assert (
            work(script.gateway(reader)).run().digest == result.digest
            and len(study.tape.calls) == 2
        )
        study.ledger.revoke(display)
        assert ledger.stop(display.catalog, display.fingerprint, "display") == (pin,)
        assert not flow.db.read(right.report.fence) and flow.db.read(left.report.fence)
        with pytest.raises((PermissionError, ValueError)):
            work(script.gateway(reader)).run()
        assert len(study.tape.calls) == 2 and not script.queue
