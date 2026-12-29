"""H12. A held stock belongs to the shared H05 calculation, never to each subtask."""

from dataclasses import replace

import pytest

from novel.planning.bounds import Interval
from novel.planning.design import Trial
from novel.planning.design.protocol import Combined, Proposal
from novel.planning.split.protocol import Node
from tests.test_commission_extract import source as source
from tests.test_design import choice, result
from tests.test_planning_actions import archive as archive
from tests.test_planning_resources import LAYOUT
from tests.test_planning_resources import plan as plan

pytestmark = pytest.mark.offline


def test_case_H12_only_selected_debits_compete_for_the_same_stock(plan):
    from novel.planning.parties import Charge, Matter, Parties, Proof, Question

    j, r, g = plan
    stock = r.Stock("冬批", "东", "张", Interval(5, 5))
    base = r.Resources("D10", "实收32", stocks=(stock,))
    trial = Trial(g, LAYOUT, j.Terms(resources=base))
    records = []
    questions = {}
    for i, name in enumerate(("甲", "乙"), 1):
        m = Matter("许可", name, "船会", "支取", ("三张",))
        records.append(Proof("M1", "授权" + name, m, 1))
        debit = r.Flow(1, None, Interval(3, 3), r.At(i))
        questions[i] = Question("S03", 2, "东", (m,), charges=(Charge("M1", "实收32", debit),))
    p = Parties(questions, tuple(records), trial)
    for i in questions:
        task = Node(i, 20 + i, "P05", dict(卡号="S03"))
        a = p.trial(task, Proposal.model_validate(choice()))
        assert a.seal() and a.check() == a.seal()
    merge = Node(0, 30, "P06", {})

    def route(service, used=(1, 2)):
        return service.trial(merge, Combined.model_validate(result(used)))

    assert not route(p).check()
    assert route(p, (2,)).check()
    assert route(p, (1, 2)).seal() == route(p, (2, 1)).seal()

    def balance(amount):
        t = j.Terms(resources=replace(base, stocks=(replace(stock, initial=amount),)))
        return replace(p, schedule=replace(trial, terms=t))

    assert not route(balance(Interval(4, 9))).check()
    enough = route(balance(Interval(6, 9)))
    assert enough.check() == enough.seal() and enough.seal() != route(p).seal()
    assert not route(replace(p, schedule=None)).check()
