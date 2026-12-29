"""T11. Exercise actual T02–T05, U05 and U07. The only model input is a fixed scenario."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request
from novel.core.rights import Receiver
from novel.core.runtime import Phase, Scope
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.routes import compatibility
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_lease import Clock
from tests.transport import Replay
from tests.transport.test_dispatch import CURRENT, GRANT, KEY, ORIGIN
from tests.transport.test_provider_integration import URLS, digest, encode

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]
REVIEWER = Receiver("W01", "deepseek", "cn", 0, False, False)
WRITER = Receiver("W04", "kimi", "cn", 0, False, False)
ALLOW = {"范围": "件1", "决定": "可发送"}
DENY = {
    "范围": "件2",
    "决定": "需改写",
    "原句": [{"材料别号": "件2消息", "段号": 4, "引句": "称许川为师兄。"}],
    "依据": [{"材料别号": "私有依据", "段号": 1, "引句": "师门关系尚未公开。"}],
    "最小处置": "删掉称谓。",
    "复查条件": "不得由两份材料推知师门。",
}
SECRET = "师门关系尚未公开。"


def request(i):
    return Request("甲", "离线", i, f"请求{i}", CURRENT, {})


def block(slot, text, i):
    return Block(slot, text, RecordRef("甲", "材料", i, 1))


def target(i, detail):
    slots = ("任务", "叙述", "现场", "接缝")
    values = ("描写两人交接。", detail, "渡口。", "纸被风掀起。")
    blocks = tuple(
        block(s, t, 10 * i + j) for j, (s, t) in enumerate(zip(slots, values, strict=True))
    )
    return Job(
        request(i),
        ReplySchema(RoundKey("W04")),
        blocks,
        WRITER,
        "writer",
        "沈禾",
        0,
        1,
        reviewer=REVIEWER,
        chapter=1,
        scene=i,
    )


with compatibility():
    A = target(2, "只写所见。")
    B = target(3, "称许川为师兄。")
LIMITS = block("限制", "交接须完成，不得透露旧身份。", 1)
BASIS = replace(block("私有依据", SECRET, 2), scope="private")


def accept(c, versions):
    graph.create(c, "甲", "离线", "s1")
    graph.add(
        c, "甲", "离线", tuple(graph.Task(i, "check", "s1", "拟发", "核对") for i in (1, 2, 3, 4))
    )
    return Change(CURRENT, (RecordRef("甲", "委托", 1, 1),), successors=(1, 2, 3, 4))


def consume(c, current, accepted, ref):
    assert accepted.value == "她接过账册。"
    return Change(current, (RecordRef("甲", "候选", 1, 1),))


def frame(card, verdicts):
    text = "她接过账册。" if card == "W04" else encode({"条目": verdicts}).decode()
    return encode(
        {
            "id": "fixed",
            "model": "kimi-k3.1-pro" if card == "W04" else "deepseek-v4-pro",
            "usage": {"prompt_tokens": 55, "completion_tokens": 24},
            "choices": [
                {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
            ],
        }
    )


VECTORS = Path(__file__).parent / "fixtures" / "T11" / "packets.v1.json"
PIN = "559e2f8470cf85be362cd33863c19839568dbb3dad832a482644f08af296cb5f"
INVALID = [
    [DENY, ALLOW],
    [ALLOW],
    [ALLOW, ALLOW],
    [ALLOW, dict(DENY, 依据=[])],
    [ALLOW, dict(DENY, 原句=[{"材料别号": "件1消息", "段号": 4, "引句": "只写所见。"}])],
    [ALLOW, dict(DENY, 依据=[{"材料别号": "私有依据", "段号": 1, "引句": "并非原句"}])],
    [dict(ALLOW, 依据=[]), DENY],
]
GAP = dict(DENY, 范围="件1", 决定="需补证", 原句=[], 最小处置="在现场补充交接凭证。")
CASES = {
    "mixed": [("AB", [ALLOW, DENY]), ("write", [])],
    "single": [("A", [ALLOW])],
    "history": [("A", [ALLOW]), ("write", []), ("later", [GAP])],
    "new": [("A", [ALLOW]), ("other", [ALLOW]), ("write", [])],
    "gap": [("A", [dict(GAP, 最小处置="补足缺项。")])],
    **{f"invalid{i}": [("AB", answers)] for i, answers in enumerate(INVALID)},
}
PINS = {
    "mixed": "34a5b7316eee8fdba48b45968e18766ad1ac085bbccee10f1a23f9ebed153b9e",
    "single": "fcbdb7a9efc6d7e8df20dd0de64777ca59c04bd90b876f68b8bb0e30fe728e2b",
    "history": "747be0b67f60eddbf6b6cc5ba8851bd3aa54cf53f921d870281a1b773a042433",
    "new": "78acc43b26a55956ff4a69791e22ba072773f1f86beaf7f478333c25ccac848f",
    "gap": "6a2deb41342fda1454869bc951eece6d5e0d159f099bfc5c7c133a9f9fcbd864",
    "invalid0": "a04554444d74488f805295a8034cf19a67da8fafb1695e7699dab1e13a3aa8f3",
    "invalid1": "90936a1ca9e1bf69c85bcbba816ca093234c2ef1edc845b0bae10e19c3b4203f",
    "invalid2": "815975a9aae93f6cf8836d7cb1a027118622f3d5f7a38b87e1db42c9f0206b3b",
    "invalid3": "5412cf47cd0687c3e194002da2909b1d318523c6af284e2fdfdcf37aff03f510",
    "invalid4": "8c7afee141d31e09bfe379a70e4c26c78ccf5c793220373ee2fc9cb6e1ba8e55",
    "invalid5": "0c96ada3994dd3e40de670082294b29fbe4c838e19e962f7baa337a2eb7d1227",
    "invalid6": "525609a30450164000b7bde211215a365deb9b8f2969215ed542e592f972b56b",
}


def bundle(case):
    raw = VECTORS.read_bytes()
    assert digest(raw) == PIN
    vectors = json.loads(raw)
    deps = {
        "rules": "T11",
        "models": ["deepseek-v4-pro", "kimi-k3.1-pro"],
        "materials": PIN,
        "protocol": "W01-v1",
        "prompts": ["W01", "W01.combined", "W04"],
    }
    events = []
    for name, decisions in CASES[case]:
        entry = vectors[name]
        record = {
            "name": name,
            "request": entry,
            "sha256": digest(encode(entry)),
            "after": [events[-1]["name"]] if events else [],
            "bindings": {},
            "frames": [frame(entry["locator"]["card"], decisions).decode()],
            "output_marks": [],
            "fault": None,
            "evidence": False,
        }
        events.append(record)
    return encode(
        {
            "schema": 1,
            "case": "T11-" + case,
            "reviewed": True,
            "dependencies": deps,
            "initial": "s1",
            "assertions": ["approval", "scope", "original"],
            "events": events,
        }
    ), deps


@pytest.fixture
def setup(tmp_path):
    from novel.gateway.approval import Approvals

    base, profile = tmp_path / "base.toml", tmp_path / "profile.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    profile.write_text('space="replay"\nbudget_fen=100\npurposes=["writer","review"]')
    cfg = load_config(profile, base=base, environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        Committer(db, runtime).accept(
            replace(request(1), expected=ORIGIN), reserved_book="甲", write=accept
        )
        service = LeaseService(db, runtime)
        approvals = Approvals(service)
        rights = {}
        authority = Authority(lambda req, b, who, purpose: rights.get((who.role, b.source), GRANT))

        def start(case, reader=None):
            data, deps = bundle(case)
            replay = Replay(runtime, data, PINS[case], dependencies=deps)
            current = (
                replace(authority, reader=replace(reader, subject=cfg.subject, project="甲"))
                if reader
                else authority
            )
            gateway = replay_gateway(cfg, service, current, replay=replay, approval=approvals)
            return gateway, approvals, replay, rights, clock

        yield start


def review(env, *targets, task=1, history=()):
    gateway, approvals, *_ = env
    return approvals.prepare(
        gateway,
        request(task),
        targets,
        limits=LIMITS,
        basis=BASIS,
        history=history,
        step=1 if task == 1 else 2,
    )


def claim(gateway, i):
    return gateway.service.claim(i, "执行", replace(KEY, item=i))


def submit(gateway, job, lease):
    return gateway.dispatch(
        job,
        lease,
        expected=gateway.prepare(job).frozen.fingerprint,
        check=lambda t: t == "她接过账册。",
        write=consume,
    )


def test_case_T11_mixed_batch_issues_individual_results(setup):
    env = setup("mixed")
    gateway, _, replay, *_ = env
    lease = claim(gateway, 1)
    sender = claim(gateway, 2)
    with pytest.raises(PermissionError):
        submit(gateway, A, sender)
    assert not replay.receipts()
    batch = review(env, A, B)
    receipt = batch.submit(gateway, lease)
    assert batch.submit(gateway, lease) == receipt
    assert [r.category.partition("_")[0] for r in receipt.receipt.outputs] == ["可发送", "需改写"]
    original = gateway.prepare(batch.job).compiled.user
    assert SECRET in original and "只写所见。" in original and "称许川为师兄。" in original
    with pytest.raises(PermissionError):
        submit(gateway, B, claim(gateway, 3))
    for change in ({"scene": 3}, {"cutoff": 1}, {"viewpoint": "许川"}, {"blocks": B.blocks}):
        with pytest.raises(PermissionError):
            submit(gateway, replace(A, **change), sender)
    assert len(replay.receipts()) == 1
    assert submit(gateway, A, sender).receipt.operation == "dispatch"
    draft = gateway.prepare(A).compiled.user
    assert SECRET not in draft and "师兄" not in draft
    replay.finish()


@pytest.mark.parametrize("case", ["gap", *(f"invalid{i}" for i in range(len(INVALID)))])
def test_case_T11_invalid_batch_grants_nothing(setup, case):
    env = setup(case)
    gateway, _, replay, *_ = env
    jobs = (A,) if case == "gap" else (A, B)
    with pytest.raises(PermissionError, match="schema_error"):
        review(env, *jobs).submit(gateway, claim(gateway, 1))
    with pytest.raises(PermissionError):
        submit(gateway, A, claim(gateway, 2))
    replay.finish()


def test_case_T11_prepared_forgery_and_wrong_reviewer(setup):
    env = setup("single")
    gateway, _, replay, rights, _ = env
    rights["W01", A.blocks[0].source] = None
    with pytest.raises(PermissionError):
        review(env, A)
    rights.clear()
    batch = review(env, A)
    target, packet = batch.job.review_items[0]
    fake = replace(packet, frozen=gateway.prepare(B).frozen)
    bad = replace(batch.job, review_items=((target, fake),))
    lease = claim(gateway, 1)
    with pytest.raises(PermissionError, match="changed_review_item"):
        replace(batch, job=bad, expected=gateway.prepare(bad).frozen.fingerprint).submit(
            gateway, lease
        )
    with pytest.raises(PermissionError):
        review(env, A, replace(B, reviewer=replace(REVIEWER, region="other")))
    assert not replay.receipts()
    batch.submit(gateway, lease)
    replay.finish()


@pytest.mark.parametrize("phase", [Phase.BEFORE_SEND, Phase.AFTER_SEND, Phase.BEFORE_COMMIT])
def test_case_T11_inner_rights_rechecked_during_review(setup, phase):
    env = setup("single")
    gateway, _, replay, rights, clock = env
    batch = review(env, A)

    def revoke(event):
        if event.phase == phase:
            rights["W01", A.blocks[0].source] = None

    clock.pause = revoke
    with pytest.raises(PermissionError):
        batch.submit(gateway, claim(gateway, 1))
    assert len(replay.receipts()) == int(phase != Phase.BEFORE_SEND)
    rights.clear()
    clock.pause = lambda _: None
    with pytest.raises(PermissionError, match="missing_approval"):
        submit(gateway, A, claim(gateway, 2))
    assert (
        gateway.service.db.read(
            lambda c: c.execute("SELECT COUNT(*) FROM send_reviews").fetchone()[0]
        )
        == 0
    )


def test_case_T11_change_grant_and_withdraw_review(setup):
    env = setup("single")
    gateway, approvals, replay, rights, _ = env
    review(env, A).submit(gateway, claim(gateway, 1))
    sender = claim(gateway, 2)
    original = gateway.prepare(A).frozen.fingerprint
    rights["W01", A.blocks[0].source] = "d" * 64
    with pytest.raises(PermissionError, match="missing_approval"):
        submit(gateway, A, sender)
    rights.clear()
    assert approvals.revoke(original) == 1 and approvals.revoke(original) == 0
    with pytest.raises(PermissionError, match="missing_approval"):
        submit(gateway, A, sender)
    assert gateway.service.latest(2) is None
    replay.finish()


def test_case_T11_cumulative_disclosure_must_be_supplied_in_order(setup):
    env = setup("history")
    gateway, _, replay, *_ = env
    review(env, A).submit(gateway, claim(gateway, 1))
    sent = submit(gateway, A, claim(gateway, 2))
    with pytest.raises(PermissionError, match="history_changed"):
        review(env, B, task=4)
    prior = replace(A.blocks[1], slot="既发材料", scope="private", reason=sent.fingerprint)
    item = review(env, B, task=4, history=(prior,))
    value = item.submit(gateway, claim(gateway, 4))
    assert value.receipt.outputs[0].category.partition("_")[0] == "需补证"
    with pytest.raises(PermissionError):
        submit(gateway, B, claim(gateway, 3))
    replay.finish()


def test_case_T11_new_disclosure_blocks_an_old_independent_approval(setup):
    env = setup("new")
    gateway, _, replay, *_ = env
    review(env, A).submit(gateway, claim(gateway, 1))
    review(env, B, task=4).submit(gateway, claim(gateway, 4))
    submit(gateway, A, claim(gateway, 2))
    with pytest.raises(PermissionError, match="history_changed"):
        submit(gateway, B, claim(gateway, 3))
    replay.finish()


def test_case_T11_external_joint_access_on_actual_reader(setup, tmp_path):
    from novel.core.rights import Action, RightsError, Selection
    from novel.prompts.compile import External
    from tests import test_rights as source

    index, pin = source.bundle(tmp_path / "pack")
    reader, ledger = source.reader(tmp_path, (pin,))
    env = setup("single", reader)
    gateway, _, replay, *_ = env
    reader = gateway.authority.reader
    use = replace(source.USE, subject=reader.subject, project="甲", purpose="writer")
    joint = replace(source.grant(index), subject=reader.subject, project="甲", purpose="writer")
    solo = replace(
        joint, name="仅主笔", rules=tuple(r for r in joint.rules if r.action != Action.JOINT)
    )

    def target_with(permit):
        ledger.issue(permit)
        ext = External(reader, use, (Selection(permit, source.MID),))
        return replace(A, receiver=use.receiver, reviewer=use.reviewer, external=ext)

    with pytest.raises(RightsError):
        review(env, target_with(solo))
    item = review(env, target_with(joint))
    assert "灯亮。" in gateway.prepare(item.job).compiled.user
    ledger.revoke(joint)
    with pytest.raises(PermissionError):
        item.submit(gateway, claim(gateway, 1))
    assert not replay.receipts()


def test_case_T11_corrupt_decision_mapping_cannot_approve_another_packet(setup):
    env = setup("single")
    gateway, approvals, replay, *_ = env
    review(env, A).submit(gateway, claim(gateway, 1))
    wrong = gateway.prepare(B)
    approvals.db.write(
        lambda c: (
            c.execute(
                "UPDATE send_reviews SET target_task=3,packet=?", (wrong.frozen.fingerprint,)
            ).rowcount
        )
    )
    with pytest.raises(PermissionError):
        approvals.require(B, wrong)
    replay.finish()
