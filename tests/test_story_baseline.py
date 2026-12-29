"""D01 and D06 for one synthetic long serial. Real metered gateways, replay only."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.flash import tariff
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Request
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, Ledger, Reservation
from novel.prompts.compile import Block
from novel.workflow.lease import LeaseService
from ops import story_baseline as baseline
from ops.story_baseline import ROAD
from tests import test_commission_verify as verify
from tests.test_commission_intent import claim
from tests.test_commission_resolve import group, person, proposal
from tests.test_lease import Clock
from tests.test_library_processes import Tape
from tests.test_opening_memory import item

pytestmark = pytest.mark.offline


@pytest.fixture
def road(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "run.toml"
    path.write_text(
        'space="replay"\nbudget_fen=1000\npurposes=["summary","probe","planning"]\n[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = config.load_config(path, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    tape = Tape()
    tape.runtime = rt
    with catalog_database(cfg) as cat:
        meter = Accounting(Ledger(cat, rt), (tariff(),))
        yield cfg, meter, tape


def test_case_D01_road_frozen_book_spec_without_mutating_provider(road):
    cfg, meter, tape = road
    result = baseline.run(cfg, meter, replay=tape)
    assert result["stage"] == "D01" and not tape.calls and cfg.target_chars is None
    book = result["book"]
    assert intake.resume(cfg, book, runtime=tape.runtime)["last_chapter"] == 0
    with book_database(cfg, book) as db:
        source = db.read(
            lambda c: json.loads(c.execute("SELECT manifest FROM submissions").fetchone()[0])
        )
    assert source["target_chars"] == 1_500_000 and source["chapters"] is None
    assert source["form"] == "长篇" and source["viewpoint"] == ROAD.viewpoint
    assert len(source["files"]) == 1 and source["files"][0]["original_sha256"] == ROAD.digest()
    assert source["choices"]["target_chars"] == "submit" and all(source["presentation"].values())
    assert baseline.run(cfg, meter, replay=tape) == result
    with pytest.raises(intake.IntakeError, match="changed_configuration"):
        intake.resume(replace(cfg, budget_fen=100), book, runtime=tape.runtime)
    directory = cfg.run_dir / baseline.REQUEST
    (directory / "大纲.txt").write_text("未经核实的其他材料。")
    with pytest.raises(PermissionError, match="changed_road"):
        baseline.run(cfg, meter, replay=tape, send=True)
    assert not tape.calls


def test_case_D01_per_book_target_cannot_rewrite_prior_request(road):
    cfg, meter, tape = road
    baseline.run(cfg, meter, replay=tape)
    root = cfg.run_dir / baseline.REQUEST

    def resubmit(origin):
        return intake.submit(
            cfg,
            baseline.REQUEST,
            root / "大纲.txt",
            root / "清单.json",
            root / "成稿",
            runtime=tape.runtime,
            form="长篇",
            target_chars=2_000_000,
            target_origin=origin,
            viewpoint=ROAD.viewpoint,
            presentation=baseline.LAYOUT,
        )

    with pytest.raises(intake.IntakeError, match="invalid_submission"):
        resubmit("config")
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        resubmit("submit")
    (root / "清单.json").write_text('["extra.txt"]')
    with pytest.raises(PermissionError, match="changed_road"):
        baseline.run(cfg, meter, replay=tape, send=True)
    assert not tape.calls


def test_case_D06_road_disclosure_rejects_rewritten_excerpt_or_wrong_receiver(road):
    cfg, meter, tape = road
    root = baseline._files(cfg)
    with baseline.submission(
        cfg,
        baseline.REQUEST,
        root / "大纲.txt",
        root / "清单.json",
        root / "成稿",
        runtime=tape.runtime,
        form="长篇",
        target_chars=1_500_000,
        viewpoint=ROAD.viewpoint,
        presentation=baseline.LAYOUT,
    ) as (service, store):
        source, pin, head = baseline._source(service, store)
        authority, _ = baseline._rights(service, store, source, pin, head)
        req = Request(service.book, "intake", 2, "extract", head, {}, parent=1)
        ref = source.excerpt(1, 0, 1, len(ROAD.text().splitlines()[0]))
        block = Block("原段", ref.quote, ref)
        who = baseline.RECEIVER
        assert authority.lookup(req, block, who, "summary") == pin
        assert not authority.lookup(req, replace(block, text="替换段落"), who, "summary")
        assert not authority.lookup(req, block, replace(who, role="W04"), "summary")
        assert not authority.lookup(req, block, who, "planning")
        assert not authority.lookup(replace(req, run_id="other"), block, who, "summary")


def test_case_D06_road_does_not_retry_with_unknown_cost(road):
    cfg, meter, tape = road
    book = baseline.run(cfg, meter, replay=tape)["book"]
    request = Reservation(book, "held", "a" * 64, 1, 1000, 400, cfg.budget_fen, 0)
    meter.ledger.reserve(meter.policies[0], request)
    meter.ledger.unknown(request)
    prior = meter.ledger.balance(book)
    assert prior.held > 0
    with pytest.raises(PermissionError, match="unreconciled"):
        baseline.run(cfg, meter, replay=tape, send=True)
    assert meter.ledger.balance(book) == prior and not tape.calls


def frames():
    lines = ROAD.text().splitlines()
    quotes = [line.partition("。")[0] + "。" for line in lines]
    quotes.insert(6, "撕掉的回执不能再拿去领钱。")
    cases = [
        ("小伙子", "送信", "偏好"),
        ("罗峥", "跑了五年", "前史"),
        ("青崖村", "断邮", "开场"),
        ("杜柳", "争这趟活", "开场"),
        ("罗峥", "撕了", "未来硬要求"),
        ("罗峥", "挣到", "未来硬要求"),
        ("回执", "领钱", "禁令"),
        ("山口", "多通一日", "设定"),
        ("杜柳", "另起炉灶", "未来硬要求"),
        ("罗峥", "赔出去", "未来硬要求"),
        ("罗峥", "回家", "未来硬要求"),
    ]
    entities, verdicts, replies = [], [], []
    for start in range(1, 11, 2):
        records = []
        coverage = {start: [], start + 1: []}
        for n, ((name, action, kind), quote) in enumerate(zip(cases, quotes, strict=True), 1):
            p = n if n <= 6 else n - 1
            if p not in coverage:
                continue
            local = len(records) + 1
            records.append(item(local, p, quote, name, action, quote, kind=kind))
            coverage[p].append(local)
            entities.append(
                (
                    person(n, name, category="事项" if n > 3 else "地点" if n == 3 else "人物"),
                    p,
                    quote,
                )
            )
            verdicts.append(verify.line(p, n, quote))
        body = dict(
            条目=records,
            段落覆盖=[dict(段号=p, 条目序号=ids) for p, ids in coverage.items()],
            待回查=[],
        )
        replies.append((("I01", "main"), body))
    intent = claim(1, 10, quotes[-1], "明确", "未来硬要求", [11], quotes[-1])
    return [
        (("W01", "main"), {"条目": [{"范围": "件1", "决定": "可发送"}]}),
        *replies,
        (("P07", "main"), {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}),
        (("I02", "main"), proposal(group(entities))),
        (("I03", "independent"), dict(独读=[dict(段号=6, 必要含义=quotes[6], 仍可有的读法=[])])),
        (("I03", "compare"), verify.report(*verdicts)),
        (
            ("I04", "main"),
            dict(整书意图=[intent], 叙述与阅读感受=[], 可变处和待辨处=[], 可见短版=[]),
        ),
    ]


@pytest.mark.parametrize("second_lost", [False, True])
def test_case_D02_one_expired_first_batch_replacement_keeps_prior_hold(
    road, monkeypatch, second_lost
):
    cfg, meter, tape = road
    book = baseline.run(cfg, meter, replay=tape)["book"]
    tape.frames = frames()
    sent = []

    def transport(raw, *, fingerprint, verified):
        result = tape(raw, fingerprint=fingerprint, verified=verified)
        if tape.calls[-1][0] == ("I01", "main"):
            sent.append((fingerprint, meter.ledger.balance(book).held))
            if len(sent) == 1 or second_lost:
                raise ConnectionError("acceptance_unknown")
        return result

    transport.runtime = tape.runtime

    def run(through):
        return baseline.run(cfg, meter, replay=transport, send=True, through=through)

    with pytest.raises(PermissionError, match="recovery_scope"):
        run("replace-first")
    with pytest.raises(ConnectionError):
        run("first")
    _, hold = sent[0]
    assert hold > 0 and meter.ledger.balance(book).held == hold
    with pytest.raises(PermissionError, match="unreconciled"):
        run("replace-first")
    with book_database(cfg, book) as db:
        prior = LeaseService(db, tape.runtime).latest(2)
    expires = meter.ledger.db.read(
        lambda c: c.execute(
            "SELECT expires FROM model_attempts WHERE book=? AND call_id=?",
            (book, prior.input_sha256),
        ).fetchone()[0]
    )
    # The live pin does not admit this synthetic book. Rebind only the in-process replay.
    monkeypatch.setattr(baseline, "_INCIDENT", baseline._incident(prior, hold, expires))
    status = baseline.run(cfg, meter, replay=transport)
    assert status["tokens"] is None and status["settled_tokens"] == 330
    assert status["unknown_calls"] == 1 and status["held_nanoyuan"] == hold
    with pytest.raises(PermissionError, match="still_in_flight"):
        run("replace-first")
    tape.runtime.clock.seconds += 610
    with pytest.raises(PermissionError, match="unreconciled"):
        run("I01")
    with pytest.raises(PermissionError, match="recovery_scope"):
        baseline.run(
            cfg,
            replace(meter, replace_unknown=True),
            replay=transport,
            send=True,
            through="replace-first",
        )
    root = cfg.run_dir / baseline.REQUEST
    (root / "大纲.txt").write_text("不得替换原委托。")
    with pytest.raises(PermissionError, match="changed_road"):
        run("replace-first")
    (root / "大纲.txt").write_bytes(ROAD.text().encode())
    assert len(sent) == 1 and meter.replace_unknown is False
    tape.frames.insert(0, frames()[1])
    if second_lost:
        with pytest.raises(ConnectionError):
            run("replace-first")
        with pytest.raises(PermissionError, match="unreconciled"):
            run("replace-first")
        with pytest.raises(PermissionError, match="unreconciled"):
            run("first")
        assert meter.ledger.balance(book).held == sent[1][1]
    else:
        outcome = run("replace-first")
        assert outcome["batches_done"] == 1 and outcome["held_nanoyuan"] == hold
        assert outcome["unknown_calls"] == 1 and outcome["attempts"] == 3
        assert run("first") == outcome
        with pytest.raises(PermissionError, match="recovery_scope"):
            run("replace-first")
    assert len(sent) == 2 and sent[0][0] != sent[1][0] and sent[1][1] > hold
    assert len(tape.calls) == 3 and tape.calls[1] == tape.calls[2]
    assert meter.ledger.balance(book).held >= hold
    with book_database(cfg, book) as db:
        service = LeaseService(db, tape.runtime)
        assert service.attempt(2, 1) == prior and service.latest(2).attempt == 2
    if not second_lost:
        assert run("I01")["batches_done"] == 5 and len(sent) == 6
        assert meter.ledger.balance(book).held == hold


def test_case_D02_road_batches_keep_origin_limits_and_complete_coverage(road):
    cfg, meter, tape = road
    tape.frames = frames()[:2]
    outcome = baseline.run(cfg, meter, replay=tape, send=True, through="first")
    with book_database(cfg, outcome["book"]) as db:
        batches = db.read(
            lambda c: [
                tuple(row)
                for row in c.execute("SELECT first_no, last_no FROM extract_batches ORDER BY batch")
            ]
        )
        settings = db.read(
            lambda c: json.loads(c.execute("SELECT route FROM intake_analysis").fetchone()[0])
        )
    assert batches == [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10)]
    assert settings["max_output"] == 8000 and settings["reasoning"] == "high"
    assert outcome["stage"] == "I01_partial" and outcome["batches_done"] == 1
    assert not tape.frames


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("length", [False, True])
def test_case_D06_road_invalid_reread_bounds_resume_in_same_turn(road, again, length, monkeypatch):
    from novel.gateway.dispatch import DispatchError

    cfg, meter, tape = road
    tape.frames = frames()
    partial = dict(tape.frames[-2][1], 结论="材料不足", 待补原句=[6])
    tool = ("B03", "I03")
    item = dict(材料编号="M1", 起段偏移=-1, 止段偏移=-1, 疑点="交给谁", 用途="核指代")
    invalid = (tool, dict(决定="回读原段", 条目=[dict(item, 止段偏移=2)]))
    reason = "truncated" if length else "schema_error"
    if length:
        # Even a syntactically complete "continue" must be ignored on a length stop.
        invalid = (tool, {"决定": "继续"})
        dispatch = Tape.__call__

        def stopped(self, *args, **kw):
            cut = self.frames[0] is invalid
            (raw,) = dispatch(self, *args, **kw)
            if not cut:
                return (raw,)
            packet = json.loads(raw)
            packet["choices"][0]["finish_reason"] = "length"
            return (json.dumps(packet).encode(),)

        monkeypatch.setattr(Tape, "__call__", stopped)
    tape.frames[-2:-1] = [
        (("I03", "compare"), partial),
        (tool, {"决定": "继续"}),
        (tool, dict(决定="回读原段", 条目=[item])),
        invalid,
        invalid if again else (tool, {"决定": "继续"}),
        tape.frames[-3],
        (("I03", "compare"), verify.report(*partial["逐项核对"][5:7])),
    ]
    baseline.run(cfg, meter, replay=tape, send=True, through="I01")
    tape.runtime.clock.seconds += 65

    def run():
        return baseline.run(cfg, meter, replay=tape, send=True)

    with pytest.raises(DispatchError, match=reason):
        run()
    count = len(tape.calls)
    tape.runtime.clock.seconds += 100
    if again:
        with pytest.raises(DispatchError, match=reason):
            run()
        tape.runtime.clock.seconds += 100
        with pytest.raises(DispatchError, match="truncated" if length else "extraction_rejected"):
            run()
        assert len(tape.calls) == count + 1
    else:
        assert run()["stage"] == "D06" and not tape.frames
    assert "沿用本轮材料编号" in tape.calls[count][1]
    assert ROAD.text().splitlines()[4] in tape.calls[count][1]


def test_case_D06_road_probes_reread_only_when_verifier_needs_neighbor(road):
    cfg, meter, tape = road
    tape.frames = frames()
    partial = dict(tape.frames[-2][1], 结论="材料不足", 待补原句=[6])
    reread = dict(
        决定="回读原段",
        条目=[dict(材料编号="M1", 起段偏移=-1, 止段偏移=-1, 疑点="明确回执交给谁", 用途="核指代")],
    )
    tool = ("B03", "I03")
    tape.frames[-2:-1] = [
        (("I03", "compare"), partial),
        (tool, {"决定": "继续"}),
        (tool, reread),
        (tool, {"决定": "继续"}),
        tape.frames[-3],
        (("I03", "compare"), verify.report(*partial["逐项核对"][5:7])),
    ]
    baseline.run(cfg, meter, replay=tape, send=True, through="I01")
    tape.runtime.clock.seconds += 65
    result = baseline.run(cfg, meter, replay=tape, send=True)
    assert result["stage"] == "D06" and not tape.frames
    assert ROAD.text().splitlines()[4] in tape.calls[-4][1]
    assert ROAD.text().splitlines()[4] in tape.calls[-3][1]
    assert ROAD.text().splitlines()[4] not in tape.calls[-5][1]
    assert result["attempts"] == len(tape.calls)


def test_case_D06_road_profiles_meter_resume_and_no_examples(road):
    cfg, meter, tape = road
    tape.frames = frames()
    first = baseline.run(cfg, meter, replay=tape, send=True, through="first")
    assert (
        first["stage"] == "I01_partial"
        and first["batches_total"] == 5
        and first["batches_done"] == 1
    )
    assert baseline.run(cfg, meter, replay=tape, send=True, through="first") == first
    assert len(tape.calls) == 2
    extracted = baseline.run(cfg, meter, replay=tape, send=True, through="I01")
    assert extracted["stage"] == "I01" and extracted["candidates"] == 11
    tape.runtime.clock.seconds += 65
    result = baseline.run(cfg, meter, replay=tape, send=True)
    assert result["book"] == extracted["book"] and not tape.frames and result["stage"] == "D06"
    assert (
        result["records"] > 0
        and result["charged_nanoyuan"] == meter.ledger.balance(result["book"]).settled > 0
    )
    assert result["attempts"] == len(tape.calls) and result["tokens"] == len(tape.calls) * 330
    assert result["held_nanoyuan"] == 0 and "罗峥" not in json.dumps(result, ensure_ascii=False)
    assert all("罗峥" not in msg for (r, _), msg in tape.calls if r in ("P07", "W01"))
    lines = ROAD.text().splitlines()
    # Entire first two paragraphs, next paragraph only for context. No distant ending.
    assert all(line in tape.calls[1][1] for line in lines[:3]) and lines[3] not in tape.calls[1][1]
    assert lines[-1] in tape.calls[5][1] and lines[0] not in tape.calls[5][1]
    assert baseline.run(cfg, meter, replay=tape, send=True) == result
