"""G02–G03. Two self-authored editions through the active scene, verifier and process routes."""

import json

import pytest

from novel.core.rights import RightsError
from novel.gateway.dispatch import Gateway
from novel.prompts.routes import FLASH, PRO
from tests import test_library_processes as arc
from tests import test_library_verify as identity
from tests.test_commission_extract import meter
from tests.test_library_scenes import Answers
from tests.test_library_verify import setup as identity_source  # noqa: F401
from tests.test_provider_response import event
from tests.transport.test_provider_integration import encode

pytestmark = pytest.mark.offline


@pytest.fixture(autouse=True)
def native_tapes(monkeypatch, active_evidence):
    # Reuse the sources, permission grants and expected answers, never their old wire format.
    packets = {}
    prepare = Gateway.prepare

    def capture(self, job):
        packet = prepare(self, job)
        packets[packet.frozen.fingerprint] = packet
        return packet

    def respond(self, raw, *, fingerprint, verified):
        packet = packets.pop(fingerprint)
        assert verified and raw == packet.frozen.data
        active_evidence(packet.compiled, packet.wire)
        card, mode = packet.wire.key.card, packet.wire.key.mode
        body = json.loads(packet.wire.body)
        user = body["messages"][-1]["content"]
        expected = {
            "L01": (FLASH, "low", 8192),
            "L02": (PRO, "high", 24576),
            "L03": (FLASH, "high", 12288),
            "L07": (FLASH, "high", 16384),
            "B03": (PRO if mode == "L02" else FLASH, "low", 4096),
        }[card]
        assert (body["model"], body["reasoning_effort"], body["max_tokens"]) == expected
        assert body["thinking"] == {"type": "enabled"} and not body["stream"]
        assert body["response_format"] == {"type": "json_object"} and "tools" not in body
        assert "标题藏有后卷秘密" not in user
        if card == "L07":
            from novel.core.rights import Action

            reading = packet.compiled.reading
            assert mode in ("plan", "main", "book")
            assert reading and reading.use.mode == Action.COMPARE
            assert reading.use.receiver == packet.compiled.receiver
            assert all(q.quote in user for q in reading.citations)
        if card == "B03":
            assert mode in ("L02", "L03")
            assert all(t not in user for t in (*identity.TEXT, *arc.TEXT))
        if isinstance(self, Answers):
            assert (card, mode) == ("L01", "main")
            answer = self.frames.pop(0)
        else:
            stage, answer = self.frames.pop(0)
            if isinstance(self, identity.Replies):
                assert stage == ("expand" if card == "B03" else mode)
            else:
                assert stage == (card, mode)
        self.calls.append(((card, mode), user))
        frame = event(
            body["model"], encode(answer).decode(), "stop", stream=False, usage=meter(480, 100)
        )
        return (encode(frame | {"id": f"synthetic-{fingerprint[:16]}"}),)

    monkeypatch.setattr(Gateway, "prepare", capture)
    for transport in (Answers, identity.Replies, arc.Tape):
        monkeypatch.setattr(transport, "__call__", respond)


def test_case_G02_active_reader_cutoff_and_retraction(identity_source):  # noqa: F811
    verifier, version, tape, _, _ = identity_source
    early = identity.pair(version, identity.EARLY)
    tape.frames = [("initial", identity.initial()), ("verify", identity.verdict(1, 3, 4))]
    hearsay = verifier.run((early,))
    assert hearsay.pending and not hearsay.approved and hearsay.people[1] != hearsay.people[3]
    blind, comparison = [text for _, text in tape.calls]
    assert identity.TEXT[-1] not in blind + comparison
    assert "候选索引" not in blind and "初读结果" not in blind
    assert "初读结果" in comparison and "候选索引" in comparison

    late = identity.pair(version, identity.EARLY, bounds=identity.ALL)
    tape.frames = [
        ("initial", identity.initial(missing=(5,))),
        ("expand", identity.widen(5)),
        ("expand", {"决定": "继续"}),
        ("initial", identity.initial(late=True)),
        ("verify", identity.verdict(1, 4, 5)),
    ]
    confirmed = verifier.run((late,))
    assert not tape.frames and confirmed.people == {1: 1, 2: 2, 3: 1}
    assert identity.TEXT[-1] not in tape.calls[2][1] and identity.TEXT[-1] in tape.calls[-2][1]
    assert "初读结果" not in tape.calls[-2][1]
    split = verifier.withdraw(confirmed, 3)
    assert split.people == {1: 1, 2: 2, 3: 3}
    assert ("event", 3) in split.affected and ("event", 2) not in split.affected
    assert verifier.run((late,)).people == split.people and len(tape.calls) == 7


@pytest.mark.parametrize("missing", [False, True])
def test_case_G03_active_cross_volume_reunion(tmp_path, monkeypatch, missing):
    with arc.source(tmp_path, monkeypatch) as (processes, tape, grant, ledger):
        if missing:
            proposal = arc.proposal((1, 2, 4))
            proposal["缺口"] = ["缺转折"]
            tape.frames = [(("L02", "main"), proposal)]
            result = processes.run(summaries=False)
            (path,) = result.from_event(4)
            assert result.pending and path.missing and path.status == "开放"
            assert not any(link.verified for link in path.links)
            assert [r.data.event for r in path.members] == [1, 2, 4]
            return
        tape.frames = [
            (("L02", "main"), arc.proposal()),
            *arc.review((2, 4), kind="因果"),
            *arc.review((3,), kind="当场听见"),
            (("L02", "merge"), arc.summary(1, 2)),
            *arc.review((1, 2)),
            (("L02", "merge"), arc.summary(3, 4)),
            *arc.review((3, 4)),
            (("L02", "merge"), arc.summary(1, 2)),
        ]
        result = processes.run(focus="双向关系")
        assert not tape.frames
        (path,) = result.from_event(4)
        assert [r.quotes[0].text for r in path.members] == list(arc.TEXT)
        assert [
            (link.data.left, link.data.right, link.data.relation)
            for link in path.links
            if link.verified
        ] == [(2, 4, "cause")]
        assert [r.data.person for r in path.awareness] == [3]
        assert path.disclosures[0].data.claim == "尚未回话"
        assert "书名须隔离" not in tape.calls[0][1] and "书名须隔离" in tape.calls[-1][1]
        assert {
            d.data.object_id
            for d in result.descriptions
            if d.verified and d.data.target == "volume"
        } == {1, 2}
        assert not any(d.verified and d.data.target == "work" for d in result.descriptions)
        assert processes.run(focus="双向关系") == result
        ledger.revoke(grant)
        with pytest.raises(RightsError):
            processes.run(focus="双向关系")


def test_case_G03_active_pro_expansion_bound_to_host(tmp_path, monkeypatch):
    with arc.source(tmp_path, monkeypatch, split=True) as (processes, tape, _, _):
        first = arc.proposal()
        first.update(状态="开放", 联系=[], 获知=[], 成员=first["成员"][:2], 待补段=[3, 4])
        full = arc.proposal() | {"联系": [], "获知": []}
        tape.frames = [
            (("L02", "main"), first),
            (("B03", "L02"), identity.widen(3)),
            (("B03", "L02"), identity.widen(4)),
            (("B03", "L02"), {"决定": "继续"}),
            (("L02", "main"), full),
            (("L02", "main"), full | {"问题": "后事"}),
        ]
        result = processes.run(summaries=False)
        assert not tape.frames and len(result.from_event(2)) == 2
        assert arc.TEXT[-1] not in tape.calls[0][1] and arc.TEXT[-1] in tape.calls[4][1]
        assert processes.run(summaries=False) == result and len(tape.calls) == 6
