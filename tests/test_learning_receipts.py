"""G13. Real G08 release and T12 call, contract evidence for subsequent planning decisions."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Domain, Kind, RecordRef, Source
from novel.core.rights import Action, Receiver, Rule, Window
from novel.core.runtime import Scope
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.learning.compose import Composer, Link, Offer, Target
from novel.learning.question import Desk, Permit, Topic
from novel.library.read import Ref
from novel.storage.commit import Change, Committer
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database
from novel.storage.sqlite.sources import register
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from novel.writing import receive
from tests import test_gateway_approval as w
from tests import test_learning_question as q
from tests import test_writing_receive as r
from tests.flash import WRITER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
PLAN = RecordRef("甲", "章计划", 1, 2)
BASIS = RecordRef("甲", "选用依据", 39, 1)
NEXT = RecordRef("甲", "待写", 2, 2)
FINAL = "她把账本还给了他。"
PIN = w.digest(FINAL.encode())


class Tape(q.Replies):
    fail = False

    def __call__(self, raw, *, fingerprint, verified):
        if json.loads(raw)["locator"]["card"] != "W04":
            return super().__call__(raw, fingerprint=fingerprint, verified=verified)
        assert verified and w.digest(raw) == fingerprint
        self.calls.append(json.loads(raw))
        if self.fail:
            raise ConnectionError("offline")
        return tuple(x.encode() for x in r.response("main", model="deepseek-flash"))


def accept(c, v):
    graph.create(c, "甲", "离线", "s1")
    graph.add(
        c,
        "甲",
        "离线",
        tuple(
            graph.Task(n, "write" if n == 2 else "check", "s1", "提交", "核对", chapter=1)
            for n in (1, 2, 3)
        ),
    )
    return Change(w.CURRENT, (w.LIMITS.source,), successors=(1, 2, 3))


@pytest.fixture
def case(tmp_path):
    from novel.learning import receipts as api

    base = tmp_path / "base.toml"
    base.write_text('[endpoints]\ndeepseek="https://api.deepseek.com"\n')
    conf = tmp_path / "run.toml"
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["planning","review","writer"]')
    cfg = replace(load_config(conf, base=base, environ={}), _identity=("replay", 501))
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    ext = r.example(tmp_path, writer=WRITER)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        Committer(db, rt).accept(
            replace(w.request(1), expected=w.ORIGIN), reserved_book="甲", write=accept
        )
        service = LeaseService(db, rt)
        tape = Tape(rt)
        gateway = replay_gateway(
            cfg,
            service,
            Authority(lambda *_: w.GRANT, ext.reader),
            replay=tape,
            approval=Approvals(service),
        )
        permit = Permit("a" * 64, 2, 3)
        desk = Desk(
            gateway,
            gateway,
            lambda _: permit,
            Receiver("L04", "deepseek", "cn", 0, False, False),
            w.REVIEWER,
        )
        topic = Topic(
            w.request(1),
            "交账",
            "语体",
            "主笔",
            "沈禾",
            1,
            0,
            1,
            w.block("任务", "交账", 1),
            (w.block("本书依据", "渡口", 2),),
            w.block("可变处", "犹豫", 3),
            w.block("外查限制", "仅过程", 4),
            ("沈禾",),
            sample=False,
            changed=True,
        )
        q.ask(desk, topic, tape, q.SAMPLE)
        tape.frames.append(("W01", {"条目": [w.ALLOW]}))
        desk.review(topic, q.owner(desk), 6)
        identity = w.digest(desk.release(topic))
        picked = ext.selections[0]
        ref = Ref(identity, 1, picked.grant.catalog)
        proof = Link(ref, "b" * 64, "c" * 64, (picked.bounds,), True, None)
        grant = replace(
            picked.grant,
            name="本地核对",
            purpose="review",
            rules=tuple(Rule(act, picked.bounds) for act in (Action.READ, Action.COMPARE)),
        )
        ext.reader.authority.issue(grant)

        def prepare(external=None):
            return receive.prepare(
                gateway,
                replace(w.request(2), branch="渡口"),
                r.scope(receive, False),
                blocks=r.BLOCKS,
                receiver=WRITER,
                reviewer=w.REVIEWER,
                viewpoint="沈禾",
                cutoff=0,
                moment=1,
                external=external,
            )

        target = Target(prepare().job, identity, (Offer(ref, picked.grant),), focus="停顿")
        compose = Composer(
            gateway.authority,
            resolve=lambda *_: target,
            learned=lambda i: (proof,) if i == identity else (),
        )
        package = compose.prepare(target.job.request, target.job.schema.key)
        draft = prepare(package.job.external)
        provenance = api.Provenance(
            ref, "同源甲", "d" * 64, "e" * 64, grant, prefix=(picked.bounds, "a" * 64)
        )
        data = SimpleNamespace(
            api=api,
            gateway=gateway,
            package=package,
            tape=tape,
            db=db,
            draft=draft,
            source=provenance,
            reader=LocalMaterialStore(tmp_path / "locked", "甲"),
            adoption=None,
            hit=None,
            grant=picked.grant,
            topic=topic,
        )

        def setup():
            return api.Ledger(
                gateway,
                compose,
                context=lambda _: api.Context(data.topic, permit, 1, "对象一", (data.source,)),
                selection=lambda c, p: data.adoption,
                landing=lambda c, p, n: data.hit,
                reader=data.reader,
                clearance=lambda c, p, issue: getattr(data, "resolved", None),
            )

        data.restart = setup
        data.ledger = setup()
        yield data


def stage(d):
    d.packet = d.ledger.stage(d.package)
    assert d.ledger.trace(d.packet).state == "拟发"
    d.tape.frames.append(("W01", {"条目": [w.ALLOW]}))
    r.approve(d.gateway, d.draft, 3)
    assert d.ledger.ready(d.package) == d.packet


def submit(d):
    stage(d)
    lease = w.claim(d.gateway, 2)
    sent = d.draft.submit(d.gateway, lease)
    assert sent.fingerprint == d.packet
    assert d.draft.submit(d.gateway, lease) == sent
    d.delivered = sent


def choose(d):
    version = d.grant.catalog
    d.adoption = d.api.Adoption(d.delivered.receipt.outputs[0], PLAN, BASIS, ((version, NEXT),))
    d.ledger.choose(d.packet)


def lock(d):
    final = Source(Domain.FINAL, "甲", 11, 4)
    pair = tuple(d.reader.put(final, k, FINAL.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))

    def save(c, v):
        register(c, d.reader, *pair)
        return Change(
            replace(v, snapshot_id="s2", last_chapter=1), (RecordRef("甲", "定稿", 11, 4),)
        )

    req = replace(w.request(3), request_id="定稿", payload={"final": [11, 4, PIN]})
    d.gateway.committer.lock(req, guard=lambda _: True, write=save)
    d.hit = d.api.Landing(PLAN, Window(1, 0, 1, len(FINAL)), PIN, RecordRef("甲", "变化", 1, 1))
    d.ledger.land(d.packet, 1)


def test_case_G13_delivered_chosen_and_final_are_independent(case):
    d = case
    submit(d)
    assert d.restart().trace(d.packet).state == "已发送"
    assert d.ledger.find(decision="交账", subject="对象一") == (d.packet,)
    assert not d.ledger.find(chapter=1)
    choose(d)
    d.ledger.choose(d.packet)
    assert d.restart().trace(d.packet).state == "已选"
    assert d.ledger.find(plan=PLAN) == (d.packet,)
    lock(d)
    d.ledger.land(d.packet, 1)
    assert d.restart().trace(d.packet).state == "已写"
    assert d.ledger.trace(d.packet).transport == "complete"
    assert d.ledger.find(chapter=1, version=d.grant.catalog) == (d.packet,)
    assert d.ledger.lines(d.packet, 1)[0].quote == FINAL
    assert len(d.tape.calls) == 4


def test_case_G13_stale_prefix_or_source_requires_reselection(case):
    d = case
    stage(d)
    source = d.source
    for change in (dict(index="1" * 64), dict(search="f" * 64), dict(prefix=None)):
        d.source = replace(source, **change)
        with pytest.raises(PermissionError):
            d.ledger.ready(d.package)
    d.topic = replace(d.topic, decision="另一件事")
    with pytest.raises(PermissionError):
        d.ledger.stage(d.package)


def test_case_G13_unknown_is_not_sent_and_no_retry_or_late_adoption(case):
    d = case
    stage(d)
    d.tape.fail = True
    with pytest.raises(ConnectionError):
        d.draft.submit(d.gateway, w.claim(d.gateway, 2))
    assert d.restart().trace(d.packet).state == "发送未知"
    with pytest.raises(PermissionError):
        d.ledger.ready(d.package)
    d.ledger.stop(d.grant.catalog, d.grant.fingerprint, "display")
    assert d.ledger.trace(d.packet).quarantine
    with pytest.raises(PermissionError):
        d.ledger.choose(d.packet)


def test_case_G13_revoke_only_matching_revision_and_keep_review_separate(case):
    d = case
    submit(d)
    choose(d)
    assert not d.ledger.stop("9" * 64, d.grant.fingerprint, "display")
    assert not d.ledger.trace(d.packet).quarantine
    assert d.ledger.stop(d.grant.catalog, d.grant.fingerprint, "display") == (d.packet,)
    assert d.restart().trace(d.packet).review == (NEXT,)
    assert d.ledger.compare(d.packet, d.source.comparison)
    with pytest.raises(PermissionError):
        d.ledger.ready(d.package)
    d.ledger.stop(d.grant.catalog, d.source.comparison.fingerprint, "compare")
    with pytest.raises(PermissionError):
        d.ledger.compare(d.packet, d.source.comparison)


def test_case_G13_delivery_hold_does_not_touch_final_text(case):
    d = case
    submit(d)
    choose(d)
    lock(d)
    d.ledger.stop(d.grant.catalog, d.grant.fingerprint, "display")
    d.ledger.delivery()
    d.ledger.flag(d.packet, BASIS)
    with pytest.raises(PermissionError):
        d.restart().delivery()
    assert d.ledger.lines(d.packet, 1)[0].quote == FINAL
    with pytest.raises(PermissionError):
        d.ledger.resolve(d.packet, BASIS)
    d.resolved = RecordRef("甲", "复核", 1, 1)
    d.ledger.resolve(d.packet, BASIS)
    assert d.db.read(d.restart().delivery)


def test_case_G13_revoke_queued_packet_blocks_actual_t12_after_approval(case):
    d = case
    d.packet = d.ledger.stage(d.package)
    with pytest.raises(PermissionError, match="missing_approval"):
        d.ledger.ready(d.package)
    stage(d)
    d.ledger.stop(d.grant.catalog, d.source.search, "display")
    with pytest.raises(PermissionError, match="permission_closed"):
        d.ledger.stage(d.package)
    with pytest.raises(PermissionError, match="missing_approval"):
        d.draft.submit(d.gateway, w.claim(d.gateway, 2))
    assert d.ledger.trace(d.packet).state == "拟发"
    assert len(d.tape.calls) == 3


def test_case_G13_candidate_must_match_commit_and_locked_line(case):
    d = case
    submit(d)
    d.adoption = d.api.Adoption(PLAN, PLAN, BASIS, ())
    with pytest.raises(PermissionError, match="wrong_candidate"):
        d.ledger.choose(d.packet)
    d.adoption = replace(
        d.adoption, candidate=d.delivered.receipt.outputs[0], dependencies=(("9" * 64, NEXT),)
    )
    with pytest.raises(PermissionError, match="unrelated_source"):
        d.ledger.choose(d.packet)
    choose(d)
    d.hit = d.api.Landing(PLAN, Window(1, 0, 1, len(FINAL)), PIN, BASIS)
    with pytest.raises(PermissionError, match="not_locked"):
        d.ledger.land(d.packet, 1)
    lock(d)
    d.hit = replace(d.hit, sha256="9" * 64)
    with pytest.raises(PermissionError, match="wrong_final_line"):
        d.ledger.land(d.packet, 1)
    assert d.ledger.lines(d.packet, 1)[0].sha256 == PIN


def test_case_G13_recheck_release_and_recovery_holds(case):
    d = case
    stage(d)
    assert d.gateway.approval.revoke(d.package.identity) == 1
    with pytest.raises(PermissionError):
        d.ledger.ready(d.package)


def test_case_G13_revoke_display_while_unlocked_does_not_license_other_grants(case):
    d = case
    submit(d)
    assert d.db.read(lambda c: d.api.guard_candidate(c, "甲", 2)) == d.packet
    grant = d.source.comparison
    permits = d.gateway.authority.reader.authority
    permits.revoke(d.grant)
    d.ledger.stop(d.grant.catalog, d.grant.fingerprint, "display")
    assert d.ledger.trace(d.packet).quarantine
    with pytest.raises(PermissionError):
        choose(d)
    with pytest.raises(PermissionError, match="draft_quarantined"):
        d.db.read(lambda c: d.api.guard_candidate(c, "甲", 2))
    reading = d.ledger.compare(d.packet, grant)
    assert reading.use.mode is Action.COMPARE
    assert reading.citations == d.package.compiled.reading.citations
    with pytest.raises(PermissionError):
        d.ledger.compare(d.packet, replace(grant, revision=2))
    permits.revoke(grant)
    with pytest.raises(ValueError):
        d.ledger.compare(d.packet, grant)


def test_case_G13_index_revision_invalidates_cache_without_tainting_locked_text(case):
    d = case
    submit(d)
    choose(d)
    assert d.ledger.stop(d.grant.catalog, d.source.index, "index") == (d.packet,)
    assert d.db.read(lambda c: d.api.guard_candidate(c, "甲", 2)) == d.packet
    assert not d.ledger.trace(d.packet).review
    with pytest.raises(PermissionError):
        d.ledger.ready(d.package)
    lock(d)
    assert d.ledger.lines(d.packet, 1)[0].quote == FINAL
