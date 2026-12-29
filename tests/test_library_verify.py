"""G02. The stored source is a self-authored scene fixture. Decisions never enter initial reading."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, RightsError, Rule, Window
from tests.test_commission_extract import meter, verify_flash
from tests.test_gateway_approval import digest, encode
from tests.test_library_scenes import mark, piece, workspace

pytestmark = pytest.mark.offline
TEXT = (
    "罗七问栈主：“船呢？”",
    "罗五拿起船桨。",
    "店伙转述，说罗七就是阿冬。",
    "阿冬放下竹篙。",
    "栈主指着罗七说：“阿冬是他的小名。”",
)
REVIEW = Receiver("L03", "deepseek", "cn", 0, False, False)
EARLY = Window(1, 0, 4, len(TEXT[3]))
ALL = Window(1, 0, 5, len(TEXT[4]))


def observation(n, name, kind="原称", *, to="", heard=()):
    return dict(
        原称=name,
        在场者=[name],
        听者=list(heard),
        性质=kind,
        所指=to,
        行动="现场记录",
        当时可知="转述" if kind == "转述" else "现场",
        依据=mark(TEXT[n - 1], n),
    )


def initial(*, late=False, missing=()):
    rows = [
        observation(1, "罗七"),
        observation(2, "罗五"),
        observation(3, "罗七", "转述", to="阿冬"),
        observation(4, "阿冬"),
    ]
    if late:
        rows.append(observation(5, "罗七", "明确指认", to="阿冬"))
    return dict(观察=rows, 缺段=list(missing))


def verdict(*lines, status="可采用", revision=(), identity="同人"):
    return dict(
        候选号=1,
        结论=status,
        身份=identity if status == "可采用" else "待辨",
        牵连项=list(revision),
        依据=[mark(TEXT[i - 1], i) for i in lines],
        修订=[mark(TEXT[i - 1], i) for i in revision],
        仍缺="缺少第二处依据" if status == "依据不足" else "",
    )


class Replies:
    def __init__(self, runtime):
        self.runtime = runtime
        self.calls = []
        self.frames = []

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        req = json.loads(raw)
        card = req["locator"]["card"]
        mode = req["locator"]["mode"]
        stage, answer = self.frames.pop(0)
        assert stage == ("expand" if card == "B03" else mode)
        limit = {"B03": 4000, "L03": 8000, "L07": 16000}[card]
        user = verify_flash(req, limit, thinking=card != "B03")["messages"][-1]["content"]
        self.calls.append((stage, user))
        return (
            encode(
                dict(
                    id="synthetic",
                    model="deepseek-flash",
                    usage=meter(200, 100),
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(role="assistant", content=encode(answer).decode()),
                        )
                    ],
                )
            ),
        )


@pytest.fixture
def setup(tmp_path):
    from novel.library.scenes import Scenes
    from novel.library.verify import Verifier

    with workspace(tmp_path, chapters=TEXT) as (args, scene_replies, ledger):
        gw, prepared, grant, author = args
        grant = replace(
            grant,
            name="同一标注修订",
            rules=grant.rules + tuple(Rule(a, ALL, REVIEW) for a in (Action.ANNOTATE, Action.SEND)),
        )
        ledger.issue(grant)
        for text, name in zip(TEXT, ("罗七", "罗五", "", "阿冬", ""), strict=True):
            action = (
                dict(
                    号=1,
                    接前号=0,
                    行动者=1,
                    原称=name,
                    对象="渡口",
                    问题="过河",
                    所求="",
                    限制="",
                    选择="去渡口",
                    性质="行动",
                    结果="停步",
                    未完=False,
                    引证=mark(text),
                )
                if name
                else None
            )
            scene_replies.frames.append(
                dict(场景=[piece(text, actor=name, action=action)], 待辨=[])
            )
        scenes = Scenes(gw, prepared, grant, author)
        assert not scenes.run().gaps
        replies = Replies(gw.service.runtime)
        config = load_config(tmp_path / "run.toml", base=tmp_path / "base.toml", environ={})
        second = replay_gateway(config, gw.service, gw.authority, replay=replies)
        yield Verifier(scenes, REVIEW, gateway=second), prepared.version, replies, ledger, grant


def pair(
    version,
    visible=ALL,
    *,
    kind="身份",
    left=("name", 1),
    right=("name", 3),
    bounds=None,
    missing=(),
):
    from novel.library.verify import Item

    return Item(version, kind, left, right, visible, bounds or visible, missing)


def test_case_G02_initial_blind_to_titles_future_and_candidate(setup):
    service, version, r, ledger, grant = setup
    auto = service.candidates(cutoff=4)
    assert any(i.kind == "身份" and (i.left, i.right) == (("name", 1), ("name", 2)) for i in auto)
    assert all(i.bounds.last <= 4 for i in auto)
    item = pair(version, EARLY)
    r.frames = [("initial", initial()), ("verify", verdict(1, 3, 4))]
    audit = service.run((item,))
    assert audit.pending and not audit.approved and audit.people[1] != audit.people[3]
    first, compare = (body for _, body in r.calls)
    for body in (first, compare):
        assert "标题藏有后卷秘密" not in body and TEXT[-1] not in body
    assert "候选索引" not in first and "初读结果" not in first and "明确指认" not in first
    assert "候选索引" in compare and "初读结果" in compare and "转述" in compare
    assert service.run((item,)) == audit and len(r.calls) == 2
    ledger.revoke(grant)
    with pytest.raises(RightsError):
        service.run((item,))


def test_case_G02_retract_occurrence_does_not_rewrite_neighbor(setup):
    from novel.library.evidence import Description, Member, Quote, Record

    service, version, r, _, _ = setup
    case = pair(version)
    r.frames = [("initial", initial(late=True)), ("verify", verdict(1, 4, 5))]
    result = service.run((case,))
    assert result.people == {1: 1, 2: 2, 3: 1} and len(result.approved) == 1
    a = Quote(version, 4, TEXT[3])
    b = Quote(version, 2, TEXT[1])
    related = (
        Record(7, Member(process=1, position=1, scene=4, event=3), (a,)),
        Record(8, Member(process=2, position=1, scene=2, event=2), (b,)),
        Record(
            9,
            Description(target="member", object_id=7, search="交谈", voice="短句", revision="一"),
            (a,),
        ),
    )
    restored = service.withdraw(result, 3, related=related)
    assert restored.people == {1: 1, 2: 2, 3: 3}
    assert {("event", 3), ("member", 7), ("description", 9), ("vector", 9)} <= set(
        restored.affected
    )
    assert ("event", 2) not in restored.affected and ("member", 8) not in restored.affected
    assert service.run((case,)).people == restored.people and len(r.calls) == 2


def test_case_G02_hearsay_does_not_assign_hearer(setup):
    service, version, r, _, _ = setup
    guessed = pair(version, EARLY, kind="获知", left=("event", 1), right=("name", 2))
    observations = initial()
    observations["观察"][2] = observation(3, "罗七", "转述", heard=("罗五",))
    r.frames = [("initial", observations), ("verify", verdict(1, 2, 3, identity="非身份"))]
    review = service.run((guessed,))
    assert review.pending and not review.approved


def test_case_G02_revision_rechecks_only_changed_candidate(setup):
    service, version, r, _, _ = setup
    first = pair(version)
    second = pair(version, right=("name", 2))
    r.frames = [
        ("initial", initial(late=True)),
        ("verify", verdict(1, 4, 5)),
        ("initial", initial(late=True)),
        ("verify", verdict(1, 2, status="修改后再核", revision=(2,))),
        ("verify", verdict(1, 2, status="依据不足")),
    ]
    result = service.run((first, second))
    assert len(result.approved) == len(result.pending) == 1 and result.people[2] == 2
    assert len(r.calls) == 5 and "修订" in r.calls[-1][1]
    assert service.run((first, second)) == result and len(r.calls) == 5


def widen(n):
    return dict(决定="扩读原作", 候选号=1, 起段=n, 止段=n, 所缺="前因", 用途="辨明说话人")


def test_case_G02_B03_same_edition_and_expand_before_formal(setup):
    service, version, r, _, _ = setup
    item = pair(
        version, Window(2, 0, 4, len(TEXT[3])), left=("name", 2), bounds=ALL, missing=(1, 5)
    )
    r.frames = [
        ("expand", widen(1)),
        ("expand", widen(5)),
        ("expand", dict(决定="继续")),
        ("initial", initial(late=True)),
        ("verify", verdict(2, 4, status="依据不足")),
    ]
    assert service.run((item,)).pending
    for stage, body in r.calls[:3]:
        assert stage == "expand" and all(q not in body for q in TEXT)
        assert "罗七" not in body and "候选索引" not in body and "标题" not in body
    assert all(q in r.calls[3][1] for q in TEXT)


def test_case_G02_wrong_edition_and_late_endpoint_are_blocked(setup):
    service, version, r, _, _ = setup
    for item in (pair("0" * 64), pair(version, Window(1, 0, 2, len(TEXT[1])))):
        with pytest.raises(RightsError):
            service.run((item,))
    assert not r.calls


def test_case_G02_initial_gap_expands_then_restarts_without_seeding(setup):
    service, version, r, _, _ = setup
    r.frames = [
        ("initial", initial(missing=(5,))),
        ("expand", widen(5)),
        ("expand", dict(决定="继续")),
        ("initial", initial(late=True)),
        ("verify", verdict(1, 4, 5)),
    ]
    result = service.run((pair(version, EARLY, bounds=ALL),))
    assert result.approved[0].window == ALL
    assert TEXT[-1] not in r.calls[0][1] and TEXT[-1] in r.calls[3][1]
    assert all("初读结果" not in r.calls[n][1] for n in (0, 3))


def test_case_G02_B03_returned_or_missing_never_enters_formal(setup):
    service, version, r, _, _ = setup
    item = pair(version, EARLY, bounds=ALL, missing=(5,))
    decline = dict(决定="退回", 受影响的事="缺证", 依据="范围打断")
    r.frames = [("expand", decline), ("expand", dict(决定="继续"))]
    result = service.run((item, replace(item, right=("name", 2))))
    assert [f.reason for f in result.pending] == ["returned", "insufficient"]
    assert len(r.calls) == 2 and not result.approved


def test_case_G02_partial_line_cutoff_and_unsupported_claim(setup):
    service, version, r, _, _ = setup
    case = pair(version, Window(1, 0, 4, 1), right=("name", 2))
    rows = initial()
    rows["观察"] = rows["观察"][:2]
    r.frames = [("initial", rows), ("verify", verdict(1, 2, identity="异人"))]
    result = service.run((case,))
    assert result.people == {1: 1, 2: 2} and len(result.approved) == 1
    assert all(TEXT[3] not in body for _, body in r.calls)
    wrong = initial()
    wrong["观察"][0]["依据"]["原句"] = "不存在的晚证"
    r.frames = [("initial", wrong)]
    assert service.run((pair(version, EARLY),)).pending[0].reason == "unresolved_quote"
    assert len(r.calls) == 3


def test_case_G02_interrupt_after_initial_commit_resumes_only_comparison(setup):
    from novel.core.runtime import Phase

    service, version, r, _, _ = setup
    clock = r.runtime.clock
    case = pair(version)
    r.frames = [("initial", initial(late=True)), ("verify", verdict(1, 4, 5))]

    def stop(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "dispatch":
            raise InterruptedError("post_commit")

    clock.pause = stop
    with pytest.raises(InterruptedError, match="post_commit"):
        service.run((case,))
    assert len(r.calls) == 1
    clock.pause = lambda event: None
    assert service.run((case,)).approved and len(r.calls) == 2
    assert not service.gw.service.recover().ready


def test_case_G02_non_identity_records_need_specific_evidence(setup):
    service, version, r, _, _ = setup
    order = pair(version, EARLY, kind="因果", left=("event", 1), right=("event", 2))
    boundary = pair(version, EARLY, kind="边界", left=("scene", 1), right=("scene", 2))
    r.frames = [("initial", initial()), ("verify", verdict(1, 2, identity="非身份"))] * 2
    result = service.run((order, boundary))
    assert [a.item for a in result.approved] == [boundary]
    assert [p.item for p in result.pending] == [order]


def test_case_G02_conflicting_identity_links_do_not_silently_merge(setup):
    service, version, r, _, _ = setup
    # Near actions only nominate a pair. Reading the proposal cannot itself merge it.
    assert any((a.left, a.right) == (("name", 2), ("name", 3)) for a in service.candidates())
    assert not r.calls
    r.frames = [
        ("initial", initial()),
        ("verify", verdict(1, 4, identity="异人")),
        ("initial", initial(late=True)),
        ("verify", verdict(1, 4, 5)),
    ]
    audit = service.run((pair(version, EARLY), pair(version)))
    assert not audit.approved and audit.people[3] != audit.people[1]
    assert [f.reason for f in audit.pending] == ["conflict", "conflict"]
