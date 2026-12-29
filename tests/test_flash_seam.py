"""Q01. Local T02/T04/D14 replay only. No outgoing job or active registry entry."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.core.material import Citation, Domain, Source, Span
from novel.gateway.dispatch.journal import Saved
from novel.gateway.providers import compile_request
from novel.gateway.providers.response import parse_response
from novel.gateway.schema import ReplyError, ReplySchema
from novel.prompts.compile import Block, CompileError, compile_prompt
from novel.writing.draft import seam
from novel.writing.draft.retry import Continuation
from novel.writing.receive import count
from tests.fixtures.Q01 import seam as case
from tests.test_flash_wire import METER
from tests.test_provider_requests import endpoints as endpoints

pytestmark = pytest.mark.offline


def packet(key, blocks, branch="本次试稿"):
    return compile_prompt(
        replace(case.REQUEST, branch=branch),
        key,
        blocks,
        receiver=case.WHO,
        purpose="writer",
        moment=0,
        cutoff=0,
    )


def playback(wire, text, reason):
    frames = []
    for i, part in enumerate((text[:2], text[2:])):
        row = dict(
            id="replay",
            model=wire.route.model,
            choices=[dict(index=0, delta=dict(content=part), finish_reason=reason if i else None)],
        )
        if i and reason:
            row["usage"] = METER
        frames.append(("data: " + json.dumps(row) + "\n\n").encode())
    if reason:
        frames.append(b"data: [DONE]\n\n")
    return parse_response(wire.route, frames, stream=True, elapsed_ns=1)


def test_case_Q01_echo_depends_on_original_and_final_question(endpoints):
    p = packet(case.KEY, case.BLOCKS)
    wire = compile_request(endpoints, p, stream=True)
    data = json.loads(wire.body)
    assert "tools" not in data and "response_format" not in data
    assert data["max_tokens"] == 16000 and data["thinking"] == {"type": "disabled"}
    assert data["messages"][-1]["content"].endswith(case.BLOCKS[-1].text)
    assert case.ORIGINAL in p.user

    def receive(text):
        response = playback(wire, text, "stop")
        return ReplySchema(case.KEY).receive(p, response.reply, check=lambda x: x == case.ORIGINAL)

    assert receive(case.ORIGINAL).value == case.ORIGINAL
    with pytest.raises(ReplyError):
        receive(case.ORIGINAL.replace("青灯", "红灯"))


def test_case_Q01_only_complete_sentences_survive_local_length_replay(endpoints):
    scene = case.SCENE
    task, voice, place, _, end = case.BLOCKS
    blocks = (
        replace(task, text=scene.instruction("小满")),
        voice,
        place,
        replace(end, text="院门还闭着。"),
    )
    p = packet(scene.key, blocks)
    wire = compile_request(endpoints, p, stream=True)
    text = case.KEPT + "墙根下"

    def saved(fragment, finish):
        reply = playback(wire, fragment, finish)
        return Saved("local", reply.status, scene.key, p.fingerprint, reply)

    broken = saved(text, None)
    assert broken.status == "interrupted" and broken.result.usage is None
    assert not seam.prefix(scene, broken)
    assert not seam.prefix(scene, saved("“风停了。", "length"))
    truncated = saved(text, "length")
    assert truncated.status == "truncated"
    with pytest.raises(ReplyError, match="truncated"):
        ReplySchema(scene.key).receive(p, truncated.result.reply, check=lambda _: True)
    first = seam.prefix(scene, truncated)
    assert first == case.KEPT
    low, high = scene.minimum, scene.maximum
    assert count(case.TAIL) < low and count(first + case.TAIL) == case.SIZE
    next_scene = Continuation(
        1, 1, 2, low, high, "接上本场已写末段", scene.stop, scene.required, scene.freedom
    )
    source = Source(Domain.CANDIDATE, case.BOOK, 1, 1, "本次试稿")
    digest = sha256(first.encode()).hexdigest()
    citation = Citation(source, digest, digest, (Span(1, 0, len(first)),), first, digest)
    suffix = (
        replace(task, text=next_scene.instruction("小满")),
        voice,
        place,
        Block("接缝", first, citation, scope="draft"),
    )
    nxt = packet(next_scene.key, suffix)
    assert nxt.user.endswith(first) and "墙根" not in nxt.user
    assert "只续写" not in nxt.user
    with pytest.raises(CompileError):
        packet(next_scene.key, suffix, branch="另一稿")
    resumed = playback(compile_request(endpoints, nxt, stream=True), case.TAIL, "stop")
    answer = ReplySchema(next_scene.key).receive(nxt, resumed.reply, check=lambda x: x == case.TAIL)
    assert seam.join(scene, first, answer.value) == first + case.TAIL
    with pytest.raises(ValueError):
        seam.join(scene, first, first + answer.value)
