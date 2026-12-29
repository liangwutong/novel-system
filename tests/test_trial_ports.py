"""Only the registered trials can approve and process branch-local material."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.gateway.dispatch import DispatchError, _review_required
from novel.prompts import RoundKey
from tests.test_gateway_approval import BASIS, LIMITS, request
from tests.test_writing_receive import api as api
from tests.test_writing_receive import setup as setup

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "card,mode,purpose",
    [("P08", "trial", "planning"), ("V02", "trial", "review"), ("V01", "merge", "summary")],
)
def test_case_T05_trial_and_merge_have_no_external_or_tool_rights(card, mode, purpose):
    job = SimpleNamespace(
        schema=SimpleNamespace(key=RoundKey(card, mode)),
        request=request(1),
        purpose=purpose,
        stream=False,
        tools=(),
        external=None,
    )
    assert _review_required(job) is False
    for field, value in (
        ("external", object()),
        ("tools", ("查本书",)),
        ("purpose", "writer"),
        ("stream", True),
    ):
        with pytest.raises(DispatchError):
            _review_required(SimpleNamespace(**(vars(job) | {field: value})))


def test_case_T11_trial_approval_cannot_cross_a_named_branch(setup):
    gateway, prepare, _, _ = setup("plain")
    target = prepare().job
    with pytest.raises(DispatchError, match="review_scope"):
        gateway.approval.prepare(
            gateway, replace(request(1), branch="另一支"), (target,), limits=LIMITS, basis=BASIS
        )
    assert gateway.approval.prepare(
        gateway,
        replace(request(1), branch=target.request.branch),
        (target,),
        limits=LIMITS,
        basis=BASIS,
    )


def test_case_J06_messages_keep_order_listener_and_source_in_the_pair():
    from novel.planning.chapter.protocol import Message
    from novel.planning.trial.feasibility import audience

    def model(who):
        return SimpleNamespace(
            场次与候选材料编号=[
                SimpleNamespace(
                    候选材料号=["M1", "A1"],
                    新消息=[Message(听者=[who], 来源="M1", 可说范围="开船延后一日")],
                )
            ]
        )

    assert audience(model("实体1")) != audience(model("实体2"))
    assert audience(model("读者"))[1] == ((("读者",), "开船延后一日", "M1"),)
