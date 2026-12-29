"""N08. The blind order, the spoken context and the source range are independent."""

from types import SimpleNamespace

import pytest

from tests.test_reading_flow import ballot, request
from tests.test_scene_evidence import candidate

pytestmark = pytest.mark.offline


def test_case_N08_reverse_order_tie_misquote_and_loss():
    from novel.prompts.compile.model import canonical
    from novel.verify.reading.protocol import choose, parse

    original = "他低声道。没人回答。"
    replacement = "沈禾低声道。没人回答。"
    for pair, swap in (((original, replacement), False), ((replacement, original), True)):
        answer = ballot(*pair)

        def decision(raw, pair=pair, swap=swap):
            return choose(parse("W05", canonical(raw)), pair, swap)

        assert decision(answer) == "verify"
        assert decision(dict(answer, 甲引句="低声道。", 乙引句="没人回答。")) == "original"
        assert decision(dict(answer, 决定="均可")) == "original"
        for loss in ("声音", "承诺强度", "所知", "未能确认"):
            assert decision(ballot(*pair, loss=loss)) == "original"
        with pytest.raises(ValueError, match="wrong_reading_quote"):
            decision(dict(answer, 甲引句=pair[1]))


def test_case_N08_locate_one_verified_ambiguity_not_a_refrain_or_unseen_paragraph(tmp_path):
    from novel.verify.reading import materials
    from novel.verify.reading.protocol import Try

    line = "灯灭了。风停了。"
    text = "\n".join(
        (
            line,
            line,
            "沈禾翻开原账册。他查清1号船已靠过岸，便合了账册。",
            "“灯灭了。风停了。”",
            "“灯灭了。风停了。”",
            "他走远了。",
        )
    )
    doc = candidate(tmp_path, 1, text)
    agg = SimpleNamespace(candidate=doc, digest="one", changes=(), doubts=())
    report = SimpleNamespace(
        aggregate=agg, passed=True, verdict=SimpleNamespace(逐项裁定=()), questions=(), decisions=()
    )
    check = SimpleNamespace(passed=True, candidate=doc, internal=(), extract="one")
    topic = materials.focus(report, check)
    assert topic.kind == "重复" and topic.anchor.spans[0].paragraph == 2
    check.internal = (SimpleNamespace(retained=True, citations=(topic.anchor,)),)
    assert materials.focus(report, check) is None

    def doubt(n, t):
        return SimpleNamespace(
            item=SimpleNamespace(可能所指=["沈禾", "许川"], 所疑="他是哪一位？"),
            source=doc.version.locate(n, t).unique(),
        )

    agg.doubts = (doubt(6, "他走远了。"), doubt(3, "他查清1号船"))
    check.internal = ()
    first = materials.focus(report, check)
    assert first.kind == "指代" and first.anchor == agg.doubts[1].source
    ask = request()
    for q in [ask["原句"], *ask["前后依据"], ask["最小范围"]]:
        q["段号"] = 3
    assert materials.diagnose(agg, first, Try(**ask)) == "trial"
    with pytest.raises(ValueError, match="outside_reading"):
        materials.diagnose(agg, first, Try(**dict(ask, 前后依据=[dict(段号=6, 引句="他走远了。")])))
    agg.changes = (
        SimpleNamespace(
            source=doc.version.locate(6, "他走远了。").unique(),
            item=SimpleNamespace(种类="移动", 附项=SimpleNamespace(动作="离场")),
        ),
    )
    assert materials.window(agg, first) == (2, 6)


def test_case_N08_elastic_reading_trial_ignores_exhausted_scene_estimate(tmp_path):
    from dataclasses import replace

    from novel.verify.reading import materials
    from novel.verify.reading.protocol import Try
    from tests.test_revise_patch import _case

    sentence = "沈禾翻开原账册。他查清1号船已靠过岸，便合了账册。"
    report, _, scene = _case(tmp_path, (sentence,), areas=())
    q = report.aggregate.candidate.version.locate(1, "他查清1号船").unique()
    topic = materials.Focus("指代", "谁在查验", q)
    original = SimpleNamespace(
        scene=replace(scene, minimum=1, maximum=2), job=SimpleNamespace(viewpoint="沈禾")
    )
    area = materials.area(report, original, 1, topic, Try(**request()))
    assert "凑字" in area.blocks()[1].text
    out = materials.patch.splice(area, report.aggregate.candidate, "沈禾查清1号船已靠过岸，")
    assert out == sentence.replace("他查清", "沈禾查清")
