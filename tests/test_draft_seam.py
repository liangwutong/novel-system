"""A length stop can preserve a sentence. Similar prose is not a retransmission."""

from dataclasses import replace

import pytest

from novel.gateway.dispatch.journal import Saved
from novel.gateway.providers.response import Result, Usage
from novel.gateway.schema import Reply
from novel.prompts import RoundKey
from novel.writing.receive import Scene

pytestmark = pytest.mark.offline

SCENE = Scene(1, 1, 1, 12, 50, "抵达", "接账", "两人交账", "地点由主笔决定")


def saved(text):
    usage = Usage(100, 10, 110, None, None, None, None)
    result = Result("truncated", Reply(text, "length"), "ans1", "writer", usage, 1)
    return Saved("a" * 64, "truncated", RoundKey("W04"), "b" * 64, result)


def test_case_D14_seam_keeps_exact_quoted_sentence():
    from novel.writing.draft import seam

    complete = "“走吧！”\r\n沈禾问：“A2号？”\n"
    original = complete + "船夫说：“先别急。账册"
    kept = seam.prefix(SCENE, saved(original))
    assert kept == complete and original[len(kept) :] == "船夫说：“先别急。账册"
    assert seam.join(SCENE, kept, "他把账册递了出去。") == kept + "他把账册递了出去。"


def test_case_D14_seam_only_confirmed_writer_length_stop_can_continue():
    from novel.writing.draft import seam

    item = saved("到了。船夫")
    assert seam.prefix(SCENE, item) == "到了。"
    for other in (
        replace(item, status="revoked"),
        replace(item, key=RoundKey("W04", "trial")),
        replace(item, result=replace(item.result, status="interrupted")),
        replace(item, result=replace(item.result, reply=Reply("到了。", "stop"))),
        replace(item, result=replace(item.result, reply=None)),
    ):
        assert seam.prefix(SCENE, other) == ""


def test_case_D14_seam_unsafe_cuts_and_multiple_answers_restart():
    from novel.writing.draft import seam

    for text in (
        "他读到第2.5行",
        "“问过了。还有",
        "他掏出《谁在那里？》交给",
        "答案一：我到了。",
        "到了。\n版本二：他在",
        "   ",
    ):
        assert seam.prefix(SCENE, saved(text)) == ""
    full = replace(SCENE, minimum=1, maximum=2)
    assert seam.prefix(full, saved("到了。船夫")) == "到了。"
    assert seam.join(full, "到了。", "他接过了账册。") == "到了。他接过了账册。"


def test_case_D14_seam_keeps_deliberate_repetition_rejects_other_answers():
    from novel.writing.draft import seam

    scene = replace(SCENE, minimum=6, maximum=9)
    assert seam.join(scene, "再等等。", "再等等。") == "再等等。再等等。"
    for rest in ("等。", "他终于等来了许川。"):
        assert seam.join(scene, "再等等。", rest) == "再等等。" + rest
    with pytest.raises(ValueError, match="replayed_prefix"):
        seam.join(scene, "再等等。雨小了。", "再等等。雨小了。他终于到了。")
    for rest in ("版本二：他", "", "，。"):
        with pytest.raises(ValueError):
            seam.join(scene, "再等等。", rest)
    assert seam.join(scene, "", "准备交账的是他。") == "准备交账的是他。"
