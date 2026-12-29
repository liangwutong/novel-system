"""T10. Explicit learning branches of the same registered DeepSeek book."""

import json
from dataclasses import replace
from functools import partial

import pytest

from novel.core.material import RecordRef
from novel.core.rights import RightsError
from novel.learning.compose import Composer, KeepOriginal, Link, Offer, Target
from novel.library.read import Ref
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.routes import FLASH, PRO, model_plan
from novel.storage.commit import Change
from ops.story_gateway import assemble, standard_roles
from tests import test_active_examples as examples
from tests.test_active_approval_receive import claim
from tests.test_active_standard import _material
from tests.test_alternatives import ballot
from tests.test_flash_wire import METER
from tests.test_planning_book import ACT, plan
from tests.test_provider_response import event
from tests.test_rights import MID

pytestmark = pytest.mark.offline
KEYS = (RoundKey("P01", "alternate"), RoundKey("P03", "alternate"), RoundKey("P09"))


def answer(card):
    if card == "P09":
        return ballot(ACT, "先停航查账")
    draft = plan()
    if card == "P01":
        return draft
    return dict(
        真实起点=dict(来源="开篇", 收据="自拟", 依据记录=[1], 依据原句=["沈禾持有原账册。"]),
        本卷问题与各方选择=dict(问题="交给谁", 各方=[dict(主体="实体1", 选择="赴约", 代价="误船")]),
        近期行动=[dict(章号=1, 有序行动=draft["分卷草案"][0]["关键行动"], 承接=[])],
        远期条件=[],
        私有披露安排=[],
        预期卷末=dict(阶段结果=["船行复航"], 未完目标=[], 后续可用条件=[]),
    )


@pytest.mark.parametrize("key", KEYS)
def test_case_T10_active_alternate_dispatch(tmp_path, monkeypatch, active_evidence, key):
    pending = []
    expected = answer(key.card)

    def connect(*args, replay):
        class Tape:
            runtime = replay.runtime

            def __call__(self, raw, *, fingerprint, verified):
                envelope = json.loads(raw)
                if envelope["locator"]["card"] == "W01":
                    return replay(raw, fingerprint=fingerprint, verified=verified)
                if envelope["context"]["purpose"] == "probe":
                    assert envelope["locator"]["card"] in ("P01", "I03")
                    reply = dict(章号=1, 行动=ACT)
                else:
                    packet = pending.pop()
                    assert raw == packet.frozen.data and fingerprint == packet.frozen.fingerprint
                    assert verified
                    active_evidence(packet.compiled, packet.wire)
                    reply = expected
                frame = event(PRO, json.dumps(reply), "stop", stream=False, usage=METER)
                return (json.dumps(frame | {"id": "replay-" + fingerprint[:16]}).encode(),)

        return assemble(*args, replay=Tape())

    monkeypatch.setattr(examples, "assemble", connect)
    monkeypatch.setattr(examples, "standard_roles", partial(standard_roles, alternatives=True))
    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True) as bundle:
        story, create, ledger, sent = bundle
        gw = story.gateway
        who = story.receivers["W01"]
        assert story.profiles["W01"].route.model == FLASH
        base, example = create(examples.KEYS[0])
        alternate = key.mode == "alternate"
        if alternate:
            role = next(r for r in standard_roles(who, alternatives=True) if r.schema.key == key)
            profile = story.profiles[key.card, key.mode]
            assert role.external and profile != story.profiles[key.card]
            material = _material(example, role, ledger)
            grant = material.selections[0].grant
            ref = Ref("a" * 64, 1, grant.catalog)
            link = Link(ref, "b" * 64, "c" * 64, (MID,), True, None)
            blocks = tuple(
                Block(s, "本书" + s, RecordRef(base.request.book_id, "本书", n, 1), "private")
                for n, s in enumerate(load_registry().rounds[key].required, 1)
            )
            local = replace(
                base,
                schema=role.schema,
                blocks=blocks,
                receiver=role.receiver,
                purpose=role.purpose,
                stream=False,
                profile=profile,
            )
            target = Target(
                local,
                ref.request,
                (Offer(ref, grant),),
                original=RecordRef(base.request.book_id, "本案", 1, 1),
            )
            composer = Composer(gw.authority, resolve=lambda *_: target, learned=lambda _: (link,))
            with pytest.raises(KeepOriginal):
                composer.prepare(base.request, key, withdraw=True)
            pkg = composer.prepare(base.request, key)
            job = story.bind(pkg.job)
            with pytest.raises(PermissionError, match="unbound_profile"):
                story.bind(replace(job, profile=story.profiles[key.card]))
            packet = gw.prepare_target(job)
            pkg.verify(packet)
            with pytest.raises(PermissionError, match="missing_approval"):
                gw.approval.require(job, packet)
            story.probe("W01", send=True)
            review = examples.review(story, job)
            assert review.job.review_items == ((job, packet),)
            review.submit(gw, claim(gw, review.job))
            gw.approval.require(job, packet)
        else:
            ballot_job, _ = create(key)
            pair = json.dumps({"甲": ACT, "乙": "先停航查账"}, ensure_ascii=False)
            job = story.bind(
                replace(
                    ballot_job,
                    blocks=tuple(
                        replace(b, text=pair) if b.slot == "匿名双案" else b
                        for b in ballot_job.blocks
                    ),
                )
            )
            assert job.profile == story.profiles["P09"] and job.reviewer is None
            packet = gw.prepare(job)
            assert not sent and ACT in packet.compiled.user and "先停航查账" in packet.compiled.user
        body = json.loads(packet.wire.body)
        assert body["model"] == PRO and body["reasoning_effort"] == "high"
        assert body["max_tokens"] == (32768 if alternate else 16384)
        assert ("L08" in packet.compiled.template.parts) == alternate
        assert ("灯亮。" in body["messages"][-1]["content"]) == alternate
        story.probe(job.profile, send=True)
        pending.append(packet)
        delivery = gw.dispatch(
            job,
            claim(gw, job),
            expected=packet.frozen.fingerprint,
            check=lambda value: value.model_dump() == expected,
            write=lambda c, h, value, ref: Change(h, (RecordRef(h.book_id, "规划", 19, 1),)),
        )
        assert delivery.fingerprint == packet.frozen.fingerprint and not pending
        if alternate:
            ledger.revoke(grant)
            with pytest.raises(RightsError, match="permission_inactive"):
                composer.recheck(pkg)


def test_case_T10_alternates_are_explicit_and_plan_scoped():
    from novel.core.rights import Receiver

    who = Receiver("P01", "deepseek", "cn", 3600, True, True)
    ordinary = {role.schema.key for role in standard_roles(who)}
    assert not ordinary.intersection(KEYS)
    with model_plan("gemini"), pytest.raises(PermissionError, match="alternatives_scope"):
        standard_roles(replace(who, provider="google", region="global"), alternatives=True)
