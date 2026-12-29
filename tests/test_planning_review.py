"""Planning examples are reviewed as actual single-recipient packets, not a writer grant."""

from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.runtime import LogicalKey, Scope
from novel.gateway.approval import Approvals
from novel.prompts.compile import Block
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_commission_verify import transport
from tests.test_gateway_approval import ALLOW
from tests.test_learning_compose import KEYS, scene
from tests.test_lease import Clock
from tests.test_library_processes import Tape

pytestmark = pytest.mark.offline


def open_tasks(c, origin):
    current = Versions(origin.book_id, "v", 1, 0, 1, 1, 1, 1, 1)
    graph.create(c, origin.book_id, "run", "v")
    graph.add(
        c,
        origin.book_id,
        "run",
        (
            graph.Task(20, "check", "v", "拟发送件", "W01"),
            graph.Task(21, "plan", "v", "获准读例", "规划"),
        ),
    )
    return Change(current, (RecordRef(origin.book_id, "委托", 1, 1),), successors=(20, 21))


@pytest.mark.parametrize("key", [k for k in KEYS if k.card != "W04"], ids=lambda k: k.card)
def test_case_T11_planning_packet_must_match_the_reviewed_example(tmp_path, key):
    with scene(tmp_path, key) as data:
        profile = tmp_path / "planning.toml"
        profile.write_text('space="replay"\nbudget_fen=100\npurposes=["planning","review"]')
        cfg = load_config(profile, base=tmp_path / "base.toml", environ={})
        clock = Clock()
        rt = build_runtime(
            cfg,
            replay=ReplayPorts(
                Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit
            ),
        )
        authority = data.composer.authority
        book = authority.reader.project
        assert authority.reader.subject == cfg.subject
        with Database(tmp_path / "planning.db", subject=cfg.subject, book_id=book) as db:
            request = Request(
                book, "run", 20, "intake", Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0), {}
            )
            head = Committer(db, rt).accept(request, reserved_book=book, write=open_tasks).actual
            service = LeaseService(db, rt)
            approval = Approvals(service)

            def gateway(replay):
                return replay_gateway(cfg, service, authority, replay=replay, approval=approval)

            def claim(task):
                return service.claim(
                    task, "规划", LogicalKey(f"{book}.task", "run", "one", "plan", "main", task)
                )

            initial = Tape()
            initial.runtime = rt
            gw = gateway(initial)
            original = data.target.job
            req = replace(original.request, expected=head)
            data.target = replace(data.target, job=replace(original, request=req, cutoff=0))
            package = data.composer.prepare(req, key)
            job = package.job
            packet = gw.prepare_target(job)
            package.verify(packet)
            assert packet.compiled.reading and packet.compiled.template.parts[-1] == "L08"
            with pytest.raises(PermissionError, match="missing_approval"):
                approval.require(job, packet)
            review = approval.prepare(
                gw,
                replace(req, task_id=20, request_id="review"),
                (job,),
                limits=Block("限制", "原作只供学习，保留本书因果。", RecordRef(book, "界限", 1, 1)),
                basis=Block(
                    "私有依据", "后续安排不得提前公开。", RecordRef(book, "私有", 1, 1), "private"
                ),
            )
            assert review.job.review_items == ((job, packet),)
            assert packet.compiled.user in review.job.blocks[3].text
            source = cfg, service, None, None
            replay, _ = transport(source, 20, gw.prepare(review.job).frozen, dict(条目=[ALLOW]))
            review.submit(gateway(replay), claim(20))
            replay.finish()
            approval.require(job, packet)
            # Same task, receiver, purpose and grant. A change to the book itself still breaks the approval.
            start, *other = job.blocks
            changed = replace(
                job, blocks=(replace(start, text=start.text + "另加一次停顿。"), *other)
            )
            new = gw.prepare_target(changed)
            with pytest.raises(PermissionError, match="missing_approval"):
                approval.require(changed, new)
            if key.card == "P05":
                answer = "他收回按在账册上的手。"
                sent, _ = transport(source, 21, packet.frozen, dict(行动=answer))

                def write(c, now, accepted, ref):
                    assert accepted.value.行动 == answer
                    return Change(now, (RecordRef(book, "构思", 1, 1),))

                gateway(sent).dispatch(
                    job,
                    claim(21),
                    expected=packet.frozen.fingerprint,
                    check=lambda reply: reply.行动 == answer,
                    write=write,
                )
                sent.finish()
