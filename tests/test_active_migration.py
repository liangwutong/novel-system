"""T08. Rehearse a narrower P07 receiver with a real ledger and strictly synthetic replies."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap import config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import Domain, Kind, RecordRef, Request, Source
from novel.core.rights import RightsError, Rule, Selection
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.migration import (
    Migration,
    Switch,
    comparison_ready,
    decision,
    review_plan,
)
from novel.gateway.profiles.probes import FLASH_P07, ChapterProbe
from novel.gateway.profiles.registry import ProfileError
from novel.gateway.schema import Reply, ReplyError, ReplySchema
from novel.planning.compare.protocol import SCHEMA
from novel.planning.proposals.protocol import Another, Decline, Initial
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.routes import PRO
from novel.storage.commit import Change, pending
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite.sources import register
from novel.workflow import graph
from novel.writing.release import Assignment
from ops.story_gateway import assemble, standard_roles
from tests import test_active_examples as examples
from tests.test_active_modes import intercept
from tests.test_flash_wire import METER
from tests.test_planning_book import plan
from tests.test_planning_chapter import proposal
from tests.test_provider_response import event

pytestmark = pytest.mark.offline
P07 = RoundKey("P07")


def task(story, n, kind):
    r = story.registry
    head = story.gateway.committer.current()
    req = Request(r.book, "planning", n, f"演练{n}", head, {})
    item = graph.Task(n, kind, head.snapshot_id, "接收条件", "复查")
    r.db.write(lambda c: graph.add(c, r.book, req.run_id, (item,)))
    key = LogicalKey(f"{r.book}.task", req.run_id, "root", kind, "main", n)
    return req, r.service.claim(n, "复验", key)


def lock(story, path):
    commit = story.gateway.committer
    store = LocalMaterialStore(path, commit.book)
    text = "沈禾持有原账册。\n许川把船停在桥下。".encode()
    source = Source(Domain.FINAL, commit.book, 1, 1)
    pair = tuple(store.put(source, k, text) for k in (Kind.ORIGINAL, Kind.TEXT))

    def write(c, v):
        register(c, store, *pair)
        return Change(
            replace(v, snapshot_id="locked", last_chapter=1),
            (RecordRef(commit.book, "定稿", 1, 1),),
        )

    req = Request(
        commit.book, "planning", 16, "锁章", commit.current(), {"final": [1, 1, pair[1].sha256]}
    )
    locked = commit.lock(req, guard=lambda _: True, write=write)
    return locked.actual, lambda: store.read(pair[1])


def probe(story, cfg, move, n, candidate, active_evidence):
    """Bind only a synthetic profile. A candidate has no business grant or accepted output."""
    r = story.registry
    old_probe, _ = story._probes[move.before.mode]
    profile = replace(old_probe, receiver=candidate.receiver)
    r.freeze(profile, 0)
    meter, _ = story.gateway.billing(move.before.key, move.before)

    def send(p):
        req, lease = task(story, n, "check")
        blocks = tuple(
            Block(slot, text, RecordRef(r.book, "自拟", i, 1))
            for i, (slot, text) in enumerate(FLASH_P07, 1)
        )
        job = Job(
            req,
            ReplySchema(P07, ChapterProbe),
            blocks,
            p.receiver,
            "probe",
            "当场",
            0,
            0,
            profile=p,
        )
        answer = ChapterProbe(章号=1, 行动="沈禾亲手将原账册交给许川。")
        frame = event(PRO, answer.model_dump_json(), "stop", stream=False, usage=METER)
        frame["id"] = f"recheck-{n}"

        class Fixed:
            runtime = r.service.runtime

            def __call__(self, raw, *, fingerprint, verified):
                assert (
                    verified
                    and raw == packet.frozen.data
                    and fingerprint == packet.frozen.fingerprint
                )
                active_evidence(packet.compiled, packet.wire)
                return (json.dumps(frame).encode(),)

        gateway = replay_gateway(
            cfg,
            r.service,
            Authority(lambda *_: p.fingerprint),
            replay=Fixed(),
            registry=r,
            accounting=meter,
        )
        packet = gateway.prepare(job)
        delivery = gateway.dispatch(
            job,
            lease,
            expected=packet.frozen.fingerprint,
            check=lambda value: value == answer,
            write=lambda c, h, v, ref: Change(h, (RecordRef(r.book, "探针", n, 1),)),
        )
        return packet, delivery

    return profile, send


def materials(create, ledger, role):
    local, _ = create(P07)
    merge, example = create(RoundKey("P07", "merge"))
    use = replace(example.use, receiver=role)
    (source,) = example.selections
    with pytest.raises(RightsError, match="not_permitted"):
        example.reader.prepare(use, example.selections)
    grant = replace(
        source.grant,
        name="短期读例",
        rules=tuple(Rule(a, source.bounds, who) for a, who in use.needed()),
    )
    ledger.issue(grant)
    fresh = replace(example, use=use, selections=(Selection(grant, source.bounds),))
    return {local.schema.key: local, merge.schema.key: merge}, {
        example.use.receiver: example,
        role: fresh,
    }


def downstream(story, jobs, readings, version):
    """Use the original P07 field contract. A probe's short answer cannot be adopted."""
    action = plan()["分卷草案"][0]["关键行动"]
    answer = proposal((dict(近期行动=[dict(有序行动=action)]),))
    raw = json.dumps(answer, ensure_ascii=False)
    cases = set()

    def exercise(move, case, snapshot):
        assert snapshot == version
        cases.add(case)
        base = jobs[move.before.key]
        values = {
            "称谓与所知": "同名两位许川，只交给船夫。",
            "期限": "日落前。",
            "前情": "上卷末，船靠桥下。",
            "起点": "沈禾持有原账册。",
            "后文": "私有伏笔。",
        }
        blocks = tuple(replace(b, text=values.get(b.slot, b.text)) for b in base.blocks)
        job = replace(base, request=replace(base.request, expected=version), blocks=blocks)
        gateway = story.gateway._routes[story.profiles[job.schema.key]]
        pairs = []
        for profile in (move.before, move.after):
            ext = readings[profile.receiver] if profile.variant else None
            current = replace(job, profile=profile, receiver=profile.receiver, external=ext)
            packet = gateway.prepare(current)
            assert ("L08" in packet.compiled.template.parts) == profile.variant
            assert all(
                value in packet.compiled.user for name, value in values.items() if name != "后文"
            )
            schema = current.schema

            def valid(v):
                return v.model_dump() == answer

            if case == "truncation":
                with pytest.raises(ReplyError, match="truncated"):
                    schema.receive(packet.compiled, Reply(raw, "length"), check=valid)
            elif case == "tool_denied":
                with pytest.raises(PermissionError):
                    gateway.prepare(replace(current, tools=("查本书",)))
            value = schema.receive(packet.compiled, Reply(raw, "stop"), check=valid).value
            assert value.起点原句[0].原句 == "沈禾持有原账册。"
            point = value.场次与候选材料编号[0]
            assert point.停点 == "目送渡船" and not point.执笔待决项
            release = Assignment(给主笔的任务=value.必要结果及依据[0].行动.描述 + point.停点)
            assert "沈禾" in release.给主笔的任务 and "许川" in release.给主笔的任务
            assert "私有伏笔" not in release.给主笔的任务
            pairs.append((packet.wire, packet.frozen.fingerprint, release))
        a, b = pairs
        assert a[0] == b[0] and a[1] != b[1] and a[2] == b[2]
        return sha256(
            json.dumps(
                [
                    case,
                    snapshot.snapshot_id,
                    move.before.fingerprint,
                    move.after.fingerprint,
                    [p[1] for p in pairs],
                ]
            ).encode()
        ).hexdigest()

    return exercise, cases


def test_case_T08_active_migration_and_rollback(tmp_path, monkeypatch, active_evidence):
    def roles(who):
        keys = {*examples.KEYS, P07, RoundKey("W01")}
        yield from (item for item in standard_roles(who) if item.schema.key in keys)

    monkeypatch.setattr(examples, "standard_roles", roles)
    with examples.registered(tmp_path, monkeypatch, "deepseek", full=True) as (
        story,
        create,
        ledger,
        _,
    ):
        cfg = config.load_config(tmp_path / "deepseek.toml", environ={})
        gw, r = story.gateway, story.registry
        writer = story.profiles["W04"]
        intercept(story, writer, monkeypatch, active_evidence)
        writer_cap = story.probe(writer, send=True)
        story.probe("W01", send=True)
        old = story.profiles[P07]
        intercept(story, old, monkeypatch, active_evidence)
        initial = story.probe(old, send=True)
        role = replace(old.receiver, retention_seconds=1800)
        changes = []
        for p in gw._routes:
            if p.key.card == "P07" and p.purpose == "planning":
                updated = replace(p, receiver=role)
                changes.append(Switch(p, updated, updated.fingerprint))
        shifts = tuple(changes)
        base = next(s for s in shifts if s.before == old)
        new = base.after
        writer_job = story.bind(create(RoundKey("W04"))[0])
        review = examples.review(story, writer_job)
        lease = r.service.claim(
            18, "审批", LogicalKey(f"{r.book}.task", "planning", "root", "turn", "main", 18)
        )
        review.submit(gw, lease)
        packet = gw.prepare(writer_job)
        gw.approval.require(writer_job, packet)
        locked, text = lock(story, tmp_path / "locked")
        original = text()
        with monkeypatch.context() as patch:
            grant = examples.original.grant
            patch.setattr(examples.original, "grant", lambda idx: grant(idx, name="章计划读例"))
            jobs, readings = materials(create, ledger, role)
        exercise, cases = downstream(story, jobs, readings, locked)
        allowed = {p.fingerprint for p in gw._routes}

        def permit(p, auth):
            return p.fingerprint == auth and auth in allowed

        m = Migration(r, permit=permit, exercise=exercise)
        req, lease = task(story, 21, "migration")

        def apply(changes=shifts, reason="persistent"):
            return m.activate(req, lease, changes, reason=reason)

        for reason in ("rate_limited", "temporary", "permission", "drift", "content"):
            with pytest.raises(ProfileError, match="switch_not_permitted"):
                apply(reason=reason)
        with pytest.raises(ProfileError, match="receiver_bundle"):
            apply((base,))
        for attr in (
            dict(account="other"),
            dict(contract="f" * 64),
            dict(endpoint="https://other.invalid"),
        ):
            wrong = tuple(replace(s, after=replace(s.after, **attr)) for s in shifts)
            with pytest.raises(ProfileError, match="unsupported_replacement"):
                apply(wrong)
        assert r.require(old, 2) == initial and not cases
        with pytest.raises(ProfileError, match="role_authorization"):
            apply()
        with pytest.raises(ProfileError, match="probe_required"):
            m.resolve((old, new), 2)
        allowed.update(s.authorization for s in shifts)
        with pytest.raises(ProfileError, match="probe_required"):
            apply()
        staged, send = probe(story, cfg, base, 22, new, active_evidence)
        (capability,) = m.retest("book", (staged,), send=send)
        assert capability.mode == new.mode and capability.packet != initial.packet
        with pytest.raises(ProfileError, match="profile_changed"):
            r.require(new, 2)
        failed = Migration(r, permit=permit, exercise=lambda *_: None)
        with pytest.raises(ProfileError, match="rehearsal_failed"):
            failed.activate(req, lease, shifts, reason="retired")
        assert gw.committer.current() == locked
        assert not cases
        gw.approval.require(writer_job, packet)
        meter, _ = gw.billing(old.key, old)
        balance = meter.ledger.balance(r.book)
        result = apply()
        assert meter.ledger.balance(r.book) == balance
        assert apply() == result and result.actual.last_chapter == 1
        assert result.actual.service == locked.service + 1
        assert "downstream" in cases
        assert pending(r.db)[-1].kind == "rebuild"
        assert m.resolve((old, new), 2) == new and r.require(new, 2) == capability
        assert m.resolve((writer,), 2) == writer and r.require(writer, 2) == writer_cap
        with pytest.raises(ProfileError, match="chapter_boundary"):
            m.resolve((old, new), 1)
        with pytest.raises(PermissionError, match="missing_approval"):
            gw.approval.require(writer_job, packet)
        assert r.db.read(lambda c: graph.current(c, r.book, 19)["state"]) == "stale"

        class Closed:
            runtime = r.service.runtime

            def __call__(self, *args, **kwargs):
                pytest.fail("Reopening a migrated book must not resend a packet")

        mapped = tuple(
            replace(item, receiver=role) if item.schema.key.card == "P07" else item
            for item in roles({"deepseek": writer.receiver})
        )
        reopened = assemble(cfg, r.service, gw.authority, meter, mapped, replay=Closed())
        assert reopened.probe(P07) == capability and reopened.probe("W04") == writer_cap
        assert reopened.profiles["W04"] == writer
        merge = jobs[RoundKey("P07", "merge")]
        for ext in (None, readings[role]):
            job = reopened.bind(
                replace(
                    merge,
                    receiver=role,
                    external=ext,
                    request=replace(merge.request, expected=result.actual),
                )
            )
            assert job.profile.variant is (ext is not None) and job.profile.receiver == role
            with pytest.raises(PermissionError, match="missing_approval"):
                reopened.gateway.approval.require(job, reopened.gateway.prepare(job))

        previous, renew = probe(story, cfg, base, 23, old, active_evidence)
        (rebuilt,) = m.retest("resume", (previous,), send=renew)
        assert rebuilt.packet != initial.packet
        again, _ = downstream(story, jobs, readings, result.actual)
        revert = Migration(r, permit=permit, exercise=again)
        back = tuple(Switch(s.after, s.before, s.before.fingerprint) for s in shifts)
        item, claim = task(story, 24, "migration")
        balance = meter.ledger.balance(r.book)
        rollback = revert.rollback(item, claim, back)
        assert meter.ledger.balance(r.book) == balance
        assert rollback.actual.service == result.actual.service + 1
        assert m.resolve((old, new), 2) == old and r.require(old, 2) == rebuilt
        assert r.require(writer, 2) == writer_cap and original == text()
        assert gw.committer.snapshot("locked") == locked
        with pytest.raises(ProfileError, match="profile_changed"):
            r.require(new, 2)


def test_case_T08_active_stop_and_comparison(tmp_path, monkeypatch, active_evidence):
    with examples.registered(tmp_path, monkeypatch, "deepseek") as (story, create, _, _):
        r = story.registry
        writer = story.profiles["W04"]
        intercept(story, writer, monkeypatch, active_evidence)
        cap = story.probe(writer, send=True)
        assert decision("rate_limited") == "wait" and decision("unknown") == "recover"
        assert story.probe(writer) == cap
        story.probe("W01", send=True)
        r.invalidate(story.profiles["W01"], "type")
        with pytest.raises(ProfileError, match="profile_paused"):
            story.probe("W01", send=True)
        with pytest.raises(ProfileError, match="no_independent_review"):
            review_plan(RoundKey("W01"), "deepseek", {"google"})
        r.miss(writer, "first")
        r.miss(writer, "first")
        assert story.probe(writer) == cap
        r.miss(writer, "second")
        with pytest.raises(ProfileError, match="profile_paused"):
            story.probe(writer, send=True)

        job = create(examples.KEYS[2])[0]
        roles = (
            ReplySchema(RoundKey("P07", "compare"), Initial),
            ReplySchema(RoundKey("A01"), (Decline, Another)),
            ReplySchema(RoundKey("A02"), SCHEMA),
        )
        jobs = tuple(
            replace(
                job,
                request=replace(job.request, task_id=n, request_id=f"比较{n}"),
                schema=schema,
                receiver=replace(job.receiver, role=schema.key.card),
                reviewer=None,
            )
            for n, schema in enumerate(roles, 17)
        )
        contexts = ("first", "other", "anonymous")
        assert jobs[0].schema.route.model == jobs[1].schema.route.model == PRO
        assert comparison_ready(jobs, contexts)
        assert not comparison_ready(jobs, ("shared", "shared", "anonymous"))
        first, other, judge = jobs
        reused = replace(other, request=replace(other.request, request_id=first.request.request_id))
        assert not comparison_ready((first, reused, judge), contexts)
        assert not comparison_ready((first, other), contexts)
        assert not comparison_ready((first, other, None), contexts)
        assert not comparison_ready((first, other, judge), ("first", "first ", "other"))
