"""Real database, synthetic probes. No live workspace, credentials or external transport."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.flash import tariff
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request
from novel.core.runtime import LogicalKey, Scope
from novel.gateway.budget import Accounting, Ledger
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.probes import lookup, objects, seam, tools
from novel.gateway.profiles.registry import Registry
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from ops import flash_modes, flash_objects, flash_repair, flash_seam, flash_tools
from ops.flash import ORIGIN, permit_block
from ops.flash_receipts import _collect, cases, q03, read_trial, readonly
from tests.test_flash_objects import _audit, _chapter, _names
from tests.test_flash_seam_probe import ANSWER, CHOICE, ENDING, PART
from tests.test_flash_wire import METER
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


def _seed_modes(service, connect, queue):
    book = service.book
    Committer(service.db, service.runtime).accept(
        Request(book, "Q01", 1, "setup", replace(ORIGIN, book_id=book), {}),
        reserved_book=book,
        write=flash_modes._initialize,
    )
    for n in (1, 2):
        queue.append("春雨")
        job = flash_modes.stream_job(service.runtime.scope, n)
        gw = connect(service, job)
        gw.registry.freeze(job.profile, 1)
        packet = gw.prepare(job)
        lease = service.claim(n, "Q01", LogicalKey("Q01.task", "Q01", "root", "stream", "main", n))
        delivery = gw.dispatch(
            job,
            lease,
            expected=packet.frozen.fingerprint,
            check=lambda v: v == "春雨",
            write=lambda c, versions, accepted, ref, n=n: Change(
                versions, (RecordRef(book, "流式", n, 1),), successors=(2,) if n == 1 else ()
            ),
        )
        gw.registry.issue(job.profile, packet, delivery)


def _seed_tools(service, connect, queue, scenario, shelf, text):
    snap = flash_tools.setup(service)
    for n, value in enumerate((7, shelf, "南窗、" + text), 1):
        job = flash_tools.plan(service, snap, scenario, n)
        queue.append(value)
        flash_tools.execute(connect(service, job), job, send=True)


def _sample(tmp_path, key, *, revised=False):
    cfgfile = tmp_path / "replay.toml"
    cfgfile.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["probe"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = load_config(cfgfile, environ={})
    clock = Clock()
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    rt = build_runtime(cfg, replay=ReplayPorts(scope, clock, clock, clock.hit))
    catalog_path = tmp_path / "catalog.sqlite3"
    paths, queue, sent = {}, [], []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, verified, fingerprint):
            assert verified
            sent.append(fingerprint)
            request = json.loads(json.loads(raw)["body"])
            usage = dict(METER)
            if request["thinking"]["type"] == "enabled":
                usage["completion_tokens_details"] = {"reasoning_tokens": 2}
            reply = queue.pop(0)
            finish = "stop"
            if type(reply) is int:
                finish = "tool_calls"
                msg = dict(
                    content=None,
                    tool_calls=[
                        dict(
                            type="function",
                            id=f"call-{len(sent)}",
                            function=dict(
                                name="lookup_shelf", arguments=json.dumps(dict(index=reply))
                            ),
                        )
                    ],
                )
            else:
                msg = dict(content=json.dumps(reply) if isinstance(reply, dict) else reply)
                if reply == PART:
                    finish = "length"
                    usage.update(completion_tokens=12, total_tokens=82)
            stream = request["stream"]
            choice = {"delta" if stream else "message": msg, "finish_reason": finish}
            body = dict(
                model="deepseek-flash",
                id="synthetic-" + str(len(sent)),
                usage=usage,
                choices=[choice],
            )
            part = json.dumps(body).encode()
            return (b"data: " + part + b"\n\n", b"data: [DONE]\n\n") if stream else (part,)

    def connect(svc, job, pin="d" * 64):
        return replay_gateway(
            cfg,
            svc,
            Authority(permit_block(job, pin)),
            registry=Registry(svc),
            replay=Tape(),
            accounting=Accounting(Ledger(catalog, rt), (tariff(),)),
        )

    @contextmanager
    def create(book):
        path = paths[book] = tmp_path / f"{book}.sqlite3"
        with Database(path, subject=cfg.subject, book_id=book) as db:
            yield LeaseService(db, rt)

    choice = dict(决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？")
    with Database(catalog_path, subject=cfg.subject) as catalog:
        if key == "Q01":
            with create(flash_modes.BOOK) as service:
                _seed_modes(service, connect, queue)
            for case, value in zip(seam.CASES, (CHOICE, ANSWER, PART, ENDING), strict=True):
                with create(seam.book(case)) as service:
                    if revised and case == "resume":
                        queue.append("小满放下了笔。")
                        with pytest.raises(DispatchError, match="schema_error"):
                            flash_seam.exercise("resume", service, connect, send=True)
                        failed = service.latest(2)
                        assert flash_seam.exercise("resume2", service, connect, send=False) is None
                        queue.append(value)
                        fp = flash_seam.exercise("resume2", service, connect, send=True)
                        assert fp == flash_seam.exercise("resume2", service, connect, send=True)
                        assert failed == service.latest(2) and fp != failed.input_sha256
                    else:
                        queue.append(value)
                        flash_seam.exercise(case, service, connect, send=True)
                        if case == "resume":
                            with pytest.raises(DispatchError, match="resume_predecessor"):
                                flash_seam.exercise("resume2", service, connect, send=True)
            answers = {}
        elif key == "Q02":
            answers = dict(
                names_a=_names("names_a"),
                names_b=_names("names_b"),
                chapter=_chapter(),
                choice=choice,
            )
            for scenario, shelf, text in zip(
                tools.SCENARIOS, (8, 9, 10, 11), ("北窗", "无记录", "无权", "失败"), strict=True
            ):
                clock.seconds += 61  # Separate replay scenarios respect the real rolling limit.
                with create(lookup.book(scenario)) as service:
                    _seed_tools(service, connect, queue, scenario, shelf, text)
        else:
            answers = dict(audit_a=_audit(True), audit_b=_audit(False))
        for case, reply in answers.items():
            job = flash_objects.build(scope, case)
            with create(job.request.book_id) as svc:
                queue.append(reply)
                flash_objects.init(svc, job)
                flash_objects.exercise(connect(svc, job), job, case, True)
        job = flash_repair.build(scope, key)
        with create(job.request.book_id) as svc:
            queue.append(dict(Q01=CHOICE, Q02=choice, Q03=_audit(False))[key])
            flash_objects.init(svc, job)
            flash_repair.execute(connect(svc, job), job, send=True)
    assert not queue and len(sent) == len(cases(key)) + int(revised)

    @contextmanager
    def service_for(book):
        with readonly(paths[book], cfg.subject, book) as db:
            yield LeaseService(db, rt)

    def collect(pin="d" * 64):
        nonlocal catalog
        with readonly(catalog_path, cfg.subject) as catalog:
            rows = _collect(key, scope, service_for, lambda svc, job: connect(svc, job, pin))
        assert len(sent) == len(rows) + int(revised)
        return rows

    return scope, collect, clock, paths, catalog_path, service_for


@pytest.fixture
def books(tmp_path):
    return _sample(tmp_path, "Q03")


def test_case_Q01_read_seam_recovery_and_match_both_modes(tmp_path):
    scope, collect, _, paths, path, _ = _sample(tmp_path, "Q01")
    rows = collect()
    assert tuple(r["case"] for r in rows) == cases("Q01")
    assert [r["mode"] for r in rows[:2]] == ["off", "high"]
    assert all(r["stream"] for r in rows[:2])
    cut, resume = rows[4:6]
    assert cut["receipt"] is None and cut["finish"] == "length" and cut["charged_nanoyuan"] > 0
    assert resume["receipt"] and resume["finish"] == "stop" and resume["variant"] == "continue"
    with pytest.raises(PermissionError, match="live_disabled"):
        read_trial("Q01")
    with Database(path, subject=scope.subject) as catalog:
        catalog.write(
            lambda c: (
                c.execute("DELETE FROM model_attempts WHERE call_id=?", (cut["packet"],)).rowcount
            )
        )
    with pytest.raises(PermissionError, match="unreconciled"):
        collect()


def test_case_Q01_revised_resume_preserves_and_requires_first_rejection_cost(tmp_path):
    scope, collect, _, _, path, service_for = _sample(tmp_path, "Q01", revised=True)
    rows = collect()
    with service_for(seam.book("resume")) as svc:
        call, saved = seam.failed_resume(svc)
        assert saved.result.reply is None
        assert svc.latest(3).input_sha256 == rows[5]["packet"] != call.input_sha256
    with Database(path, subject=scope.subject) as catalog:
        catalog.write(
            lambda c: (
                c.execute(
                    "UPDATE model_attempts SET charged=NULL,state='unknown' WHERE call_id=?",
                    (call.input_sha256,),
                ).rowcount
            )
        )
    with pytest.raises(PermissionError, match="unreconciled"):
        collect()


def test_case_Q02_read_all_four_lookup_chains_and_require_selected_steps(tmp_path):
    scope, collect, _, paths, _, _ = _sample(tmp_path, "Q02")
    rows = collect()
    assert tuple(r["case"] for r in rows) == cases("Q02")
    assert [r["finish"] for r in rows[5:]] == ["tool_calls", "tool_calls", "stop"] * 4
    assert all(r["receipt"] and r["charged_nanoyuan"] > 0 for r in rows)
    assert "lookup_shelf" not in str(rows) and "南窗" not in str(rows)
    with pytest.raises(PermissionError, match="live_disabled"):
        read_trial("Q02")
    with pytest.raises(ValueError, match="unknown_trial"):
        read_trial("R03")
    b = lookup.book("failed")
    with Database(paths[b], subject=scope.subject, book_id=b) as db:
        db.write(
            lambda c: (
                c.execute(
                    "UPDATE tasks SET result_ref=(SELECT result_ref FROM tasks WHERE task_id=1) WHERE task_id=2"
                ).rowcount
            )
        )
    with pytest.raises(PermissionError, match="unselected_reply"):
        collect()


def test_case_Q03_read_only_fixed_set_and_replay_not_live(books):
    scope, collect, _, paths, catalog, service_for = books
    before = [p.read_bytes() for p in [*paths.values(), catalog]]
    result = collect()
    assert collect() == result
    assert [p.read_bytes() for p in [*paths.values(), catalog]] == before
    assert [v["case"] for v in result] == ["audit_a", "audit_b", "format"]
    assert all(v["space"] == "replay" and v["charged_nanoyuan"] > 0 for v in result)
    assert all(v["usage"]["reasoning_tokens"] == 2 for v in result)
    assert all(len(v["response_hash"]) == 64 for v in result)
    assert not any(w in str(result) for w in ("沈禾", "陆七", "synthetic-", "deepseek-live"))
    with pytest.raises(PermissionError, match="live_disabled"):
        q03()
    with service_for(objects.book("audit_a")) as svc:
        with pytest.raises(sqlite3.OperationalError):
            svc.db.read(lambda c: c.execute("DELETE FROM profile_capabilities"))


def test_case_Q03_unsettled_wrong_amount_and_expired(books):

    scope, collect, clock, _, path, _ = books
    clock.seconds += 86400
    with pytest.raises(PermissionError, match="expired"):
        collect()
    clock.seconds -= 86400
    with Database(path, subject=scope.subject) as catalog:
        catalog.write(lambda c: c.execute("UPDATE model_attempts SET charged=charged+1").rowcount)
    with pytest.raises(PermissionError, match="charge"):
        collect()
    with Database(path, subject=scope.subject) as catalog:
        catalog.write(
            lambda c: c.execute("UPDATE model_attempts SET charged=NULL,state='unknown'").rowcount
        )
    with pytest.raises(PermissionError, match="unreconciled"):
        collect()


def test_case_Q03_missing_capability_or_mutated_quotation(books):
    from novel.gateway.dispatch.journal import JournalError

    scope, collect, _, paths, _, service_for = books
    b = flash_objects.build(scope, "audit_b").request.book_id
    with Database(paths[objects.book("audit_b")], subject=scope.subject, book_id=b) as db:
        db.write(lambda c: c.execute("DELETE FROM profile_capabilities").rowcount)
    with pytest.raises(PermissionError, match="probe"):
        collect()
    a = flash_objects.build(scope, "audit_a").request.book_id
    with Database(paths[objects.book("audit_a")], subject=scope.subject, book_id=a) as db:
        db.write(lambda c: c.execute("UPDATE dispatch_replies SET content='{}'").rowcount)
    with pytest.raises(JournalError, match="corrupt_reply"):
        collect()


def test_case_Q03_readonly_rejects_grant_drift_and_inflight_db(books):
    scope, collect, _, paths, _, service_for = books

    with pytest.raises(PermissionError, match="wrong_attempt"):
        collect("e" * 64)
    job = flash_objects.build(scope, "audit_a")
    with service_for(job.request.book_id) as svc:
        rt = svc.runtime
    with Database(
        paths[objects.book("audit_a")], subject=scope.subject, book_id=job.request.book_id
    ) as db:
        Registry(LeaseService(db, rt)).invalidate(job.profile, "revoked")
    with pytest.raises(PermissionError, match="profile_paused"):
        collect()

    p = paths[objects.book("audit_b")]
    with closing(sqlite3.connect(p)) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE extra_frame(value TEXT)")
        c.commit()
        with (
            pytest.raises(PermissionError, match="database_busy"),
            readonly(p, scope.subject, flash_objects.build(scope, "audit_b").request.book_id),
        ):
            pytest.fail("must not ignore uncheckpointed WAL")
