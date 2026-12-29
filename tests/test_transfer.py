"""E02. Same evidence rules apply to provisional and locked changes."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.material import Domain, Kind, Source, Span, TextVersion
from novel.storage.material import LocalMaterialStore
from novel.verify import extract
from tests import test_candidate_extract as pickup
from tests.test_candidate_extract import approved as approved
from tests.test_candidate_extract import assigned as assigned
from tests.test_candidate_extract import base as base
from tests.test_candidate_extract import comparison_for as comparison_for
from tests.test_candidate_extract import end as end
from tests.test_candidate_extract import fixture as fixture
from tests.test_candidate_extract import opened as opened
from tests.test_candidate_extract import planned as planned
from tests.test_candidate_extract import ready as ready
from tests.test_candidate_extract import released as released
from tests.test_candidate_extract import source as source

pytestmark = pytest.mark.offline


def item(
    line, *, name="原账册", after="已接收", right="持有", giver="沈禾", recipient="许川", until="无"
):
    return dict(
        pickup.statement("物件", line),
        主体=giver,
        对象=name,
        前态="沈禾持有",
        后态=after,
        感知者=[],
        附项=dict(事项=right, 交出方=giver, 接收方=recipient, 期限=until, 存放处="渡口"),
    )


def action(line, who, what, act, after, result="待证"):
    return dict(
        pickup.statement("行动", line),
        主体=who,
        对象=what,
        前态="待证",
        后态=after,
        感知者=[],
        附项=dict(动作=act, 地点="渡口", 结果=result),
    )


def page(tmp_path, t, rows, *, branch="甲", book="舟", chapter=1):
    lines = [e["引句"][0]["引句"] for e in rows]
    data = "\n".join(lines)
    n = len(rows)
    src = Source(Domain.CANDIDATE if branch else Domain.FINAL, book, chapter, 1, branch)
    store = LocalMaterialStore(tmp_path, book)
    version = TextVersion.load(
        store, *(store.put(src, k, data.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    obj = SimpleNamespace(version=version, branch=branch, revision=1, writer=chapter, text=data)
    spans = tuple(Span(i, 0, len(s)) for i, s in enumerate(lines, 1))
    entries = [
        dict(e, 引句=[pickup.quote(line, i)])
        for i, (e, line) in enumerate(zip(rows, lines, strict=True), 1)
    ]
    response = extract.Extract.model_validate(pickup.answer(*entries, coverage=range(1, n + 1)))
    if not branch:
        first = page(tmp_path, t, rows, branch="校核", book=book, chapter=chapter)
        changes = tuple(
            replace(
                v,
                citations=tuple(version.cite(q.spans) for q in v.citations),
                mentions=tuple(version.cite(q.spans) for q in v.mentions),
            )
            for v in first.changes
        )
    else:
        changes = extract.verify(response, obj, 1, 1, spans).changes
    return t.Chapter(chapter, version, changes)


@pytest.fixture
def ledger():
    from novel.memory import transfer as t

    basis = t.Basis(
        "舟",
        aliases={
            "沈禾": ("沈",),
            "许川": ("许",),
            "沈兄": ("沈",),
            "原账册": ("本",),
            "账册副本": ("副",),
            "账册": ("本", "副"),
            "码头": ("码",),
            "东街": ("东",),
        },
        assets=(t.Asset("本", "原件"), t.Asset("副", "副本")),
        opening=(
            t.Interest("本", "持有", "沈"),
            t.Interest("本", "所有", "沈"),
            t.Interest("副", "持有", "沈"),
        ),
        obligations=(t.Duty(3, "本", "原件", "沈", "许", due=1),),
    )
    return t, basis


def test_case_E02_only_the_received_original_can_discharge_its_duty(ledger, tmp_path):
    t, basis = ledger
    rows = [
        dict(pickup.statement(line="沈禾允借原账册。"), 后态="应允借用"),
        item("沈禾准备把原账册交给许川。", after="准备"),
        item("许川接过沈禾送来的账册副本。", name="账册副本"),
        item("沈禾把原账册递给许川。", after="已交出"),
        item("许川接过了原账册。"),
    ]
    frame = page(tmp_path, t, rows)

    def read(n):
        return t.project(basis, provisional=replace(frame, changes=frame.changes[:n]), branch="甲")

    missing = read(len(frame.changes) - 1)
    assert missing.balance(3) == 1 and missing.amount("本", "持有", "沈") == 1
    assert missing.amount("副", "持有", "许") == 1 and missing.due(1) == (3,)
    assert missing.in_transit and not missing.credits
    done = read(len(frame.changes))
    assert done.balance(3) == 0 and not done.due(1) and not done.in_transit
    assert done.amount("本", "持有", "沈") == 0 and done.amount("本", "持有", "许") == 1
    assert done.amount("本", "所有", "沈") == 1 and done.amount("本", "使用", "许") == 0
    assert len(done.credits) == 1 and len(done.credits[0].events) == 2
    assert done.credits[0].events[-1].source.quote == "许川接过了原账册。"
    assert done.agreements[0].item.附项.性质 == "承诺"
    assert any(i.end is not None and i.party == "沈" and i.asset == "本" for i in done.periods)
    locked = page(tmp_path, t, rows, branch=None)
    replay = t.project(basis, (locked,))
    assert replay.balance(3) == 0 and replay.periods == done.periods
    assert t.project(basis).amount("本", "持有", "沈") == 1
    with pytest.raises(ValueError):
        t.project(basis, (frame,))
    with pytest.raises(ValueError):
        t.project(basis, provisional=frame, branch="乙")
    with pytest.raises(ValueError):
        t.project(basis, provisional=replace(frame, changes=locked.changes), branch="甲")


def test_case_E02_share_expiry_unresolved_identity_and_direction(ledger, tmp_path):
    t, basis = ledger
    size = replace(
        basis,
        assets=(t.Asset("本", "原件", 3), *basis.assets[1:]),
        opening=tuple(replace(r, quantity=3) if r.asset == "本" else r for r in basis.opening),
        obligations=(replace(basis.obligations[0], quantity=3),),
    )
    rows = [
        item("许川从沈禾手中收到账册。", name="账册"),
        item("沈禾准许许川使用原账册，限至第2日。", after="已许可", right="使用", until="第2日"),
        item("许川从沈禾手中收到两份原账册。"),
        item("许川从沈禾手中又收到两份原账册。"),
        action("许川正往码头走。", "许川", "码头", "位置变化", "在途"),
        action("自码头至东街，单向行舟一刻。", "码头", "东街", "空间关系", "单向可达", "行舟一刻"),
        action("许川放弃了找船的打算。", "许川", "找船", "放弃意图", "作罢"),
        action("许川一时失声。", "许川", "嗓音", "属性变化", "失声", "暂时"),
    ]
    view = t.project(size, provisional=page(tmp_path, t, rows), branch="甲")
    assert view.amount("本", "持有", "沈") == 1 and view.balance(3) == 1
    assert view.amount("本", "持有", "许") == 2 and view.amount("副", "持有", "沈") == 1
    assert len(view.unresolved) >= 2
    assert view.positions.get("许") is None and view.travel["许"].target == "码"
    assert view.routes["码", "东"].detail == "行舟一刻" and ("东", "码") not in view.routes
    assert view.intentions["许", "找船"].action == "放弃意图"
    assert view.attributes["许", "嗓音"].detail == "暂时"
    assert (
        view.amount("本", "使用", "许", day=2) == 1 and view.amount("本", "使用", "许", day=3) == 0
    )


def test_case_E02_project_receipted_candidate_with_opening_and_plan(approved):
    from novel.memory import transfer as t

    line = "许川从沈禾手里接过原账册。"
    pickup.draft.write(approved, line)
    pickup.send(extract, approved, 1, pickup.answer(item(line)))
    x = pickup.agent(extract, approved).result()
    _, (_, svc, store, _), s, plan = approved

    def run(c):
        return t.candidate(c, store, s, plan.task, branch=plan.branch)

    view = svc.db.read(run)
    assert view.balance(3) == 0 and view.digest == x.digest
    # Reading the inherited target keeps the same obligation. It creates no credit.
    from copy import deepcopy

    copy = deepcopy(plan)
    (obligation,) = svc.db.read(lambda c: t.initial(c, s, copy)).obligations
    action = next(a for a in copy.position.actions if "要求3" in a.依据)
    assert action.对象 == [obligation.asset]
    action.预期结果[0].对象.clear()
    assert svc.db.read(lambda c: t.initial(c, s, copy)).obligations == (obligation,)
    action.预期结果[0].对象.append("待证")
    assert not svc.db.read(lambda c: t.initial(c, s, copy)).obligations
    assert view.amount("实体2", "持有", "拟议人物:许川") == 1
    assert view.amount("实体2", "所有", "拟议人物:许川") == 0
    with pytest.raises(ValueError):
        svc.db.read(lambda c: t.candidate(c, store, s, plan.task, branch="另一分支"))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def test_case_E02_missing_witness_wrong_edition_and_non_authoritative_permission(ledger, tmp_path):
    t, basis = ledger
    wrong = item("许川从沈禾手里接过原账册的副本。")
    not_owner = item("沈禾自称准许许川使用原账册。", right="使用", after="已许可")
    current = item("许川从沈禾手里接过原账册。", until="第1日")
    earlier = dict(item("沈禾从许川手里接过原账册。", giver="许川", recipient="沈禾"), 时点="第1日")
    page1 = page(tmp_path, t, [wrong, not_owner, current, earlier])
    needed = replace(
        basis,
        opening=tuple(x for x in basis.opening if x.right != "所有"),
        obligations=(replace(basis.obligations[0], witnesses=("见证人",)),),
    )
    view = t.project(needed, provisional=replace(page1, moment=4), branch="甲")
    assert view.balance(3) == 1 and not view.credits
    assert view.amount("本", "使用", "许") == 0
    assert view.amount("本", "持有", "许", day=4) == 1
    assert len(view.unresolved) >= 3
    assert [p.start for p in view.periods if p.party == "许"] == [(1, 1, 3)]


def test_case_E02_two_observers_of_one_delivery_do_not_double_count(ledger, tmp_path):
    t, basis = ledger
    size = replace(
        basis,
        assets=(t.Asset("本", "原件", 3), *basis.assets[1:]),
        opening=tuple(replace(r, quantity=3) if r.asset == "本" else r for r in basis.opening),
        obligations=(replace(basis.obligations[0], quantity=3),),
    )
    frame = page(tmp_path, t, [item("许川从沈禾手中收到一份原账册。")])
    (first,) = frame.changes
    seen = replace(first, key=(1, 2))
    view = t.project(size, provisional=replace(frame, changes=(first, seen)), branch="甲")
    assert len(view.events) == 2
    assert view.amount("本", "持有", "许") == 1 and view.balance(3) == 2


@pytest.mark.parametrize(
    "words", ["第2份原账册", "1.5份原账册", "两份茶单和原账册", "十几份原账册"]
)
def test_case_E02_unclear_measure_is_not_a_count(ledger, tmp_path, words):
    t, basis = ledger
    view = t.project(
        replace(
            basis,
            assets=(t.Asset("本", "原件", 6), *basis.assets[1:]),
            opening=tuple(replace(r, quantity=6) if r.asset == "本" else r for r in basis.opening),
        ),
        provisional=page(tmp_path, t, [item(f"许川从沈禾手里接过{words}。")]),
        branch="甲",
    )
    assert view.balance(3) == 1 and view.amount("本", "持有", "沈") == 6 and view.unresolved


def test_case_E02_distinguish_grant_evidence_witness_and_route_change(ledger, tmp_path):
    t, basis = ledger
    basis = replace(
        basis,
        aliases={**basis.aliases, "贺老": ("贺",)},
        obligations=(replace(basis.obligations[0], witnesses=("贺",)),),
    )
    rows = [
        action("从码头到东街可以来回走。", "码头", "东街", "空间关系", "双向可达"),
        action("现改作码头到东街单行。", "码头", "东街", "空间关系", "单向可达"),
        item("沈禾说要是天晴就准许许川使用原账册。", right="使用", after="已许可"),
        dict(
            item("许川从沈禾手里接过原账册，贺老听到争吵。"),
            感知者=[dict(原称="贺老", 所见所闻="听到争吵")],
        ),
    ]
    view = t.project(basis, provisional=page(tmp_path, t, rows), branch="甲")
    assert view.amount("本", "使用", "许") == 0 and view.balance(3) == 1
    assert view.amount("本", "持有", "许") == 1
    assert ("东", "码") not in view.routes and len(view.ended) == 2
    ok = dict(
        item("贺老亲眼看见许川从沈禾手里接过原账册。"),
        感知者=[dict(原称="贺老", 所见所闻="许川接过原账册")],
    )
    assert t.project(basis, provisional=page(tmp_path, t, [ok]), branch="甲").balance(3) == 0


def disputed_page(tmp_path, label, moment, *, identity=None):
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party

    old = item(f"许川从沈禾手中接过{label}。", name=label)
    (row,) = page(tmp_path, transfer, [old], branch=None).changes
    return Event(1, 1, 1, moment, row, (Party("对象", label, identity),))


@pytest.mark.parametrize(
    "old,prior,today,origin,allowed",
    [
        ("印信", None, None, "新制", True),
        ("印信", 1, 3, "新制", True),
        ("竹牌", 1, 3, "新制", False),
        ("印信", 3, 1, "新制", False),
        ("印信", 1, 3, "无主", False),
    ],
)
def test_case_E02_unbound_old_transfer_and_a_new_item(
    tmp_path, monkeypatch, old, prior, today, origin, allowed
):
    from novel.memory import continuity
    from novel.memory import transfer as t
    from novel.memory.replay.projection import derive

    disputed = disputed_page(tmp_path, old, prior)
    basis = t.Basis("舟", {}, (), (), ())
    asset = "拟议物件:竹牌"
    local = replace(
        basis,
        aliases={"竹牌": (asset,), "柳问": ("实体7",), "罗峥": ("实体9",)},
        origins=((asset, 2),),
    )
    monkeypatch.setattr(t, "initial", lambda *a, **kw: local)
    projection = derive(basis, [disputed])
    history = SimpleNamespace(projection=projection, view=projection.view)
    monkeypatch.setattr(continuity, "read", lambda *a, **kw: history)
    text = "柳问制成一枚竹牌，收进袖中。" if origin == "新制" else "柳问捡起竹牌，收进袖中。"
    made = dict(action(text, "柳问", "竹牌", "取得", "已持有", "已取得竹牌"), 前态=origin)
    passed = item("罗峥从柳问手中接过竹牌。", name="竹牌", giver="柳问", recipient="罗峥")
    frame = page(tmp_path, t, [made, passed], chapter=2)
    doc = SimpleNamespace(
        version=frame.version, branch="甲", chapter=2, manifest={"calls": [{"moment": today}]}
    )
    plan = SimpleNamespace(chapter=2, start_receipt="first")
    agg = SimpleNamespace(candidate=doc, changes=frame.changes)
    args = (None, None, SimpleNamespace(last_chapter=1), plan, agg)
    if not allowed:
        with pytest.raises(ValueError, match="unconfirmed_holding"):
            t.trial(*args)
        return
    view = t.trial(*args)
    assert view.amount(asset, "持有", "实体9") == 1
    assert not view.amount(asset, "持有", "实体7")
    assert projection.unresolved == [disputed] and len(view.unresolved) == 1


def test_case_E02_origin_then_custody_without_commission(tmp_path):
    from novel.memory import transfer as t

    basis = t.Basis(
        "舟",
        {"柳问": ("实体7",), "竹牌": ("实体8",), "罗峥": ("实体9",)},
        (),
        (),
        (),
        origins=(("实体8", 1),),
    )
    made = dict(
        action(
            "柳问刻完最后一笔，把竹牌收进了袖中。", "柳问", "竹牌", "取得", "已持有", "已取得竹牌"
        ),
        前态="新制",
    )
    move = dict(
        item("罗峥从柳问手中接过竹牌。", name="竹牌", giver="柳问", recipient="罗峥"),
        前态="柳问持有",
    )
    start = page(tmp_path, t, [made], branch=None)
    next_page = page(tmp_path, t, [move], chapter=2, branch=None)
    view = t.project(basis, [start])
    assert not view.unresolved and view.amount("实体8", "持有", "实体7") == 1
    assert not view.amount("实体8", "所有", "实体7")
    assert not t.project(basis).assets
    for _ in range(2):
        resumed = t.project(basis, [start, next_page])
        assert not resumed.unresolved and not resumed.credits
        assert resumed.amount("实体8", "持有", "实体7") == 0
        assert resumed.amount("实体8", "持有", "实体9") == 1
        assert resumed.assets["实体8"].edition == "单件"
    duplicate = page(tmp_path, t, [made], chapter=3, branch=None)
    disputed = t.project(basis, [start, next_page, duplicate])
    assert disputed.unresolved and not disputed.amount("实体8", "持有", "实体7")
    for bad in (
        replace(basis, origins=()),
        replace(basis, aliases={"柳问": ("实体7", "实体6"), "竹牌": ("实体8",)}),
    ):
        unresolved = t.project(bad, [start])
        assert unresolved.unresolved and not unresolved.assets
    for field in ({"前态": "待证"}, {"后态": "准备拾取"}):
        candidate = page(tmp_path, t, [dict(made, **field)], branch="弃稿")
        discarded = t.project(basis, provisional=candidate, branch="弃稿")
        assert discarded.unresolved and not discarded.assets


@pytest.mark.parametrize(
    "words,valid",
    [
        ("竹牌", True),
        ("方七把竹牌交给罗峥", True),
        ("方七把竹牌交给另一位也叫罗峥的门客", False),
        ("方七把另一枚竹牌交给罗峥", False),
        ("方七请另一位门客作证，把竹牌交给罗峥", True),
        ("方七把竹牌交给了罗峥，另一个门客还在等", True),
        ("方七把两枚竹牌交给罗峥", False),
        ("一枚竹牌", True),
        ("竹牌一枚", True),
        ("两枚铜钱和竹牌", True),
        ("竹牌和两份供词", True),
        ("竹牌、两枚铜钱", True),
        ("两枚竹牌", False),
        ("２枚竹牌", False),
        ("竹牌两枚", False),
        ("竹牌共两枚", False),
        ("几块竹牌", False),
        ("半枚竹牌", False),
    ],
)
def test_case_E02_single_handoff_checks_the_quantity_of_this_object(tmp_path, words, valid):
    from novel.memory import transfer as t

    basis = t.Basis(
        "舟",
        {"方七": ("实体7",), "竹牌": ("实体8",), "罗峥": ("实体9",)},
        (),
        (),
        (),
        origins=(("实体8", 1),),
    )
    made = dict(
        action("方七制成一枚竹牌，收进袖中。", "方七", "竹牌", "取得", "已持有", "取得竹牌"),
        前态="新制",
    )
    first = page(tmp_path, t, [made], branch=None)
    line = words + "。" if words.startswith("方七") else f"罗峥从方七手里接过{words}。"
    move = dict(
        item(line, name="竹牌", giver="方七", recipient="罗峥"),
        前态="方七持有",
    )
    trial = page(tmp_path, t, [move], chapter=2)
    locked = page(tmp_path, t, [move], chapter=2, branch=None)
    for view in (
        t.project(basis, [first], provisional=trial, branch="甲"),
        t.project(basis, [first, locked]),
    ):
        assert view.amount("实体8", "持有", "实体7") == int(not valid)
        assert view.amount("实体8", "持有", "实体9") == int(valid)
        assert bool(view.unresolved) is not valid
        assert not view.credits


@pytest.mark.parametrize("recipient", ["实体7", "拟议人物:谢桥"])
def test_case_E02_identity_contrast_preserves_the_event_and_new_roles(tmp_path, recipient):
    from novel.memory import transfer as t

    basis = t.Basis(
        "舟",
        {"孟宁": ("实体1",), "玉笛": ("实体2",), "谢桥": (recipient,)},
        (t.Asset("实体2", "单件"),),
        (t.Interest("实体2", "持有", "实体1"),),
        (),
    )
    move = item(
        "孟宁把玉笛交给另一位名叫谢桥的琴师，对方接稳了。",
        name="玉笛",
        giver="孟宁",
        recipient="谢桥",
    )
    move["前态"] = "孟宁持有"
    trial = page(tmp_path, t, [move])
    view = t.project(basis, provisional=trial, branch="甲")
    # A newly named role can participate provisionally. An old namesake needs review.
    assert view.events[(1, *trial.changes[0].key)] == trial.changes[0]
    assert view.amount("实体2", "持有", recipient) == int(recipient.startswith("拟议"))
    assert bool(view.unresolved) == (recipient == "实体7")


def test_case_E02_origin_equivalent_still_requires_an_actual_acquisition(tmp_path):
    from novel.memory import transfer as t
    from novel.memory.transfer.view import disputed_origin

    basis = t.Basis(
        "舟", {"风笛": ("实体12",), "秦苇": ("实体9",)}, (), (), (), origins=(("实体12", 1),)
    )
    taken = dict(
        action("秦苇捡起风笛，揣在怀里。", "秦苇", "风笛", "取得", "已经取得", "已收好"),
        前态="无主",
    )
    for i, (state, valid) in enumerate(
        (("已经取得", True), ("已经持有", True), ("已检查", False), ("仍未取得", False))
    ):
        sample = page(tmp_path, t, [dict(taken, 后态=state)], branch=f"支{i}")
        assert bool(disputed_origin(sample.changes[0])) is not valid
        view = t.project(basis, provisional=sample, branch=f"支{i}")
        assert bool(view.unresolved) is not valid
        assert view.amount("实体12", "持有", "实体9") == int(valid)
    # Acquiring a qualification is not the acquisition of a tangible asset.
    other = action("秦苇取得参赛资格。", "秦苇", "参赛资格", "取得", "已取得", "取得参赛资格")
    sample = page(tmp_path, t, [other])
    view = t.project(basis, provisional=sample, branch="甲")
    assert not view.assets and not view.unresolved


def test_case_E02_discovery_precedes_acquisition_without_granting_custody(tmp_path):
    from novel.memory import transfer as t

    basis = t.Basis(
        "舟", {"风笛": ("实体12",), "秦苇": ("实体9",)}, (), (), (), origins=(("实体12", 1),)
    )
    observed = action("秦苇隔窗看见风笛。", "秦苇", "风笛", "观察", "看见", "风笛还在")
    first = page(tmp_path, t, [observed], branch=None)
    assert not t.project(basis, [first]).assets
    later = dict(
        action("秦苇从荒草中捡起风笛，揣在怀里。", "秦苇", "风笛", "取得", "已持有", "已收好"),
        前态="无主",
    )
    second = page(tmp_path, t, [later], chapter=2, branch=None)
    view = t.project(basis, [first, second])
    assert view.amount("实体12", "持有", "实体9") == 1
    assert view.periods[0].start[0] == 2
    for i, (line, result) in enumerate(
        (
            ("秦苇隔窗看见风笛。", "取得风笛"),
            ("秦苇捡起风笛。", "尚未取得"),
            ("秦苇本想捡起风笛。", "取得风笛"),
            ("秦苇捡起两支风笛。", "取得风笛"),
        )
    ):
        mistaken = dict(action(line, "秦苇", "风笛", "取得", "已持有", result), 前态="无主")
        draft = page(tmp_path, t, [mistaken], branch=f"草稿{i}")
        assert not t.project(basis, provisional=draft, branch=f"草稿{i}").assets
