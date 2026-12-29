"""T05. A probe covers only the physical mode it exercises."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.core.runtime import LogicalKey, Scope
from novel.gateway.approval.document import Verdicts
from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.probes import FLASH_P07, W01_BLOCKS, W04_BLOCKS, ChapterProbe
from novel.gateway.profiles.registry import Profile, ProfileError, Registry
from novel.gateway.schema import ReplySchema
from novel.library.processes import Sequence, Summary
from novel.library.scenes import Answer
from novel.library.verify.protocol import Decision, Initial
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
BOOK = "annotation_probe"
PIN = "b" * 64


def binding(scope, key, model, purpose):
    schema = ReplySchema(key, model)
    receiver = Receiver(key.card, "deepseek", "cn", 0, False, False)
    profile = Profile(
        scope,
        BOOK,
        key,
        schema.route,
        receiver,
        "https://api.deepseek.com",
        "replay",
        purpose,
        load_registry(key).resolve(key).digest,
        sha256(schema.output_format.encode()).hexdigest(),
        "deepseek-flash",
    )
    return schema, profile


@pytest.mark.parametrize("card", ["W01", "P07"])
def test_case_T05_annotation_fixed_probe_mode_not_role(tmp_path, card):
    f = tmp_path / "replay.toml"
    f.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["review","planning","probe","summary","writer"]\n'
        '[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(f, environ={})
    clock = Clock()
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    rt = build_runtime(cfg, replay=ReplayPorts(scope, clock, clock, clock.hit))
    snap = Versions(BOOK, "probe", 1, 0, 1, 1, 1, 1, 1)
    origin = Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0)
    if card == "W01":
        blocks, model, role = W01_BLOCKS, Verdicts, "review"
        answer = {"条目": [{"范围": "件1", "决定": "可发送"}]}
        consumers = [
            (RoundKey("L01"), Answer),
            (RoundKey("L03", "initial"), Initial),
            (RoundKey("L03", "verify"), Decision),
        ]
    else:
        blocks, model, role = FLASH_P07, ChapterProbe, "planning"
        answer = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
        consumers = [(RoundKey("L02"), Sequence), (RoundKey("L02", "merge"), Summary)]
    seen = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            body = json.loads(json.loads(raw)["body"])
            assert verified and body["model"] == "deepseek-flash" and not body.get("stream")
            assert body["max_tokens"] == (8000 if card == "W01" else 16000)
            assert all(text in body["messages"][1]["content"] for _, text in blocks)
            seen.append(card)
            reply = dict(role="assistant", content=json.dumps(answer))
            return (
                json.dumps(
                    dict(
                        id="sample",
                        model="deepseek-flash",
                        usage=METER,
                        choices=[dict(message=reply, finish_reason="stop")],
                    )
                ).encode(),
            )

    def create(c, _):
        graph.create(c, BOOK, "probe", "probe")
        graph.add(c, BOOK, "probe", (graph.Task(1, "check", "probe", "自拟", card),))
        return Change(snap, (RecordRef(BOOK, "自拟", 1, 1),), successors=(1,))

    def probe(key, contract, lines):
        schema, p = binding(scope, key, contract, "probe")
        data = tuple(
            Block(k, v, RecordRef(BOOK, "自拟", i, 1)) for i, (k, v) in enumerate(lines, 1)
        )
        return Job(
            Request(BOOK, "probe", 1, "send", snap, {}),
            schema,
            data,
            p.receiver,
            "probe",
            "当场",
            0,
            0,
            profile=p,
        )

    with Database(tmp_path / "book.db", subject=cfg.subject, book_id=BOOK) as db:
        service = LeaseService(db, rt)
        reg = Registry(service)
        gw = replay_gateway(cfg, service, Authority(lambda *_: PIN), replay=Tape(), registry=reg)
        Committer(db, rt).accept(
            Request(BOOK, "probe", 1, "setup", origin, {}), reserved_book=BOOK, write=create
        )
        job = probe(RoundKey(card), model, blocks)
        reg.freeze(job.profile, 1)
        packet = gw.prepare(job)
        first = job.blocks[0]
        for other in (
            replace(job, purpose=role),
            replace(job, profile=None),
            replace(job, receiver=replace(job.receiver, role="L01")),
            replace(job, stream=True),
            replace(job, blocks=(replace(first, trim="drop"), *job.blocks[1:])),
            replace(
                job,
                blocks=(replace(first, source=RecordRef(BOOK, "原作标注", 1, 1)), *job.blocks[1:]),
            ),
            probe(RoundKey("W04"), None, W04_BLOCKS),
        ):
            with pytest.raises(DispatchError, match="annotation_scope"):
                gw.prepare(other)
        for fake in (
            replace(job, blocks=(replace(first, text=first.text + "别的资料"), *job.blocks[1:])),
            replace(
                job, schema=ReplySchema(job.schema.key, ChapterProbe if card == "W01" else Verdicts)
            ),
            replace(job, tools=("查本书",)),
            replace(job, focus="其他原文"),
            replace(job, chapter=1),
        ):
            with pytest.raises(DispatchError, match="invalid_probe"):
                gw.prepare(fake)
        assert not seen
        owner = service.claim(
            1, "test", LogicalKey("probe.task", "probe", "root", "probe", "main", 1)
        )
        delivery = gw.dispatch(
            job,
            owner,
            expected=packet.frozen.fingerprint,
            check=lambda v: v.model_dump() == answer,
            write=lambda c, v, *_: Change(v, (RecordRef(BOOK, "探测", 1, 1),)),
        )
        cap = reg.issue(job.profile, packet, delivery)
        for key, contract in consumers:
            _, target = binding(scope, key, contract, "summary")
            with pytest.raises(ProfileError, match="unbound_profile"):
                reg.require(target, 0)
            reg.freeze(target, 1, authorization=PIN)
            if key.card == "L01":
                # L01 now needs a separate non-thinking probe (covered by the G16 replay).
                assert target.mode != cap.mode
                with pytest.raises(ProfileError, match="probe_required"):
                    reg.require(target, 0)
            else:
                assert reg.require(target, 0) == cap
        assert seen == [card]
