"""E06: D10/D12 handoff, actual T11 and T05 with isolated synthetic T09 frames."""

import json
from dataclasses import astuple, replace

import pytest

from novel.bootstrap import config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef
from novel.core.rights import Receiver
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.prompts.compile import Block
from tests import test_planning_chapter as chapter
from tests import test_planning_volume as volume
from tests.test_commission_extract import GRANT, digest, encode, meter
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter import prepared as prepared
from tests.test_planning_volume import opened as opened
from tests.transport import Replay

pytestmark = pytest.mark.offline
ROLES = {k: Receiver(k, "deepseek", "cn", 0, False, False) for k in ("V05", "W01")}
ALLOW = {"条目": [{"范围": "件1", "决定": "可发送"}]}
SECRET = "两件线索合读能认出旧主。"


@pytest.fixture
def source(monkeypatch, request):
    load = config.load_config

    def scope(path, **kw):
        path.write_text(
            path.read_text().replace(
                '"summary","planning"', '"summary","planning","review","writer"'
            )
        )
        return load(path, **kw)

    monkeypatch.setattr(config, "load_config", scope)
    return request.getfixturevalue("base")


@pytest.fixture
def admitted(opened):
    from novel.verify import titles

    _, (_, case, _, _), _, _ = opened
    data = volume.draft(opened)
    volume.send(opened, "P03", data)
    result = volume.send(opened, "P02", volume.review(data)).adopt()
    return titles, case, result.actual


def policy(admitted, mode, **options):
    t, (_, svc, _, _), _ = admitted

    def passage(slot, text, i, **kw):
        return Block(slot, text, RecordRef(svc.book, "题材", i, 1), **kw)

    return t.Policy(
        mode,
        passage("委托", "用渡口的意象。", 1),
        passage("私有依据", SECRET, 2, scope="private"),
        images=(
            passage("称谓与意象", "江面", 3),
            passage("称谓与意象", "身份揭开", 4, cutoff=1),
            passage("称谓与意象", "前案结局", 5, scope="private"),
        ),
        **options,
    )


def client(admitted, scenario=None):
    t, (cfg, svc, _, _), _ = admitted
    if scenario:
        frozen, answer = scenario
        raw = json.loads(frozen.data)
        ctx = raw["context"]
        model = json.loads(raw["body"])["model"]
        text = answer if type(answer) is str else encode(answer).decode()
        frame = dict(
            model=model,
            id="title",
            usage=meter(77, 21),
            choices=[
                dict(index=0, message=dict(role="assistant", content=text), finish_reason="stop")
            ],
        )
        event = dict(
            name="题名",
            request=raw,
            sha256=frozen.fingerprint,
            frames=[encode(frame).decode()],
            bindings={},
            after=[],
            output_marks=[],
            fault=None,
            evidence=False,
        )
        deps = dict(
            rules="E06",
            models=model,
            materials=digest(encode(ctx["materials"])),
            protocol=ctx["contract"],
            prompts=ctx["template"],
        )
        spec = encode(
            dict(
                schema=1,
                case="E06",
                reviewed=True,
                dependencies=deps,
                initial="intake1",
                assertions=["scope", "titles"],
                events=[event],
            )
        )
        replay = Replay(svc.runtime, spec, digest(spec), dependencies=deps)
        gw = replay_gateway(
            cfg, svc, Authority(lambda *_: GRANT), approval=Approvals(svc), replay=replay
        )
        return t.Titles(gw, ROLES), replay
    from novel.book import extract
    from tests.test_commission_extract import connect

    replay, _ = connect(extract, admitted[1])
    gw = replay_gateway(
        cfg, svc, Authority(lambda *_: GRANT), approval=Approvals(svc), replay=replay
    )
    return t.Titles(gw, ROLES), None


def session(admitted, rule, candidate=None, scenario=None):
    api, replay = client(admitted, scenario)
    snap = admitted[2]
    run = api.before_lock(snap, candidate, rule) if candidate else api.opening(snap, rule)
    return run, replay


def send(admitted, rule, mode, answer, candidate=None):
    run, _ = session(admitted, rule, candidate)
    job = run.job()
    assert job.schema.key.mode == mode
    packet = run.gateway.prepare(job)
    rerun, replay = session(admitted, rule, candidate, (packet.frozen, answer))
    rerun.execute()
    replay.finish()
    return packet


@pytest.mark.parametrize(("mode", "calls"), (("序号", 0), ("指定", 1), ("拟题", 3)))
def test_case_E06_three_modes_and_reopen(admitted, mode, calls):
    t, (_, svc, _, _), snap = admitted
    rule = policy(admitted, mode, given="白帆" if mode == "指定" else "")

    def count():
        return svc.db.read(lambda c: c.execute("SELECT count(*) FROM task_calls").fetchone()[0])

    before = count()
    if mode == "拟题":
        send(admitted, rule, "main", ALLOW)
        generated = send(admitted, rule, "volume", "雨声")
        assert "江面" in generated.compiled.user
        assert all(x not in generated.compiled.user for x in ("身份揭开", "前案结局", SECRET))
    if mode != "序号":
        send(admitted, rule, "title", ALLOW)
    run, _ = session(admitted, rule)
    approved = run.result()
    assert approved.title == {"序号": "第1卷", "指定": "白帆", "拟题": "雨声"}[mode]
    assert (approved.kind, approved.number, approved.version) == ("volume", 1, 1)
    assert svc.db.read(lambda c: t.confirm(c, snap, approved))
    assert not svc.db.read(lambda c: t.confirm(c, snap, replace(approved, title="雨生")))
    assert session(admitted, rule)[0].result() == approved
    assert count() == before + calls


def test_case_E06_given_forbidden_requires_conflict_resolution(admitted):
    rule = policy(admitted, "指定", given="东家姓许", banned=("姓许",), fallback=True)
    run, _ = session(admitted, rule)
    assert run.status() == "I03"
    referral = run.conflict()
    assert (
        referral.given == rule.given
        and referral.basis == rule.basis
        and referral.scope == run.scope
    )
    with pytest.raises(ValueError):
        run.result()


def test_case_E06_format_retry_then_serial_only_when_permitted(admitted):
    rule = policy(admitted, "拟题", fallback=True, rounds=2)
    for bad in ("江面\n乱帆", "第八章 乱帆"):
        send(admitted, rule, "main", ALLOW)
        send(admitted, rule, "volume", bad)
    assert session(admitted, rule)[0].result().title == "第1卷"


def test_case_E06_review_revoked_before_v05(admitted):
    rule = policy(admitted, "拟题")
    send(admitted, rule, "main", ALLOW)
    run, _ = session(admitted, rule)
    packet = run.gateway.prepare(run.job())
    assert run.gateway.approval.revoke(packet.frozen.fingerprint) == 1
    with pytest.raises((ValueError, PermissionError)):
        run.execute()


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E06_combined_leak_resubmit_only_new_name_and_lock_boundary(prepared):
    from novel.verify import titles

    _, case, _, _, before, *_ = prepared
    db = case[1].db
    opening = (titles, case, before)
    previous = policy(opening, "拟题")
    send(opening, previous, "main", ALLOW)
    send(opening, previous, "volume", "白帆")
    send(opening, previous, "title", ALLOW)
    old = session(opening, previous)[0].result()
    assert old.title == "白帆"
    original, _ = session(opening, previous)
    sent = original.sent()
    assert len(sent) == 1 and sent[0].slot == "既发材料"
    candidate = "c" * 64
    with pytest.raises(ValueError):
        session(opening, policy(opening, "序号"), candidate)
    data = chapter.proposal(prepared)
    chapter.send(prepared, "P07", data)
    after = chapter.send(prepared, "P02", chapter.report(data)).adopt().actual
    admitted = (titles, case, after)
    assert not db.read(lambda c: titles.confirm(c, after, old))
    current = db.read(lambda c: prepared[0].results(c, after).position.volume)

    def bound(heading=old, adopted=current):
        return db.read(lambda c: titles.ledger.published_volume(c, after, heading, adopted))

    assert bound()
    assert not bound(replace(old, title="白帆归来"))
    assert not bound(adopted=replace(current, receipt="错卷"))
    assert not bound(adopted=replace(current, index=2))
    duplicate = policy(admitted, "指定", given="白帆")
    assert session(admitted, duplicate, candidate)[0].status() == "I03"
    rule = policy(admitted, "拟题", history=sent)
    send(admitted, rule, "main", ALLOW, candidate)
    send(admitted, rule, "chapter", "东家", candidate)
    denial = dict(
        条目=[
            dict(
                范围="件1",
                决定="需改写",
                原句=[dict(材料别号="件1消息", 段号=1, 引句="东家")],
                依据=[
                    dict(材料别号="既发材料1", 段号=1, 引句="白帆"),
                    dict(材料别号="私有依据", 段号=1, 引句=SECRET),
                ],
                最小处置="仅换新标题",
                复查条件="不再暗示旧主",
            )
        ]
    )
    packet = send(admitted, rule, "title", denial, candidate)
    assert all(term in packet.compiled.user for term in ("白帆", "东家", SECRET))
    assert db.read(lambda c: titles.directory(c, after.book_id)) == (old,)
    with pytest.raises(ValueError):
        session(admitted, rule, candidate)[0].result()
    send(admitted, rule, "main", ALLOW, candidate)
    send(admitted, rule, "chapter", "江声", candidate)
    send(admitted, rule, "title", ALLOW, candidate)
    approved = session(admitted, rule, candidate)[0].result()
    assert (approved.title, approved.number, approved.version, approved.candidate) == (
        "江声",
        1,
        2,
        candidate,
    )
    assert db.read(lambda c: titles.directory(c, after.book_id)) == (old,)
    for stale in (
        replace(approved, title="江生"),
        replace(approved, candidate="a" * 64),
        replace(approved, version=3),
    ):
        assert not db.read(lambda c, item=stale: titles.confirm(c, after, item))
    assert db.read(lambda c: titles.confirm(c, after, approved))
    db.write(lambda c: titles.publish(c, after, approved))
    assert db.read(lambda c: titles.directory(c, after.book_id)) == (old, approved)
    assert bound()
    assert original.gateway.approval.revoke(sent[0].reason) == 1
    assert not bound()


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E06_given_volume_requires_unchanged_opening_or_sealed_predecessor(prepared):
    from novel.verify import titles

    planner, case, _, _, before, *_ = prepared
    opening = titles, case, before
    rule = policy(opening, "指定", given="白帆")
    send(opening, rule, "title", ALLOW)
    heading = session(opening, rule)[0].result()
    data = chapter.proposal(prepared)
    chapter.send(prepared, "P07", data)
    after = chapter.send(prepared, "P02", chapter.report(data)).adopt().actual

    def check_basis(c):
        adopted = planner.results(c, after).position.volume
        assert not titles.confirm(c, after, heading)
        assert titles.ledger.published_volume(c, after, heading, adopted)
        # Simulate a changed book head, including a chapter advance with no lock receipt.
        for field in (
            "memory",
            "permission",
            "commission",
            "instruction",
            "service",
            "last_chapter",
        ):
            changed = replace(after, snapshot_id="改" + field, **{field: getattr(after, field) + 1})
            c.execute("INSERT INTO book_snapshots VALUES(?,?,?,?,?,?,?,?,?)", astuple(changed))
            c.execute(
                "UPDATE book_head SET snapshot_id=? WHERE book_id=?",
                (changed.snapshot_id, changed.book_id),
            )
            assert not titles.ledger.published_volume(c, changed, heading, adopted)

    case[1].db.write(check_basis)


def test_case_E06_input_review_blocks_writer(admitted):
    rule = policy(admitted, "拟题", fallback=True)
    rejected = dict(
        条目=[
            dict(
                范围="件1",
                决定="需补证",
                原句=[],
                依据=[dict(材料别号="私有依据", 段号=1, 引句=SECRET)],
                最小处置="补入称谓与意象的可见依据。",
                复查条件="说明授权位置",
            )
        ]
    )
    send(admitted, rule, "main", rejected)
    run, _ = session(admitted, rule)
    assert run.status() == "pending"
    with pytest.raises(ValueError):
        run.execute()
    assert (
        run.db.read(
            lambda c: c.execute(
                "SELECT state,outcome FROM title_steps JOIN tasks USING(book_id,task_id) WHERE stage='writer'"
            ).fetchone()["outcome"]
        )
        == "empty"
    )


def test_case_E06_elastic_title_is_single_line_and_still_requires_approval(admitted):
    title = "渡船离岸的时候，有人隔着一江大雾喊出了他的小名"
    rule = policy(admitted, "拟题", minimum=3, maximum=6)
    assert len(title) > 20 and rule.valid(title, ()) and rule.valid("渡", ())
    for invalid in ("", " ", "渡\n口", "标题：渡", "第七章 归来"):
        assert not rule.valid(invalid, ())
    send(admitted, rule, "main", ALLOW)
    packet = send(admitted, rule, "volume", title)
    assert "仅交3至6字" not in packet.compiled.user
    with pytest.raises(ValueError, match="title_not_approved"):
        session(admitted, rule)[0].result()
    send(admitted, rule, "title", ALLOW)
    assert session(admitted, rule)[0].result().title == title
