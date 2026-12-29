"""E08. An estimate cannot veto a lock. Forged actuals and schedules still fail."""

from dataclasses import replace

import pytest

from novel.planning import bounds

pytestmark = pytest.mark.offline


def test_case_E08_actual_sixth_chapter_does_not_force_cuts():
    from novel.commit.preflight.constraints import decide, verify
    from tests.test_action_lengths import rule

    layout = bounds.Layout(
        (6, 8),
        (bounds.Interval(1800),) * 8,
        (bounds.Interval(),) * 2,
        book=bounds.Interval(0, 20000),
    )
    from novel.core.material import Versions

    s = Versions("书", "当前", 1, 5, 6, 3, 1, 1, 1)
    p = bounds.Problem(
        s,
        3,
        "a" * 64,
        "锁章",
        "6",
        layout,
        (2700,) * 5,
        "正文1",
        3200,
        "b" * 64,
        (bounds.Span(1, 0, 6, 6, "实际"),),
        (),
        ((1, 6),),
        (),
        (),
        (),
        length_rules=(rule(4, "全书正文", high=20000), rule(7, "每章正文", low=1800)),
    )
    accepted = decide(p, 1)
    assert accepted.status == "可行"
    verify(p, 1, accepted.proof)
    assert accepted.proof["words"] == (*p.locked, 3200, 1800, 1800)
    for i in (0, 5, 7):
        bad = list(accepted.proof["words"])
        bad[i] += 1
        with pytest.raises(ValueError):
            verify(p, 1, dict(accepted.proof, words=tuple(bad)))
    loose = replace(
        p,
        layout=replace(layout, book=bounds.Interval(), target=20000),
        length_rules=p.length_rules[1:],
    )
    soft = decide(loose, 1)
    assert soft.status == "可行" and soft.proof["words"] == (*p.locked, 3200, 1800, 1800)
    verify(loose, 1, soft.proof)
    with pytest.raises(ValueError):
        verify(p, 1, soft.proof)
    with pytest.raises(ValueError):
        verify(loose, 1, dict(soft.proof, words=(*p.locked, 3200, 1700, 1900)))
    fixed = replace(p, candidate=2900)
    proof = decide(fixed, 1).proof
    assert proof["limits"] == ((4, "全书正文", None, 20000), (7, "每章正文", 1800, None))
    assert proof["counter"] == "正文1"
    verify(fixed, 1, proof)
    for data in (dict(positions=(7,)), dict(counter="空白计入"), dict(limits=proof["limits"][1:])):
        with pytest.raises(ValueError):
            verify(fixed, 1, dict(proof, **data))
    assert decide(replace(loose, coupled=("共用路程",)), 1).status == "待算"
    assert decide(replace(loose, missing=("未核落点",)), 1).status == "待算"
