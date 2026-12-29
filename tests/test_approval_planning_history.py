"""A planning handoff is not a disclosure to the public-facing writer."""

from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.gateway.approval import Verdicts
from novel.gateway.dispatch import DispatchError
from novel.gateway.profiles.registry import Profile, Registry
from novel.gateway.schema import ReplySchema
from novel.planning.chapter import Proposal
from novel.prompts import RoundKey, load_registry
from novel.prompts.routes import alternate
from novel.storage.commit import Change
from novel.storage.sqlite import Database
from tests import test_gateway_approval as w
from tests.integration.learning.replay import config, script
from tests.test_learning_compose import job_for
from tests.test_planning_book import plan
from tests.test_planning_chapter import proposal

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]
KEY = RoundKey("P07", "merge")
PRIVATE = "查账人是师兄，后卷才揭晓。"


def merge(task):
    target, _ = job_for(KEY)
    blocks = tuple(
        replace(
            b, source=replace(b.source, book_id="甲"), text=PRIVATE if b.slot == "后文" else b.text
        )
        for b in target.blocks
    )
    return replace(target, request=w.request(task), cutoff=0, chapter=1, blocks=blocks)


def profile_for(gw, schema, recipient, purpose):
    route = schema.route
    return Profile(
        gw.service.runtime.scope,
        "甲",
        schema.key,
        route,
        replace(recipient, provider=route.provider),
        w.URLS[route.provider],
        "backup",
        purpose,
        load_registry().resolve(schema.key, route=route).digest,
        w.digest(schema.output_format.encode()),
        route.model,
    )


def review(gateway, target, history=(), profile=None):
    return gateway.approval.prepare(
        gateway,
        w.request(target.request.task_id + 1),
        (target,),
        limits=w.LIMITS,
        basis=w.BASIS,
        history=history,
        profile=profile,
    )


def test_case_T11_merge_history_survives_provider_change_but_stays_private(tmp_path):
    cfg = config(tmp_path)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        tape = script(db, cfg, book=True)
        tape.archived_models = {("W01", "main"): "deepseek-v4-pro", ("P07", "merge"): "qwen4-max"}
        gw = tape.gateway()
        first, writer = merge(2), w.target(42, "只写眼前。")
        tape.expect("W01", "main", dict(条目=[w.ALLOW]), PRIVATE)
        review(gw, first).submit(gw, w.claim(gw, 3))
        item = plan()["分卷草案"][0]["关键行动"]
        answer = proposal((dict(近期行动=[dict(有序行动=item)]),))
        tape.expect("P07", "merge", answer, PRIVATE)
        packet = gw.prepare(first)
        assert not packet.compiled.reading
        gw.dispatch(
            first,
            w.claim(gw, 2),
            expected=packet.frozen.fingerprint,
            check=lambda v: v.model_dump() == answer,
            write=lambda c, s, v, r: Change(s, (RecordRef("甲", "章计划", 2, 1),)),
        )
        prior = replace(
            first.blocks[0],
            slot="既发材料",
            scope="private",
            text=packet.compiled.system + "\n" + packet.compiled.user,
            reason=packet.frozen.fingerprint,
        )
        # The next writer starts with no earlier writer disclosures. This is the
        # same prefix that E08 checks when replaying the first W04 handoff.
        tape.expect("W01", "main", dict(条目=[w.ALLOW]), "只写眼前。")
        review(gw, writer).submit(gw, w.claim(gw, 43))
        assert PRIVATE not in tape.calls[-1][1]
        approval = gw.approval
        approval.require(writer, gw.prepare(writer))
        approval.require_packet(
            writer.request, 1, gw.prepare(writer).frozen.fingerprint, history=()
        )
        with pytest.raises(DispatchError, match="history_changed"):
            review(gw, w.target(52, "下一场。"), (prior,))

        # Reopening the chapter on another endpoint cannot reset P07 history.
        job = merge(12)
        route = alternate(KEY)
        schema = ReplySchema(KEY, Proposal, route=route)
        profile = profile_for(gw, schema, job.receiver, "planning")
        backup = replace(job, schema=schema, profile=profile, receiver=profile.receiver)
        audit = replay_gateway(
            cfg,
            gw.service,
            gw.authority,
            replay=tape,
            approval=approval,
            registry=Registry(gw.service),
        )
        reviewer = profile_for(gw, ReplySchema(RoundKey("W01"), Verdicts), w.REVIEWER, "review")
        with pytest.raises(DispatchError, match="history_changed"):
            review(audit, backup, profile=reviewer)
        assert review(audit, backup, (prior,), reviewer).job.blocks[-1] == prior
        assert not tape.queue
