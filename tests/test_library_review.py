"""C07. Self-authored pairs and actual grants pass through T05 in a replay workspace."""

from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, Rule, Selection, Use, Window
from novel.library.alignment import Case, Variant
from novel.library.index import IndexRef
from tests.test_gateway_approval import setup as setup
from tests.test_library_fingerprint import fixture as fixture
from tests.test_library_verify import Replies

pytestmark = pytest.mark.offline
OUTSIDE = ("烛头熄了三次，休要再敲。", "店家收回柜上的旧印。", "门外是替他传话的陌生人。")
FIRST = Window(1, 0, 1, len(OUTSIDE[0]))
NEXT = Window(2, 0, 2, len(OUTSIDE[1]))
END = Window(3, 0, 3, len(OUTSIDE[2]))
TARGET = Receiver("L07", "deepseek", "cn", 0, False, False)
PIN = "d" * 64


@pytest.fixture
def api():
    from novel.library import review

    return review


@pytest.fixture
def prepare(api, setup, fixture, tmp_path):
    local, pack = fixture
    gw, *_ = setup("single")
    service = gw.service
    cfg = load_config(tmp_path / "profile.toml", base=tmp_path / "base.toml", environ={})
    prepared, reader, sel, ledger = pack(*OUTSIDE)
    reader = replace(reader, subject=cfg.subject, project="甲")
    use = Use(cfg.subject, "甲", "review", Action.COMPARE, TARGET)
    compare = replace(use, receiver=None, purpose="核对")
    base = replace(sel.grant, name="本机", project="甲", subject=cfg.subject)
    ledger.issue(base)
    reading = reader.prepare(compare, (Selection(base, FIRST),))
    ref = IndexRef(
        prepared.version,
        base.fingerprint,
        "a" * 64,
        compare.purpose,
        "compare",
        "b" * 64,
        "c" * 64,
        sel.bounds,
        3,
    )
    variant = Variant(
        ref, reading.citations, (reading,), ((1, 1),), (("actor", 1, 2),), (), ("三次熄烛",)
    )
    replies = Replies(service.runtime)
    gateway = replay_gateway(cfg, service, replace(gw.authority, reader=reader), replay=replies)

    def build(*, deny=None, mode="main", locked=False):
        approved = replace(
            base,
            name="合读",
            purpose="review",
            rules=tuple(Rule(act, sel.bounds, who) for act, who in use.needed() if act != deny),
        )
        ledger.issue(approved)
        text = {
            "main": OUTSIDE[0],
            "plan": "灯芯连灭三回，照规矩，不许再敲门。",
            "book": "小厮又叩了叩门。",
        }[mode]
        doc = local(text + "\n前一日他还在渡口。", book="甲", chapter=1 if locked else 2)
        pair = Case(
            "wording" if mode == "main" else "action",
            "同源甲",
            (doc.excerpt(1, 0, 1, len(text)),),
            (variant,),
        )
        issue = api.Issue(
            "疑甲",
            PIN,
            pair,
            variant,
            "熄灯在先。",
            "私有依据不可公开。",
            "委托须写守夜。",
            () if locked else ("决定甲", "决定乙"),
            ("已锁甲",) if locked else (),
            mode,
        )
        return api.Review(gateway, reader, use, approved), issue, replies, ledger, approved

    return build


def answer(issue, conclusion, *, missing=None):
    def cite(text):
        return dict(材料号=1, 段号=1, 原句=text, 扩引="")

    target = "已锁甲" if issue.locked else "决定甲"
    change = not issue.locked and conclusion in ("局部重写", "重新构思")
    return dict(
        疑点号=issue.number,
        本书依据=[cite(issue.case.local[0].quote)],
        原作依据=[] if missing else [cite(OUTSIDE[0])],
        相同处="人物等在门前。",
        差异="本书人物不曾目睹熄灯。",
        本书前因="守夜是委托交代的。",
        未解="三次熄烛是否仅为巧合。",
        影响=[target],
        结论=conclusion,
        最早可改=target if change else "",
        公开保留=["人物动机"] if change else [],
        缺口=[] if not missing else [dict(一侧="原作", 材料号=1, 首段=missing, 末段=missing)],
    )


@pytest.mark.parametrize(
    ("mode", "verdict", "status"),
    [
        ("main", "局部重写", "rewrite"),
        ("plan", "重新构思", "replan"),
        ("book", "未见实质重合", "clear"),
    ],
)
def test_case_C07_review_outcomes_and_restart(api, prepare, mode, verdict, status):
    reviewer, issue, replies, ledger, grant = prepare(mode=mode)
    replies.frames = [(mode, answer(issue, verdict))]
    result = reviewer.run(issue)
    assert result.status == status and result.local == issue.case.local
    assert result.external == issue.variant.external and result.version == grant.catalog
    assert result.decision.差异 == "本书人物不曾目睹熄灯。"
    if status == "clear":
        assert not result.public and not result.target
    else:
        assert "人物动机" in result.public and "决定甲" in result.public
        assert (
            "私有" not in result.public
            and "熄烛" not in result.public
            and "原作" not in result.public
        )
    assert OUTSIDE[0] in replies.calls[0][1] and OUTSIDE[1] not in replies.calls[0][1]
    assert "私有依据" in replies.calls[0][1] and "守夜" in replies.calls[0][1]
    resumed = api.Review(reviewer.gateway, reviewer.reader, reviewer.use, grant)
    assert resumed.run(issue) == result
    with pytest.raises((ValueError, PermissionError)):
        resumed.run(replace(issue, context="偷偷换了前因"))
    ledger.revoke(grant)
    with pytest.raises((ValueError, PermissionError)):
        resumed.run(issue)
    assert len(replies.calls) == 1


@pytest.mark.parametrize("deny", [Action.COMPARE, Action.JOINT, Action.SEND])
def test_case_C07_local_reading_never_grants_joint_use(prepare, deny):
    reviewer, issue, replies, *_ = prepare(deny=deny)
    replies.frames = [("main", answer(issue, "未见实质重合"))]
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(issue)
    assert not replies.calls and len(replies.frames) == 1


def test_case_C07_must_keep_approved_edition(prepare):
    reviewer, issue, replies, *_ = prepare()
    other = replace(issue.variant, ref=replace(issue.variant.ref, version="f" * 64))
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(replace(issue, case=replace(issue.case, variants=(other,)), variant=other))
    assert not replies.calls


def test_case_C07_only_requested_unseen_supplement_once(api, prepare):
    reviewer, issue, replies, *_ = prepare()
    replies.frames = [
        ("main", answer(issue, "补证", missing=2)),
        ("main", answer(issue, "补证", missing=3)),
    ]
    prior = reviewer.run(issue)
    assert prior.status == "pending" and not prior.supplemented
    for window in (FIRST, END):
        with pytest.raises((ValueError, PermissionError)):
            reviewer.run(issue, supplement=api.Supplement(external=(window,)))
    more = api.Supplement(external=(NEXT,))
    held = reviewer.run(issue, supplement=more)
    assert held.status == "pending" and held.supplemented and not held.public
    assert held.external[-1].quote == OUTSIDE[1]
    assert OUTSIDE[1] in replies.calls[-1][1] and OUTSIDE[2] not in replies.calls[-1][1]
    assert reviewer.run(issue, supplement=more) == held
    with pytest.raises(ValueError, match="resume_supplement"):
        reviewer.run(issue)
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(issue, supplement=api.Supplement(external=(END,)))
    assert len(replies.calls) == 2


def test_case_C07_locked_halts_delivery_and_discloses_nothing(prepare):
    reviewer, issue, replies, *_ = prepare(mode="book", locked=True)
    replies.frames = [("book", answer(issue, "重新构思"))]
    result = reviewer.run(issue)
    assert result.status == "blocked" and not result.public and not result.target


@pytest.mark.parametrize("wrong", ["疑点号", "引句", "段号", "最早可改", "无依据", "越界"])
def test_case_C07_bad_proof_cannot_close(prepare, wrong):
    reviewer, issue, replies, *_ = prepare(mode="plan")
    reply = answer(issue, "重新构思")
    if wrong == "疑点号":
        reply["疑点号"] = "别案"
    elif wrong == "引句":
        reply["原作依据"][0]["原句"] = "没有写过的原句"
    elif wrong == "段号":
        reply["本书依据"][0]["段号"] = 2
    elif wrong == "最早可改":
        reply["影响"].append("决定乙")
        reply["最早可改"] = "决定乙"
    elif wrong == "无依据":
        reply["本书依据"] = []
    else:
        reply["影响"] = ["未知"]
    replies.frames = [("plan", reply)]
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(issue)
    assert len(replies.calls) == 1


def test_case_C07_accepted_supplement_is_cited_and_same_issue_has_one_expansion(api, prepare):
    reviewer, issue, replies, *_ = prepare()
    revised = replace(issue, candidate="9" * 64)
    ok = answer(issue, "未见实质重合")
    ok["原作依据"].append(dict(材料号=2, 段号=2, 原句="旧印", 扩引=""))
    replies.frames = [
        ("main", answer(issue, "补证", missing=2)),
        ("main", ok),
        ("main", answer(revised, "补证", missing=2)),
    ]
    extra = api.Supplement(external=(NEXT,))
    result = reviewer.run(issue, supplement=extra)
    assert result.status == "clear"
    start = OUTSIDE[1].index("旧印")
    assert result.proof[-1] == ("原作", 2, Window(2, start, 2, start + 2))
    with pytest.raises(ValueError, match="supplement_spent"):
        reviewer.run(revised, supplement=extra)
    assert len(replies.calls) == 3


def test_case_C07_revoke_initial_local_read_after_partial(api, prepare):
    reviewer, issue, replies, ledger, _ = prepare()
    replies.frames = [
        ("main", answer(issue, "补证", missing=2)),
        ("main", answer(issue, "未见实质重合")),
    ]
    assert reviewer.run(issue).status == "pending"
    ledger.revoke(issue.variant.readings[0].selections[0].grant)
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(issue, supplement=api.Supplement(external=(NEXT,)))
    assert len(replies.frames) == len(replies.calls) == 1


def test_case_C07_supplement_must_change_grounding(api, prepare):
    reviewer, issue, replies, *_ = prepare()
    replies.frames = [
        ("main", answer(issue, "补证", missing=2)),
        ("main", answer(issue, "未见实质重合")),
    ]
    with pytest.raises(PermissionError):
        reviewer.run(issue, supplement=api.Supplement(external=(NEXT,)))
    assert len(replies.calls) == 2


def test_case_C07_revoke_after_return_before_retry(prepare):
    reviewer, issue, replies, ledger, grant = prepare()
    replies.frames = [("main", answer(issue, "局部重写")), ("main", answer(issue, "未见实质重合"))]
    assert reviewer.run(issue).status == "rewrite"
    ledger.revoke(grant)
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(issue)
    with pytest.raises((ValueError, PermissionError)):
        reviewer.run(replace(issue, candidate="0" * 64))
    assert len(replies.frames) == len(replies.calls) == 1
