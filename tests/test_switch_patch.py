"""N11. A switched proposal keeps the identities of the immutable plan and untouched neighbors."""

import pytest

from novel.planning.actions import Action, ResultRef
from novel.planning.book.protocol import Proposal as Book
from novel.planning.impact import Index
from novel.planning.volume.protocol import Proposal as Volume
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import source as source
from tests.test_planning_actions import step
from tests.test_planning_book import plan

pytestmark = pytest.mark.offline


def graph(archive, proposal):
    api, svc, receipt = archive
    return svc.db.read(
        lambda c: api.build(
            c, receipt.actual, 7, proposal.actions(), near=range(1, len(proposal.actions()) + 1)
        )
    )


def method(action, description, **other):
    return action.model_copy(
        update=dict(行动=action.行动.model_copy(update={"描述": description}), **other)
    )


def window():
    a = step("借纸")
    a["依据"] = ["拟议"]
    a["可改范围"]["可变处"] = "可撤销"
    return Volume.model_validate(
        dict(
            真实起点=dict(来源="末场", 收据="22", 依据记录=[1], 依据原句=["账册已交。"]),
            本卷问题与各方选择=dict(问题="核验旧账", 各方=[]),
            近期行动=[
                dict(章号=1, 有序行动=[step("取账")], 承接=[]),
                dict(
                    章号=2,
                    有序行动=[a, step("查验2", routes=[["记录1"]])],
                    承接=[dict(责任号=2, 行动="查验2")],
                ),
                dict(章号=3, 有序行动=[step("查验3")], 承接=[]),
            ],
            远期条件=[],
            私有披露安排=[],
            预期卷末=dict(阶段结果=["核实旧账"], 未完目标=[], 后续可用条件=[]),
        )
    )


def test_case_N11_trimmed_window_keeps_unrelated_ids_and_rebuilds_exact_edges(archive):
    from novel.planning.switch.patch import apply

    p = window()
    g = graph(archive, p)
    tail = p.model_copy(update={"近期行动": p.近期行动[1:]})
    replacement = method(g.actions[3], "沈禾对着许川手里的账册核验第二行", 前提=[])
    q, h = apply(tail, g, {(7, 3): replacement, (42, 1): None})
    assert h.snapshot == g.snapshot and h.version == g.version and h.digest != g.digest
    assert h.actions[1] == g.actions[1] and h.actions[4] == g.actions[4]
    assert q.actions() == (g.actions[2], replacement, g.actions[4])
    assert q.近期行动[0].承接 == p.近期行动[1].承接
    assert g.reverse[1] == ((3, 1, 1),) and 1 not in h.reverse
    assert g.actions[3] == tail.actions()[1] and g.actions[3].前提
    assert apply(q, h, {(6, 3): replacement}) == (q, h)
    with pytest.raises(ValueError):
        apply(tail, g, {(7, 1): replacement})


def test_case_N11_cancel_leaves_a_hole_without_binding_its_results_or_renumbering(archive):
    from novel.planning.switch.patch import apply

    p = window()
    g = graph(archive, p)
    q, h = apply(p, g, {(7, 2): None})
    assert tuple(h.actions) == (1, 3, 4) and q.actions() == tuple(h.actions.values())
    assert h.actions[3] == g.actions[3] and h.digest != g.digest
    assert all(r.action != 2 for r in h.outcomes) and 2 not in h.order and 2 not in h.routes
    assert 2 not in h.by_actor["实体1"] and 2 not in h.pending
    new = method(h.actions[4], "改在账房里查验")
    q2, h2 = apply(q, h, {(7, 4): new})
    assert tuple(h2.actions) == (1, 3, 4) and q2.actions()[-1] == new
    with pytest.raises(ValueError):
        apply(p, g, {(7, 3): None})
    dependent = Action.model_validate(step("查验3", routes=[["结果:借纸:1"]]))
    with pytest.raises(ValueError):
        apply(p, g, {(7, 2): None, (7, 4): dependent})
    with pytest.raises(ValueError):
        apply(q, h, {(7, 2): g.actions[2]})


def test_case_N11_equivalent_results_stop_but_a_witness_across_volumes_still_needs_review(archive):
    from novel.planning.switch.patch import apply, propagate

    raw = plan()
    a = step("交账", deadline="第1章")
    b = step("追问", routes=[["结果:交账:1", "记录1"], ["结果:交账:2"]])
    b["前提"][0][0]["条件"] = "本人见证"
    d = step("查凭据", routes=[["结果:交账:2"]])
    raw["分卷草案"][0]["关键行动"] = [a]
    raw["分卷草案"].append(
        dict(
            raw["分卷草案"][0],
            首章=2,
            末章=3,
            关键行动=[b, d, step("归档", routes=[["结果:追问:1"]])],
        )
    )
    p = Book.model_validate(raw)
    g = graph(archive, p)
    index = Index((g,))
    new = method(g.actions[1], "先约对方再交账")
    patches = {(7, 1): new}
    q, h = apply(p, g, patches)
    assert q.分卷草案[0].关键行动[0] == new and q.分卷草案[1] == p.分卷草案[1]
    assert h.routes[2] == g.routes[2] and propagate(index, patches) == ((7, 2),)
    assert h.reverse[ResultRef(g.snapshot.book_id, 7, 1, 2)] == ((2, 2, 1), (3, 1, 1))
    with pytest.raises(ValueError):
        apply(p, g, {(7, 1): None})
    other = new.model_copy(update={"执行者": ["实体2"]})
    assert propagate(index, {(7, 1): other}) == ((7, 2), (7, 3))
    # Hypothetical downstream signatures, independently of F01's permission to propose them.
    outputs = list(new.预期结果)
    outputs[1] = outputs[1].model_copy(update={"受众": []})
    patches[7, 1] = new.model_copy(update={"预期结果": outputs})
    assert propagate(index, patches) == ((7, 2), (7, 3))
    with pytest.raises(ValueError, match="action_cycle"):
        apply(
            p,
            g,
            {
                (7, 1): Action.model_validate(
                    step("交账", deadline="第1章", routes=[["结果:归档:1"]])
                )
            },
        )
