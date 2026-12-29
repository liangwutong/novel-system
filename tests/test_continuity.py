"""E13. Reopen only locked sources; never infer a second character's knowledge from the reader."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.core.material import MaterialError
from novel.memory.search.model import Visible
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import preparation as preparation
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.parametrize("preparation", [True], indirect=True)
def test_case_E13_cut_and_authority_are_bound_to_actual_lock(preparation, ordinary_case):
    from novel.memory.continuity import read

    gate, req = ordinary_case
    lock = Publisher(gate).submit(req)

    def lookup(c):
        with pytest.raises(MaterialError):
            read(c, gate.store, lock.actual, receipt="0")
        with pytest.raises(MaterialError):
            read(c, gate.store, replace(lock.actual, memory=lock.actual.memory + 1))
        return read(c, gate.store, lock.actual, receipt=str(lock.receipt_id), day=1)

    chain = gate.db.read(lookup)
    assert chain.cutoff == (1, 1, len(chain.tail[-1].quote))
    assert chain.tail[-1].quote.endswith("目送渡船。")
    assert chain.holding(2, 1).action == "持有"
    assert [(d.status, d.evidence) for d in chain.duties] == [("preparation", ())]
    assert not chain.visible(1).tail
    only = Visible((1, 1), 1, 1, 0, 6)
    assert [q.quote for q in chain.visible(1, allowed=(only,)).tail] == ["沈禾翻开原账"]
    assert not chain.visible(1, allowed=(replace(only, learned=2),)).tail
    with pytest.raises(MaterialError):
        chain.visible(1, allowed=(replace(only, position=(2, 1)),))


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.parametrize(
    "present,delivery",
    [(True, "原件"), (False, "原件"), (True, "副本"), (True, "交出"), (True, "退回")],
)
def test_case_E13_second_chapter_roles_and_transfer_survive_reopen(
    ordinary_case, present, delivery
):
    from novel.storage.material import LocalMaterialStore

    gate, req = ordinary_case
    first = Publisher(gate).submit(req)
    second = second_lock(gate, req, first, present, delivery)
    from novel.memory.continuity import News, read

    def fresh(c):
        store = LocalMaterialStore(gate.store.root, gate.book)
        with pytest.raises(MaterialError):
            read(c, store, second.actual, receipt=str(first.receipt_id))
        return read(c, store, second.actual, receipt=str(second.receipt_id), day=2)

    history = gate.db.read(fresh)
    assert history.tail[-1].quote.endswith("等船。")
    assert history.receipt == str(second.receipt_id)
    original = delivery == "原件"
    if original:
        assert history.holding(2, 3).row.item.附项.接收方 == "许川"
    else:
        with pytest.raises(MaterialError):
            history.holding(2, 3)
    if delivery == "退回":
        assert history.holding(2, 1).row.item.附项.接收方 == "沈禾"
    if delivery == "交出":
        assert history.view.in_transit
        with pytest.raises(MaterialError):
            history.holding(2, 1)
    assert history.view.amount("实体2", "持有", "实体3") == int(original)
    assert history.view.amount("实体2", "持有", "实体1") == int(not original)
    assert history.pending[-1].chapter == 2
    assert history.agreements[-1].row.source.quote == "她应下了等船的约定。"
    assert not history.duties
    assert (
        history.visible(1, allowed=(Visible((2, 1), 2, 2),)).pending[-1].citation.quote
        == "她继续等船。"
    )
    address = history.address(1, 3, 3, "渡口")
    assert bool(address) is present
    if present:
        assert address.citation.quote == "许先生"
    assert history.address(1, 3, 3, "家宴") is None
    assert history.address(3, 1, 3, "渡口") is None
    shown = history.visible(3)
    assert bool(shown.address(1, 3, 3, "渡口")) is present
    assert bool(shown.known) is present
    assert not shown.pending
    assert all("等船" not in q.quote for q in shown.tail)
    assert [q.quote for q in shown.tail] == (["许先生"] if present else [])
    assert not history.visible(1).known
    end = len(history.tail[-1].quote)
    message = News(3, Visible((2, 1), 2, 2, start=end - 3))
    with pytest.raises(MaterialError):
        history.visible(1, news=(message,))
    updated = history.visible(3, news=(message,))
    assert [q.quote for q in updated.news] == ["等船。"] and updated.tail == shown.tail
    assert gate.db.read(fresh).visible(3) == shown
    earlier = gate.db.read(lambda c: read(c, gate.store, second.actual, day=1))
    assert not earlier.visible(3, news=(message,)).news
    assert not earlier.visible(3, allowed=(Visible((2, 1), 1, 1),)).tail
    assert earlier.address(1, 3, 3, "渡口") is None
    assert earlier.view.amount("实体2", "持有", "实体1") == 1


@pytest.mark.parametrize(
    "old,identity,alias,allowed",
    [
        ("印信", None, None, True),
        ("印信", 8, None, False),
        ("印信", None, 8, False),
        ("青竹牌", None, None, False),
    ],
)
def test_case_E13_replayed_creation_after_different_uncertain_item(
    tmp_path, old, identity, alias, allowed
):
    from novel.memory import transfer as t
    from novel.memory.continuity import Continuity
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_transfer import action, disputed_page, item, page

    disputed = disputed_page(tmp_path, old, None, identity=identity)
    made = dict(
        action("柳问制成竹牌，收进袖中。", "柳问", "竹牌", "取得", "已持有", "已取得竹牌"),
        前态="新制",
    )
    passed = item("罗峥从柳问手中接过竹牌。", name="竹牌", giver="柳问", recipient="罗峥")
    (start,) = page(tmp_path, t, [made], branch=None, chapter=2).changes
    (receipt,) = page(tmp_path, t, [passed], branch=None, chapter=3).changes
    asset = Party("对象", "竹牌", 8)
    issued = Event(2, 2, 2, None, start, (Party("主体", "柳问", 7), asset))
    hands = (Party("交出方", "柳问", 7), asset, Party("接收方", "罗峥", 9))
    delivered = Event(3, 3, 3, None, receipt, hands)
    aliases = {old: (f"实体{alias}",)} if alias else {}
    basis = t.Basis("舟", aliases, (), (), (), origins=(("实体8", 2),))
    projection = derive(basis, [disputed, issued, delivered])
    history = Continuity((), projection, None, (3, 1, 1), (), (), (), (), frozenset())
    assert projection.unresolved == [disputed]
    if allowed:
        assert history.holding(8, 9) == delivered
    else:
        with pytest.raises(MaterialError, match="unconfirmed_holding"):
            history.holding(8, 9)
    with pytest.raises(MaterialError, match="unconfirmed_holding"):
        history.holding(8, 7)


def test_case_E13_only_a_relevant_disputed_right_blocks_a_holding(tmp_path):
    from types import SimpleNamespace

    from novel.memory import transfer as t
    from novel.memory.continuity import Continuity
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_transfer import item, page

    names = {"原契": ("实体2",), "地契": ("实体2",), "收据": ("实体3",)}
    original = t.Basis(
        "舟",
        names,
        (t.Asset("实体2", "原件"), t.Asset("实体3", "单件")),
        tuple(t.Interest(k, "持有", "实体1") for k in ("实体2", "实体3")),
        (),
    )
    line = "许川从沈禾手里接过地契，阿七站在一边。"
    data = item(line, name="地契")
    data["感知者"] = [dict(原称="阿七", 所见所闻="许川接过地契")]
    (row,) = page(tmp_path, t, [data], branch=None).changes
    origins = tuple(
        SimpleNamespace(subject=1, target=n, action="持有", negative="否") for n in (2, 3)
    )

    def replay(asset):
        participants = (
            Party("交出方", "沈禾", 1),
            Party("对象", "地契", asset),
            Party("接收方", "许川", 4),
            Party("感知者", "阿七", None),
        )
        event = Event(1, 1, 1, None, row, participants)
        projection = derive(original, [event])
        assert projection.unresolved
        return Continuity((), projection, None, (1, 1, 1), (), (), (), origins, frozenset())

    contested = replay(None)
    assert contested.holding(3, 1) == origins[1]
    with pytest.raises(MaterialError, match="unconfirmed_holding"):
        contested.holding(2, 1)
    # Unknown observer. The parties to the transfer and the object are all identified.
    settled = replay(2)
    assert settled.holding(2, 4).row == row
    with pytest.raises(MaterialError, match="unconfirmed_holding"):
        settled.holding(2, 1)


def second_lock(gate, req, first, present, delivery):
    """Controlled chapter-2 inputs up to preflight only. All event/role writes and lock replay are real."""
    import json
    from types import SimpleNamespace as S

    from novel.commit.publish import entities, evidence
    from novel.core.material import Domain, Kind, RecordRef, Request, Source, Span, TextVersion
    from novel.core.rights.policy import fingerprint
    from novel.memory import opening
    from novel.storage.commit import Change
    from novel.storage.sqlite import sources
    from novel.verify import extract
    from novel.verify.review.protocol import Comparison
    from novel.verify.titles.ledger import _proof
    from novel.workflow import graph
    from tests.test_candidate_extract import answer, quote, statement
    from tests.test_transfer import action, item

    b, head = gate.book, first.actual
    s = head.snapshot_id
    parent, proposal, review, release, reader, reviewer, writer, pickup, compare, lock, impact = (
        range(20101, 20112)
    )
    jobs = range(parent, impact + 1)
    run = "case2"
    store = gate.store
    co = Publisher(gate).committer

    # Give the fixed preconditions their own identities and receipts. No live transport.
    def tasks(c):
        graph.create(c, b, run, s)
        graph.add(
            c,
            b,
            run,
            tuple(graph.Task(n, "check", s, "次章固定前置", "case", chapter=2) for n in jobs),
        )

    gate.db.write(tasks)
    doc = "原账册副本" if delivery == "副本" else "原账册"
    first_line = f"沈禾在渡口交出{doc}，许川" + ("还没接。" if delivery == "交出" else "接过。")
    speech = first_line + ("他没走。" if present else "他已经离开。") + "她唤了声许先生。"
    back = "许川把原账册交还沈禾。" if delivery == "退回" else ""
    promise = "她应下了等船的约定。"
    line = speech + back + promise + "她继续等船。"

    def pair(domain, n, branch=None):
        src = Source(domain, b, n, 1, branch)
        return tuple(store.put(src, k, line.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))

    files = pair(Domain.FINAL, 2)
    version = TextVersion.load(store, *pair(Domain.CANDIDATE, writer, "甲"))
    sha = files[1].sha256
    heard = [dict(原称="许川", 所见所闻="许先生")] if present else []
    name = dict(
        statement("称谓", speech),
        对象="许川",
        前态="许川",
        后态="许先生",
        感知者=heard,
        附项=dict(
            原称="许川", 新称="许先生", 听者=["许川"] if present else [], 所指="许川", 场合="渡口"
        ),
    )
    reply = answer(item(first_line, after="已交出" if delivery == "交出" else "已接收"), name)
    if delivery == "交出":
        # Incomplete handoffs alone bind no party. Speech and actual action identify the same
        # three occurrences without inventing an acceptance or another transfer.
        reply["变化"].extend(
            [
                dict(
                    statement("言语", speech),
                    对象="许川",
                    前态="未开口",
                    后态="已呼唤",
                    感知者=[],
                    附项=dict(命题="许先生", 听者=["许川"], 来源="当面"),
                ),
                action(first_line, "沈禾", "原账册", "交出", "已交出"),
            ]
        )
    if back:
        reply["变化"].append(item(back, giver="许川", recipient="沈禾"))
    reply["变化"].append(
        dict(
            statement("约定", promise),
            对象="等船",
            前态="待定",
            后态="应允",
            感知者=[],
            附项=dict(性质="约定", 条件="待证", 期限="待证", 进展="应允"),
        )
    )
    reply["未完"] = [
        dict(
            事项="候船",
            已到哪一步="等船",
            在场者=["沈禾"],
            引句=[quote(first_line), quote("她继续等船。")],
        )
    ]
    candidate = S(version=version, writer=writer, chapter=2, revision=1, branch="甲", text=line)
    batch = extract.verify(
        extract.Extract.model_validate(reply), candidate, 1, 1, (Span(1, 0, len(line)),)
    )
    agg = S(candidate=candidate, changes=batch.changes, unfinished=batch.unfinished, doubts=())

    # These opaque task rows are *only* references for the locked-frame reader. No live calls.
    def fixed(operation, i, fn):
        request = Request(b, run, i, f"sample{i}", head, {"sample": i})

        def write(c, v):
            fn(c)
            return Change(v, (RecordRef(b, "样例", i, 1),))

        co.apply(operation, request, guard=lambda _: True, write=write)

    def sample(c, i):
        c.execute("INSERT INTO task_leases VALUES(?,?,'case',1,NULL,'example',?)", (b, i, s))
        c.execute(
            """INSERT INTO task_calls VALUES(?,?,1,?,'case',1,?,'example','fixture','complete',?)""",
            (b, i, f"case{i}", sha, sha),
        )
        c.execute(
            "INSERT INTO dispatch_replies VALUES(?,?,1,?,'fixture',?,'{}',NULL)", (b, i, sha, sha)
        )
        if i != writer:
            step = i - parent
            c.execute(
                "INSERT INTO chapter_plan_steps VALUES(?,?,?,?,'{}',?)", (b, parent, step, i, sha)
            )
            c.execute(
                "INSERT INTO chapter_plan_outputs VALUES(?,?,?,?,1,?,'dispatch',?,'{}','{}',NULL)",
                (b, parent, step, i, f"sample{i}", sha),
            )
        else:
            c.execute(
                "INSERT INTO writing_candidates VALUES(?,?,1,'dispatch',?,'甲',2,1,1,'main',?,?,'{}')",
                (b, i, f"sample{i}", len(line), sha),
            )

    for n in (proposal, review, writer):
        fixed("dispatch", n, lambda c, i=n: sample(c, i))

    def plan(c):
        c.execute(
            """INSERT INTO chapter_plan_adoptions
            SELECT book_id,?,version,'甲',NULL,version,1,2,?,?,'{}','{}',?,'adopt_chapter',2,?
            FROM volume_adoptions LIMIT 1""",
            (parent, s, sha, f"sample{parent}", release),
        )

    fixed("adopt_chapter", parent, plan)

    manifest = {"calls": [{"moment": 2}]}
    title = dict(
        book_id=b,
        snapshot_id=s,
        scope=fingerprint(["title", sha]),
        version=3,
        kind="chapter",
        number=2,
        candidate=sha,
        title="候船",
        prefix=sha,
        proof="{}",
    )
    key = _proof(title)
    volume = req.payload["volume"]
    request = Request(
        b,
        run,
        lock,
        "lock2",
        head,
        dict(
            final=[2, 1, sha],
            writer=writer,
            candidate=fingerprint(manifest),
            proof=dict(words=[req.payload["proof"]["words"][0], len(line)]),
            parent_receipt=first.receipt_id,
            title=key,
            volume=volume,
            terminal=None,
        ),
    )

    def publish(c, v):
        c.execute(
            "INSERT INTO release_steps VALUES(?,?,1,1,?,?,?,NULL,NULL,?,?)",
            (b, release, reader, sha, sha, reviewer, writer),
        )
        c.execute(
            """INSERT INTO candidate_handoffs VALUES(?,?,?,?,?,'甲',2,1,?,?,?,?,?)""",
            (b, release, writer, writer, s, len(line), sha, json.dumps(manifest), pickup, compare),
        )
        c.execute(
            """INSERT INTO title_approvals VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?,1)""",
            (*title.values(), key),
        )
        c.execute(
            "INSERT INTO chapter_preflights VALUES(?,?,?,2,?,?,?,?)",
            (b, request.request_id, lock, writer, s, request.fingerprint, request.to_bytes()),
        )
        after = replace(v, snapshot_id="locked2", last_chapter=2, memory=v.memory + 1)
        final = sources.register(c, store, *files)
        rows = evidence.write(c, after, agg, final)
        act = S(变化序号=[1], 执行者=["实体1"], 对象="实体2", 接收者=["拟议人物:许川"])
        acts = [act]
        if delivery == "交出":
            act.变化序号.extend([3, 4])
        if back:
            acts.append(S(变化序号=[3], 执行者=["拟议人物:许川"], 对象="实体2", 接收者=["实体1"]))
        roles = S(逐项=[S(谁做了什么=acts)], 自拟结果=[])
        state = S(
            review=S(aggregate=agg, verdict=Comparison(覆盖=[], 逐项裁定=[], 重大首次披露=False)),
            active_aliases={},
            scene_views=(),
            terminal=S(decision=roles),
            plan=S(graph=S(memory=opening.planning(c, v), entities={"拟议人物:许川": "人物"})),
        )
        mapping = entities.write(c, after, state, rows)
        c.execute(
            "INSERT INTO chapter_locks VALUES(?,2,?,?,?,?,1,2,?,NULL,?,?,?)",
            (
                b,
                request.request_id,
                after.snapshot_id,
                key,
                volume,
                len(line),
                impact,
                len(rows),
                evidence.digest(rows),
            ),
        )
        return Change(after, (RecordRef(b, "定稿", 2, 1),), mapping=mapping, successors=(impact,))

    return co.lock(request, guard=lambda _: True, write=publish)
