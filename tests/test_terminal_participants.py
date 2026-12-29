"""E07. The author of an explicit action cannot be a bystander sharing the same quote."""

from types import SimpleNamespace

import pytest

from novel.core.material import Span
from novel.memory import transfer
from novel.planning.actions import Action
from novel.verify import extract
from tests import test_transfer as data
from tests.test_planning_actions import step
from tests.test_terminal_protocol import _assess, answer

pytestmark = pytest.mark.offline


def _case(tmp_path, line, who, what):
    event = data.action(line, who, what, "敲响", "响了")
    page = data.page(tmp_path, transfer, [event])
    doc = SimpleNamespace(version=page.version, text=line, chapter=1)
    span = Span(1, 0, len(line))
    aggregate = extract.Aggregate(doc, (span,), page.changes, (), (), "a" * 64)
    action = step("敲钟", deadline="第1章", result=("敲响",))
    action["对象"] = ["实体2"]
    action["预期结果"][0].update(对象=["实体2"], 受众=[], 完成标准="沈禾敲响铜钟。")
    approved = Action.model_validate(action)
    memory = SimpleNamespace(
        records=(
            SimpleNamespace(subject=1, name="沈禾", state="待办"),
            SimpleNamespace(subject=2, name="铜钟", state="已核"),
        )
    )
    packet = SimpleNamespace(
        aggregate=aggregate,
        coverage={1: span},
        sources={"本稿": {1: line}},
        plan=SimpleNamespace(graph=SimpleNamespace(memory=memory)),
        basis=transfer.Basis("舟", {}, (), (), ()),
        requirements={},
        own={"行动1结果1": (approved, approved.预期结果[0])},
        changes={1: page.changes[0]},
        credits=(),
        permit=SimpleNamespace(chapter=1, requirements=()),
    )
    raw = answer(packet)
    row = raw["自拟结果"][0]
    row["谁做了什么"][0].update(动作="敲响")
    row["产生什么后果"] = "钟响了。"
    return packet, raw


@pytest.mark.parametrize(
    ("line", "who", "what"),
    [
        ("船夫敲响铜钟。", "船夫", "铜钟"),
        ("沈禾望着船夫敲响铜钟。", "船夫", "铜钟"),
        ("沈禾放下铜钟，敲响木鱼。", "沈禾", "木鱼"),
    ],
)
def test_case_E07_reject_another_actor_or_object_even_when_both_names_occur(
    tmp_path, line, who, what
):
    packet, raw = _case(tmp_path, line, who, what)
    with pytest.raises(ValueError, match="unknown_participant"):
        _assess(packet, raw)


def test_case_E07_unique_commission_name_is_identity_evidence_only(tmp_path):
    packet, raw = _case(tmp_path, "沈禾敲响铜钟。", "沈禾", "铜钟")
    assert _assess(packet, raw) == "passed"
    memory = packet.plan.graph.memory
    memory.records += (SimpleNamespace(subject=3, name="沈禾", state="已核"),)
    with pytest.raises(ValueError, match="unknown_participant"):
        _assess(packet, raw)
    memory.records = ()
    with pytest.raises(ValueError, match="unknown_participant"):
        _assess(packet, raw)
    assert _assess(packet, answer(packet, "evidence")) == "evidence"
