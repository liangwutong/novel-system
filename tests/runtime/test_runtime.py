import hashlib
import json
import multiprocessing
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import build_runtime
from novel.core.runtime import (
    Event,
    LogicalKey,
    Phase,
    RuntimeViolation,
    remaining_ns,
    wake_at_ns,
)

from .controls import Case, Controller, InjectedStop, Progress, Step

pytestmark = pytest.mark.offline
NOW = datetime(2026, 12, 15, 0, 0, 0, 1, tzinfo=UTC)
A = LogicalKey("book", "origin", "parent", "evidence", "left", 1)
B = replace(A, branch="right")
A1 = Event(Phase.AFTER_SEND, A, 1)
A2 = Event(Phase.AFTER_RECEIVE, A, 2)
B1 = Event(Phase.AFTER_RECEIVE, B, 1)
C = Event(Phase.AFTER_COMMIT, A, 2)
LEASE = NOW + timedelta(seconds=90)
ORDER = ("left", "right", "third", "fourth")


def inputs():
    return {
        "initial": b"evidence:left+right",
        "objects": b"[]",
        "index": b"[]",
        "rights": b"synthetic:local:only",
        "lock": (Path(__file__).resolve().parents[2] / "uv.lock").read_bytes(),
        "tokenizer": b"not-used",
        "models": b"not-used",
        "prompts": b"not-used",
        "protocol": b"u11:1",
    }


FROZEN = tuple((key, hashlib.sha256(data).hexdigest()) for key, data in inputs().items())


def spec(*steps):
    return Case(
        name="U11-two",
        seed="01" * 32,
        initial_utc=NOW,
        initial_fen=100,
        versions=FROZEN,
        steps=steps,
    )


def start(cfg, case):
    return Controller(cfg, case, case.digest, inputs())


@pytest.fixture
def cfg(tmp_path):
    profile = tmp_path / "replay.toml"
    profile.write_text('space="replay"\nbudget_fen=100', encoding="utf-8")
    return load_config(profile, environ={})


def test_case_U11_formal_clock_entropy_retry_and_binding():
    config = load_config(environ={})
    runtime = build_runtime(config)
    assert runtime.scope.subject == config.subject
    assert runtime.scope.space == "development"
    assert runtime.clock.utc_now().tzinfo == UTC
    assert runtime.clock.monotonic_ns() <= runtime.clock.monotonic_ns()
    runtime.hit(Phase.BEFORE_CLAIM, A)
    runtime.ids.bind(A, "tx-123")
    runtime.ids.bind(A, "tx-123")
    assert runtime.ids.resolve(A) == "tx-123"
    assert runtime.ids.key_for("book", "tx-123") == A
    assert runtime.ids.key_for("book", "tx-123") != B
    chosen = runtime.choices.draw(A, "backoff", 1000)
    assert 0 <= chosen < 1000
    assert runtime.choices.draw(A, "backoff", 1000) == chosen
    shown = runtime.choices.order(A, "display", ORDER)
    assert sorted(shown) == sorted(ORDER)
    assert runtime.choices.order(A, "display", ORDER) == shown
    recovered = build_runtime(config)
    for record in runtime.choices.records():
        recovered.choices.restore(record)
    assert recovered.choices.draw(A, "backoff", 1000) == chosen
    assert recovered.choices.order(A, "display", ORDER) == shown


@pytest.mark.parametrize("space", ["development", "live", "production"])
def test_case_U11_replay_injection_blocked(cfg, tmp_path, space):
    controls = start(cfg, spec())
    uid = os.geteuid()
    accounts = {
        key: uid + i + 1 for i, key in enumerate(("development", "replay", "live", "production"))
    }
    accounts[space] = uid
    base = tmp_path / "base.toml"
    base.write_text(
        "[accounts]\n" + "\n".join(f"{k}={v}" for k, v in accounts.items()), encoding="utf-8"
    )
    profile = tmp_path / "actual.toml"
    profile.write_text(f'space="{space}"', encoding="utf-8")
    actual = load_config(profile, base=base, environ={})
    assert build_runtime(actual).scope.space == space
    with pytest.raises(RuntimeViolation):
        build_runtime(actual, replay=controls.ports)
    with pytest.raises(RuntimeViolation):
        build_runtime(cfg)
    # Valid replay controls for another configuration still cannot be reused.
    with pytest.raises(RuntimeViolation):
        build_runtime(replace(cfg, budget_fen=99), replay=controls.ports)


def test_case_U11_bindings_are_bijective(cfg):
    runtime = start(cfg, spec()).runtime
    runtime.ids.bind(A, "7")
    with pytest.raises(RuntimeViolation):
        runtime.ids.bind(B, "7")
    with pytest.raises(RuntimeViolation):
        runtime.ids.bind(A, "9")
    with pytest.raises(RuntimeViolation):
        runtime.ids.resolve(B)
    external = replace(A, domain="reference")
    runtime.ids.bind(external, "7")
    assert runtime.ids.key_for("book", "7") == A
    assert runtime.ids.key_for("reference", "7") == external
    with pytest.raises(RuntimeViolation):
        runtime.ids.key_for("reference", "8")
    assert len(runtime.ids.records()) == 2


def pair(cfg, first, prefix):
    # Real SQLite integer allocation. Only logical keys identify the branches.
    ordered = (first, B1 if first == A2 else A2)
    steps = {A2: Step(A2, after=(A1,)), B1: Step(B1)}
    case = spec(Step(A1, fault="disconnect"), *(steps[x] for x in ordered))
    control = start(cfg, case)
    runtime = control.runtime
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE identifiers(id INTEGER PRIMARY KEY)")
        for _ in range(prefix):
            db.execute("INSERT INTO identifiers DEFAULT VALUES")
        for key in (first.key, ordered[1].key):
            raw = db.execute("INSERT INTO identifiers DEFAULT VALUES").lastrowid
            runtime.ids.bind(key, str(raw))
        db.commit()
    finally:
        db.close()

    def run(key):
        presentation = runtime.choices.order(key, "show", ORDER)
        if key == A:
            with pytest.raises(ConnectionError):
                runtime.hit(A1.phase, key, attempt=1)
            assert presentation == runtime.choices.order(key, "show", ORDER)
            value = runtime.choices.draw(key, "backoff-2", 500)
            runtime.hit(A2.phase, key, attempt=2)
        else:
            value = runtime.choices.draw(key, "backoff-1", 500)
            runtime.hit(B1.phase, key)
        return runtime.ids.resolve(key), value, presentation

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {key: pool.submit(run, key) for key in (A, B)}
        control.wait_for(A1)
        control.wait_for(B1)
        control.release(A1)
        control.wait_for(A2)
        for event in ordered:
            control.release(event)
            futures[event.key].result(timeout=5)
    control.finish()
    values = [future.result() for future in futures.values()]
    logical = {runtime.ids.key_for("book", raw): (value, order) for raw, value, order in values}
    assert control.released == (A1, *ordered)
    return logical, runtime.ids.records(), runtime.choices.records()


def test_case_U11_shift_ids_swap_arrivals_and_retry(cfg):
    expected, ids, records = pair(cfg, A2, 0)
    shifted, other_ids, again = pair(cfg, B1, 40)
    assert {key for key in expected} == {A, B}
    assert (
        expected
        == shifted
        == {
            A: (267, ("left", "third", "fourth", "right")),
            B: (488, ("third", "right", "left", "fourth")),
        }
    )
    assert {r.key: r.samples for r in records if r.purpose == "show"} == {
        A: (1, 1, 1),
        B: (3, 0, 1),
    }
    assert ids != other_ids
    assert records == again and len(records) == 4
    assert all(record.algorithm and record.samples for record in records)


def test_case_U11_branch_inputs_frozen(cfg):
    choices = start(cfg, spec()).runtime.choices
    choices.order(A, "present", ORDER)
    with pytest.raises(RuntimeViolation):
        choices.order(A, "present", tuple(reversed(ORDER)))
    with pytest.raises(RuntimeViolation):
        choices.order(B, "present", ("left", "left"))
    with pytest.raises(RuntimeViolation):
        choices.draw(A, "present", 2)
    choices.draw(B, "retry", 5)
    with pytest.raises(RuntimeViolation):
        choices.draw(B, "retry", 7)
    for invalid in (False, -1, 0, 1.5):
        with pytest.raises(RuntimeViolation):
            choices.draw(B, "bad", invalid)


def test_case_U11_script_and_permissions_frozen(cfg):
    case = spec(Step(A1), Step(A2, after=(A1,)))
    for mismatch in (
        replace(case, seed="02" * 32),
        replace(case, initial_fen=90),
        replace(case, initial_utc=LEASE),
        replace(
            case, versions=tuple((k, "ab" * 32 if k == "rights" else v) for k, v in case.versions)
        ),
        replace(case, steps=(Step(A1, fault="disconnect"), Step(A2, after=(A1,)))),
    ):
        with pytest.raises(RuntimeViolation):
            Controller(cfg, mismatch, case.digest, inputs())
    with pytest.raises(RuntimeViolation):
        spec(Step(A2, after=(A1,)), Step(A1))
    with pytest.raises(RuntimeViolation):
        spec(Step(A1), Step(A1))
    with pytest.raises(RuntimeViolation):
        replace(case, versions=case.versions[1:])


def test_case_U11_no_early_or_surplus_event(cfg):
    control = start(cfg, spec(Step(A1), Step(A2, after=(A1,))))
    with pytest.raises(RuntimeViolation):
        control.release(A1)
    with pytest.raises(RuntimeViolation):
        control.runtime.hit(A2.phase, A2.key, A2.attempt)
    with pytest.raises(RuntimeViolation):
        control.runtime.hit(B1.phase, B1.key)
    with pytest.raises(RuntimeViolation):
        control.finish()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(control.runtime.hit, A1.phase, A, 1)
        control.wait_for(A1)
        with pytest.raises(RuntimeViolation):
            control.release(A2)
        control.release(A1)
        future.result(timeout=5)
    with pytest.raises(RuntimeViolation):
        control.release(A1)
    assert control.released == (A1,)


def crash_case():
    return spec(
        Step(A1, advance_us=30_000_000, fault="stop"),
        Step(A2, after=(A1,), advance_us=59_999_999),
        Step(C, after=(A2,), advance_us=1),
    )


def before_crash(cfg, output):
    control = start(cfg, crash_case())
    runtime = control.runtime
    runtime.ids.bind(A, "old-id")
    runtime.choices.order(A, "present", ORDER)
    with ThreadPoolExecutor(max_workers=1) as pool:
        step = pool.submit(runtime.hit, A1.phase, A, 1)
        control.wait_for(A1)
        control.release(A1)
        try:
            step.result(timeout=5)
        except InjectedStop:
            data = control.checkpoint(Progress(remaining_fen=63, lease_until=LEASE, attempts=1))
            output.write_bytes(data)
            output.with_suffix(".sha256").write_text(hashlib.sha256(data).hexdigest())
            os._exit(86)
    raise AssertionError("expected interruption")


def test_case_U11_process_restart_keeps_absolute_deadline(cfg, tmp_path):
    snapshot = tmp_path / "resume.json"
    process = multiprocessing.get_context("spawn").Process(
        target=before_crash, args=(cfg, snapshot)
    )
    process.start()
    process.join(timeout=15)
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
    assert process.exitcode == 86
    data = snapshot.read_bytes()
    expected = snapshot.with_suffix(".sha256").read_text()
    case = crash_case()
    control, progress = Controller.resume(cfg, case, case.digest, data, expected, inputs())
    assert progress == Progress(63, LEASE, 1)
    runtime = control.runtime
    assert runtime.clock.utc_now() == NOW + timedelta(seconds=30)
    assert runtime.clock.monotonic_ns() == 0
    assert wake_at_ns(runtime.clock, progress.lease_until) == 60_000_000_000
    assert runtime.ids.resolve(A) == "old-id"
    assert runtime.ids.key_for("book", "old-id") == A
    assert len(runtime.choices.records()) == 1
    assert runtime.choices.order(A, "present", ORDER) == start(cfg, case).runtime.choices.order(
        A, "present", ORDER
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        for event, left in ((A2, 1000), (C, 0)):
            future = pool.submit(runtime.hit, event.phase, A, event.attempt)
            control.wait_for(event)
            control.release(event)
            future.result(timeout=5)
            assert remaining_ns(runtime.clock, LEASE) == left
    control.finish()
    assert runtime.clock.monotonic_ns() == 60_000_000_000
    assert runtime.clock.utc_now() == LEASE
    with pytest.raises(RuntimeViolation):
        remaining_ns(runtime.clock, datetime(2026, 1, 1))
    with pytest.raises(RuntimeViolation):
        Controller.resume(cfg, case, case.digest, data + b" ", expected, inputs())
    with pytest.raises(RuntimeViolation):
        Controller.resume(replace(cfg, budget_fen=99), case, case.digest, data, expected, inputs())
    mutated = replace(case, seed="ff" * 32)
    with pytest.raises(RuntimeViolation):
        Controller.resume(cfg, mutated, mutated.digest, data, expected, inputs())
    # Even a re-hashed snapshot cannot override the deterministic draw.
    changed = json.loads(data)
    changed["choices"][0]["samples"][0] ^= 1
    invalid = json.dumps(changed, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(RuntimeViolation, match="choice_mismatch"):
        Controller.resume(
            cfg, case, case.digest, invalid, hashlib.sha256(invalid).hexdigest(), inputs()
        )


@pytest.mark.parametrize("artifact", Case.REQUIRED)
def test_case_U11_changed_material_refused_before_start(cfg, artifact):
    case = spec()
    with pytest.raises(RuntimeViolation):
        Controller(cfg, case, case.digest, {**inputs(), artifact: b"changed"})


def test_case_U11_reject_mixed_scopes(cfg):
    runtime = start(cfg, spec()).runtime
    runtime.require_scope(runtime.scope)
    with pytest.raises(RuntimeViolation):
        runtime.require_scope(replace(runtime.scope, space="live"))
    with pytest.raises(RuntimeViolation):
        runtime.require_scope(replace(runtime.scope, subject="other"))
    with pytest.raises(RuntimeViolation):
        runtime.require_scope(replace(runtime.scope, config_fingerprint="0" * 64))
