"""N01. A receipt needs a single identifiable occurrence, not the first matching spelling."""

from types import SimpleNamespace

import pytest

from novel.commit.publish import entities
from novel.memory import transfer
from novel.verify.extract import Located
from novel.verify.extract.protocol import Doubt
from tests.test_candidate_extract import quote
from tests.test_transfer import item, page

pytestmark = pytest.mark.offline
RESULT = "许川当场接过原账册"
LINE = f"沈禾把原账册递给许川，{RESULT}。"
ROLES = {"交出方": {"实体1"}, "接收方": {"拟议人物:许川"}, "对象": {"实体2"}}


def record(tmp_path, line, accounts):
    event = item(line)
    event["感知者"] = [
        dict(原称=name, 所见所闻=text)
        for name, text in zip(("沈禾", "许川"), accounts, strict=False)
    ]
    return page(tmp_path, transfer, [event], branch=None)


def test_case_N01_joint_receipt_identifies_only_the_observed_result(tmp_path):
    doc = record(tmp_path, LINE, (RESULT, RESULT))
    (row,) = doc.changes
    rows = ((1, "change", row),)
    approved = {row.key: ROLES}
    _, proof, people = entities.links(rows, approved)
    assert entities.links(rows, {})[2] == people
    for role, name in (("接收方", "许川"), ("对象", "原账册")):
        first, last = doc.version.locate(1, name).candidates
        assert ROLES[role] == proof[last.spans].keys()
        assert not proof.get(first.spans)
        assert (1, "提及", name, first.spans, "", "", "") in people
        assert (1, role, name, last.spans, "", "", "") in people
    assert not entities.links(rows, {})[1]
    doubt = Doubt(所疑="接收者身份待核", 可能所指=["渡口来客"], 引句=[quote(RESULT)])
    uncertain = Located((1, 1), doubt, (doc.version.locate(1, RESULT).unique(),))
    _, proof, _ = entities.links((*rows, (2, "doubt", uncertain)), approved)
    assert all(not proof.get(q.spans) for q in row.mentions if q.quote in ("许川", "原账册"))


@pytest.mark.parametrize(
    ("line", "accounts"),
    [
        (LINE, (RESULT,)),
        (LINE.replace("当场", "没"), ("许川没接过原账册",) * 2),
        (LINE, (RESULT, "许川拿到了原账册")),
        (LINE, ("许川拿到了原账册",) * 2),
        (f"两个同名的许川站在渡口，沈禾交出原账册，{RESULT}。", (RESULT, RESULT)),
        (f"沈禾把原账册递给另一个许川，{RESULT}。", (RESULT, RESULT)),
        (f"{LINE}{RESULT}。", (RESULT, RESULT)),
    ],
)
def test_case_N01_no_anchor_or_ambiguous_recipient_stays_unbound(
    tmp_path, line, accounts, monkeypatch
):
    if "没接过" in line:
        from novel.verify.extract import evidence

        # The normal V01 path parks this contradiction. Inject a missed denial
        # independently so the E09 role locator must still reject the same line.
        assert not record(tmp_path / "normal", line, accounts).changes
        with monkeypatch.context() as fault:
            fault.setattr(evidence, "uncertainty", lambda *args, **kwargs: None)
            (row,) = record(tmp_path / "missed", line, accounts).changes
    else:
        (row,) = record(tmp_path, line, accounts).changes
    _, proof, people = entities.links(((1, "change", row),), {row.key: ROLES})
    assert not any("拟议人物:许川" in keys for keys in proof.values())
    assert (1, "接收方", "许川", None, "", "", "") in people


def test_case_N01_offer_alone_cannot_prove_the_receipt(tmp_path):
    doc = record(tmp_path, LINE, (RESULT, RESULT))
    (row,) = doc.changes
    act = SimpleNamespace(
        变化序号=[1], 执行者=["实体1"], 接收者=["拟议人物:许川"], 对象="实体2", 动作="递给"
    )
    report = SimpleNamespace(逐项=[SimpleNamespace(谁做了什么=[act])], 自拟结果=[])
    state = SimpleNamespace(
        review=SimpleNamespace(aggregate=doc), terminal=SimpleNamespace(decision=report)
    )
    assert not entities.bindings(state)[row.key]
    act.动作 = "接过"
    assert entities.bindings(state)[row.key]["接收方"] == ROLES["接收方"]


@pytest.mark.parametrize(
    "line",
    [
        "沈禾把原账册递到许川手里，许川当面接过。",
        "沈禾将原账册交给许川。许川收下了。",
    ],
)
def test_case_N01_direct_receipt_with_implicit_object(tmp_path, line):
    doc = record(tmp_path, line, ())
    (row,) = doc.changes
    rows = ((1, "change", row),)
    first, last = doc.version.locate(1, "许川").candidates
    _, proof, people = entities.links(rows, {row.key: ROLES})
    assert not proof.get(first.spans)
    assert proof[last.spans].keys() == ROLES["接收方"]
    assert (1, "接收方", "许川", last.spans, "", "", "") in people
    assert not entities.links(rows, {})[1]
    doubt = Doubt(所疑="同名待辨", 可能所指=["另一名来客"], 引句=[quote(last.quote)])
    unsure = Located((1, 1), doubt, (last,))
    assert not entities.links((*rows, (2, "doubt", unsure)), {row.key: ROLES})[1].get(last.spans)


@pytest.mark.parametrize(
    "line",
    [
        "沈禾把原账册递到另一个许川手里，许川当面接过。",
        "沈禾把原账册递到许川手里，许川没接过。",
        "听闻沈禾把原账册递到许川手里，许川当面接过。",
        "沈禾把原账册递到许川手里，许川当面接过另一件物品。",
        "沈禾把原账册递到许川手里，许川当面接过，又接过一份副本。",
        "沈禾把原账册递到许川手里，许川示意旁人接过。",
    ],
)
def test_case_N01_unproved_elision_keeps_recipient_unbound(tmp_path, line, monkeypatch):
    from novel.verify.extract import evidence

    # Even if V01 misses the disputed claim, do not guess which mention received the item.
    monkeypatch.setattr(evidence, "uncertainty", lambda *args, **kwargs: None)
    (row,) = record(tmp_path, line, ()).changes
    _, proof, people = entities.links(((1, "change", row),), {row.key: ROLES})
    assert not any("拟议人物:许川" in keys for keys in proof.values())
    assert (1, "接收方", "许川", None, "", "", "") in people
