"""T12. W04 follows a separate W01 through actual T09, task and permission ports."""

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import RightsError, Selection
from novel.core.runtime import Scope
from novel.gateway.approval import Approvals
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.prompts.compile import Budget, External
from novel.prompts.routes import compatibility
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests import test_rights as rights
from tests.test_gateway_approval import (
    ALLOW,
    BASIS,
    CURRENT,
    GRANT,
    LIMITS,
    ORIGIN,
    REVIEWER,
    URLS,
    WRITER,
    block,
    claim,
    digest,
    encode,
    frame,
    request,
)
from tests.test_lease import Clock
from tests.transport import Replay

pytestmark = pytest.mark.offline
TEXT = "雨还没停。\r\n\r\n“回读原段？第一章都湿透了。”\n沈禾递出账册。"
BLOCKS = (
    block("接缝", "船靠岸了。", 5),
    block("本书原段", "她揪住船篷。", 4),
    block("规则", "尚不得开封。", 3),
    block("现场", "渡口，许川在场。", 2),
    block("叙述", "第三人称。", 1),
)


@pytest.fixture
def api():
    from novel.writing import receive

    return receive


def scope(api, trial=True):
    return api.Scene(1, 1, 1, 6, 40, "船靠岸", "交出账册", "沈禾交账", "动作可自定", trial=trial)


@pytest.mark.parametrize(
    "bad",
    [
        "拒答",
        "。\n，！",
        "  ",
        "第一章 夜渡\n" + TEXT,
        "【正文】\n" + TEXT,
        "以下是续写的正文：\n" + TEXT,
        "版本一：风紧了。\n版本二：雨急了。",
        "她在等人。\n写作说明：此处铺垫。",
        "目录\n第一章 夜色\n第二章 夜雨",
        "旧友。\n<tool_call>查本书</tool_call>",
        '{"正文":"她把账册递了出去。"}',
        '{"版本":1}\n她把账册递了出去。',
    ],
)
def test_case_T12_reject_mixed_or_empty(api, bad):
    assert not api.accepts(bad, scope(api))


def test_case_T12_count_and_keep_narrative_text(api):
    assert api.count("甲 3１！A\n🙂") == 4
    assert api.accepts(TEXT, scope(api))
    assert api.accepts("账清了。", scope(api))
    assert api.accepts("“拒答。”沈禾放下账册。", scope(api))
    assert api.accepts("雨没有停。" * 20, scope(api))
    assert "6至40" not in scope(api).instruction("沈禾")
    assert api.accepts("“准备交付。”沈禾没有松手。", scope(api))


def example(path, *, writer=WRITER):
    from datetime import timedelta

    from tests.test_lease import NOW

    index, pin = rights.bundle(path / "pack")
    reader, ledger = rights.reader(path, (pin,))
    reader = replace(reader, project="甲", now=lambda: NOW)
    use = replace(rights.USE, project="甲", purpose="writer", receiver=writer, reviewer=REVIEWER)
    rules = tuple(
        replace(r, receiver={"W01": REVIEWER, "W04": writer}[r.receiver.role]) if r.receiver else r
        for r in rights.RULES
    )
    grant = replace(
        rights.grant(index),
        project="甲",
        purpose="writer",
        rules=rules,
        start=NOW,
        until=NOW + timedelta(days=1),
    )
    ledger.issue(grant)
    return External(reader, use, (Selection(grant, rights.MID),), "怎样用停顿表现犹豫？")


VECTORS = Path(__file__).parent / "fixtures/T12/packets.v1.json"
PIN = "a717cffbd24be90a30d5ce1b2ae85923633466f6ee11e9f8c2fcf38982b4481b"
PINS = {
    "plain": "9fe5b20cb6002fdf205a6c937cdc57cb7d228e102f6885283ccc379af54179e6",
    "example": "64904d4a51f43d0d206027a0c99a94d5780382c1d6e9626259d5528992068a8d",
    "main": "dc5a1a973e028e2cfb3f4c860c04e58fab78d13954afa8097b694c6979084e5c",
    "withdraw": "196bd3e5fd521ef9d9754d0dae6c6a7d072bb9a6071cf7a3ee8a52d68f0ec21c",
    "cut": "49c2dcf4317b25fe9e5a1811bdca04bd6956a09fbd049ef5b3ccb55d4e941dfd",
    "truncated": "88cae5abf20cb55b19172b8ebabf4f191cc25a1b581e59e977ac8d70129292b5",
    "unmetered": "8978a13f3e816da86657af33a1f8ecda025c6356f560031fa5f81c1e81020718",
    "mixed": "307b4bcf1f15da26abf01dd167e2fcf37eda09281d5bbf61b3feb49f1dbc07e8",
    "oversize": "30bdb8ada4f500ee391f883ed4b3aa2a946a507e4bedc8335a651b626d7f0223",
}


def response(case, *, model="kimi-k3.1-pro"):
    def chunk(delta, finish=None):
        return [{"index": 0, "delta": delta, "finish_reason": finish}]

    text = {"mixed": "版本一：她把账本递给他。\n版本二：他抢了过去。", "oversize": "字" * 41}.get(
        case, TEXT
    )
    archived = model == "kimi-k3.1-pro"
    parts = [
        chunk({"role": "assistant", "reasoning_content": "禁止留存" if archived else None}),
        chunk({"content": text[:5]}),
    ]
    if case != "cut":
        parts.append(chunk({"content": text[5:]}, "length" if case == "truncated" else "stop"))
        if archived and case != "unmetered":
            parts.append([])
    frames = []
    for choices in parts:
        row = {"id": "river", "model": model, "choices": choices}
        if not choices or (not archived and case != "unmetered" and choices[0]["finish_reason"]):
            row["usage"] = {
                "prompt_tokens": 740,
                "completion_tokens": 95,
                "completion_tokens_details": {"reasoning_tokens": 53 if archived else 0},
            }
        frames.append("data: " + encode(row).decode() + "\n\n")
    return frames if case == "cut" else frames + ["data: [DONE]\n\n"]


def bundle(case):
    raw = VECTORS.read_bytes()
    assert digest(raw) == PIN
    vectors = json.loads(raw)
    order = {
        "example": ("review-example", "example"),
        "withdraw": ("review-example", "review-again", "plain"),
        "main": ("review-main", "main"),
    }.get(case, ("review-plain", "plain"))
    events = []
    for i, name in enumerate(order):
        request_ = vectors[name]
        frames = [frame("W01", [ALLOW]).decode()] if name.startswith("review") else response(case)
        events.append(
            dict(
                name=name,
                request=request_,
                sha256=digest(encode(request_)),
                after=list(order[:i]),
                bindings={},
                frames=frames,
                output_marks=[],
                fault=None,
                evidence=False,
            )
        )
    deps = dict(
        rules="T12",
        models=["deepseek-v4-pro", "kimi-k3.1-pro"],
        materials=PIN,
        protocol="W04-text",
        prompts=["W01", "W04", "L08"],
    )
    return encode(
        dict(
            schema=1,
            case="T12-" + case,
            reviewed=True,
            dependencies=deps,
            initial="s1",
            assertions=["one_response", "trial", "approval"],
            events=events,
        )
    ), deps


@pytest.fixture
def setup(tmp_path, api):
    base, profile = tmp_path / "base.toml", tmp_path / "profile.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    profile.write_text('space="replay"\nbudget_fen=100\npurposes=["writer","review"]')
    cfg = replace(load_config(profile, base=base, environ={}), _identity=("replay", 501))
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    ext = example(tmp_path)

    def begin(case):
        def accept(c, current):
            graph.create(c, "甲", "离线", "s1")
            graph.add(
                c,
                "甲",
                "离线",
                (
                    graph.Task(1, "check", "s1", "审阅", "核对"),
                    graph.Task(
                        2, "write" if case == "main" else "trial", "s1", "交接", "正文", chapter=1
                    ),
                    graph.Task(3, "check", "s1", "复核", "核对"),
                ),
            )
            return Change(CURRENT, (LIMITS.source,), successors=(1, 2, 3))

        Committer(db, runtime).accept(
            replace(request(1), expected=ORIGIN), reserved_book="甲", write=accept
        )
        service = LeaseService(db, runtime)
        data, deps = bundle(case)
        replay = Replay(runtime, data, PINS[case], dependencies=deps)
        authority = Authority(lambda *_: GRANT, ext.reader)
        gateway = replay_gateway(
            cfg, service, authority, replay=replay, approval=Approvals(service)
        )

        def prepare(*, external=None, scene=None, blocks=BLOCKS, **options):
            return api.prepare(
                gateway,
                replace(request(2), branch="渡口"),
                scene or scope(api, case != "main"),
                blocks=blocks,
                receiver=WRITER,
                reviewer=REVIEWER,
                viewpoint="沈禾",
                cutoff=0,
                moment=1,
                external=external,
                **options,
            )

        return gateway, prepare, replay, ext

    # The signed T12 packets remain on the archived route, also when shared with MB.
    with compatibility(), Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        yield begin


def approve(gateway, draft, number=1):
    review = gateway.approval.prepare(
        gateway,
        request(number),
        (draft.job,),
        limits=LIMITS,
        basis=BASIS,
        step=1 if number == 1 else 2,
    )
    return review.submit(gateway, claim(gateway, number))


@pytest.mark.parametrize("case", ["example", "plain", "main"])
def test_case_T12_receive_exact_candidate_or_isolated_trial(setup, api, case):
    gateway, prepare, replay, ext = setup(case)
    draft = prepare(external=ext if case == "example" else None)
    packet = gateway.prepare(draft.job)
    names = [b.slot for b in packet.compiled.manifest]
    sample = ["阅读问题", "外部范例"] if case == "example" else []
    assert names == ["任务", "叙述", "现场", "规则", *sample, "本书原段", "接缝"]
    assert packet.compiled.user.endswith("船靠岸了。")
    assert ("L08" in packet.compiled.template.parts) == bool(sample)
    assert ("灯亮。" in packet.compiled.user) == bool(sample)
    assert not packet.compiled.tools and not packet.compiled.output_format
    approve(gateway, draft)
    lease = claim(gateway, 2)
    record = draft.submit(gateway, lease)
    assert draft.submit(gateway, lease) == record
    assert not record.receipt.successors and record.receipt.actual == CURRENT
    service = gateway.service
    row = service.db.read(lambda c: c.execute("SELECT * FROM writing_candidates").fetchone())
    assert row["text_sha256"] == digest(TEXT.encode()) and row["chars"] == api.count(TEXT)
    assert row["mode"] == draft.scene.key.mode and "灯亮。" not in row["origins"]
    assert bool(json.loads(row["origins"])["reading"]) == bool(sample)
    result = journal.load(service.db, service.latest(2)).result
    assert result.usage.completion_tokens == 95 and result.reply.content == TEXT
    assert "禁止留存" not in repr(result)
    if case == "main":
        assert record.receipt.outputs[0].category == "待核稿"
        with pytest.raises(PermissionError):
            draft.read_trial(gateway, record)
    else:
        assert draft.read_trial(gateway, record) == TEXT
        assert record.receipt.outputs[0].category == "试稿"
        leaked = replace(BLOCKS[1], source=record.receipt.outputs[0], text=TEXT)
        with pytest.raises(PermissionError, match="draft_materials"):
            prepare(blocks=(*BLOCKS, leaked))
        if case == "example":
            ext.reader.authority.revoke(ext.selections[0].grant)
            with pytest.raises(RightsError):
                draft.read_trial(gateway, record)
        with pytest.raises(sqlite3.IntegrityError, match="isolated_trial"):
            service.db.write(
                lambda c: graph.add(
                    c,
                    "甲",
                    "离线",
                    (graph.Task(4, "check", "s1", "后继", "错误"),),
                    (graph.Edge(4, 2),),
                )
            )
    assert service.db.read(lambda c: c.execute("SELECT COUNT(*) FROM sources").fetchone()[0]) == 0
    replay.finish()


def test_case_T12_withdraw_example_then_require_a_fresh_review(setup):
    gateway, prepare, replay, ext = setup("withdraw")
    old = prepare(external=ext)
    approve(gateway, old)
    ext.reader.authority.revoke(ext.selections[0].grant)
    lease = claim(gateway, 2)
    with pytest.raises(RightsError):
        old.submit(gateway, lease)
    clean = prepare()
    message = gateway.prepare(clean.job).compiled
    assert clean.fingerprint != old.fingerprint and message.template.parts == ("B02", "W04")
    assert "阅读问题" not in message.user and "灯亮。" not in message.user
    with pytest.raises(PermissionError, match="missing_approval"):
        clean.submit(gateway, lease)
    assert len(replay.receipts()) == 1 and gateway.service.latest(2) is None
    approve(gateway, clean, 3)
    assert clean.read_trial(gateway, clean.submit(gateway, lease)) == TEXT
    replay.finish()


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("mixed", "schema_error"),
        ("cut", "interrupted"),
        ("truncated", "truncated"),
        ("unmetered", "missing_usage"),
    ],
)
def test_case_T12_incomplete_or_mixed_never_a_candidate(setup, case, status):
    gateway, prepare, replay, _ = setup(case)
    draft = prepare()
    approve(gateway, draft)
    with pytest.raises(PermissionError, match=status):
        draft.submit(gateway, claim(gateway, 2))
    service = gateway.service
    call = service.latest(2)
    saved = journal.load(service.db, call)
    assert saved.status == status
    if case in ("cut", "truncated"):
        assert call.state == "fragment" and saved.result.reply.content == (
            TEXT[:5] if case == "cut" else TEXT
        )
    assert (
        service.db.read(
            lambda c: c.execute("SELECT COUNT(*) FROM writing_candidates").fetchone()[0]
        )
        == 0
    )
    assert gateway.committer.current() == CURRENT
    replay.finish()


def test_case_T12_reject_changed_revision_and_trial_promotion_before_send(setup, api):
    gateway, prepare, replay, _ = setup("plain")
    draft = prepare()
    for scene in (replace(scope(api), revision=2), scope(api, False)):
        with pytest.raises(PermissionError, match="wrong_draft_task"):
            prepare(scene=scene)
    with pytest.raises(PermissionError):
        prepare(blocks=(*BLOCKS, replace(BLOCKS[2], scope="private")))
    approve(gateway, draft)
    lease = claim(gateway, 2)
    with pytest.raises(PermissionError, match="changed_draft"):
        replace(draft, scene=scope(api, False)).submit(gateway, lease)
    draft.submit(gateway, lease)
    replay.finish()


def test_case_T12_auto_trim_removes_entire_external_and_its_permission(setup):
    gateway, prepare, replay, ext = setup("plain")
    plain = prepare()
    packet = gateway.prepare(plain.job)
    usage = packet.compiled.usage
    budget = Budget(effective_limit=usage.output + usage.margin + packet.wire.input_bound)
    trimmed = prepare(external=ext, budget=budget)
    assert trimmed.job.external is None and trimmed.fingerprint == plain.fingerprint
    ext.reader.authority.revoke(ext.selections[0].grant)
    approve(gateway, trimmed)
    assert trimmed.read_trial(gateway, trimmed.submit(gateway, claim(gateway, 2))) == TEXT
    replay.finish()


def test_case_T12_explicit_profiles_cannot_bypass_a_gateway_without_registry(setup):
    gateway, prepare, replay, _ = setup("plain")
    with pytest.raises(PermissionError, match="missing_profile"):
        prepare(profile=object())
    with pytest.raises(PermissionError, match="missing_profile"):
        gateway.approval.prepare(
            gateway, request(1), (prepare().job,), limits=LIMITS, basis=BASIS, profile=object()
        )
    assert not replay.receipts()


def test_case_T12_overestimate_is_an_approved_candidate_only(setup):
    gateway, prepare, replay, _ = setup("oversize")
    draft = prepare()
    approve(gateway, draft)
    task = draft.submit(gateway, claim(gateway, 2))
    assert draft.read_trial(gateway, task) == "字" * 41
    assert gateway.committer.current() == CURRENT
    replay.finish()
