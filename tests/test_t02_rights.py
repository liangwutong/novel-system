"""U12 real package → T02 messages. Synthetic passages, no model calls."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from novel.core.material import Domain, Kind, RecordRef, Request, Source, TextVersion, Versions
from novel.core.rights import (
    Action,
    Catalog,
    Grant,
    Reader,
    Receiver,
    RightsError,
    Rule,
    Selection,
    Use,
    Window,
)
from novel.prompts import RoundKey, load_registry
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage

pytestmark = pytest.mark.offline
WRITER = Receiver("W04", "deepseek", "cn", 300, True, False)
LEARNER = Receiver("L06", "deepseek", "cn", 300, True, False)
PLANNER = Receiver("P05", "deepseek", "cn", 300, False, True)
REVIEW = Receiver("W01", "deepseek", "cn", 120, False, True)
QUOTE = "瓦盆扣在井台上。她把鞋底的泥刮了又刮。"
QUESTION = "两人不说话时，怎样让读者看清谁在等谁？"
SEAM = "掌柜的手还按在算盘上。"


@pytest.fixture
def api():
    from novel.prompts import compile as compiler

    return compiler


@pytest.fixture
def examples(api, tmp_path):
    root = tmp_path / "pack"
    now = datetime(2026, 12, 14, tzinfo=UTC)
    source = Source(Domain.EXTERNAL, "私有版次", 1, 1)
    store = LocalMaterialStore(root, source.owner_id, external=True)
    data = f"未授权的上一段。\n{QUOTE}\n未授权的下一段。".encode()
    version = TextVersion.load(
        store, store.put(source, Kind.ORIGINAL, data), store.put(source, Kind.TEXT, data)
    )
    catalog = Catalog.build("外书真名", "私有来源", 1, version, ((1, 1, 1), (1, 1, 2), (1, 1, 3)))
    pin = store.put(replace(source, local_id=2), Kind.ORIGINAL, catalog.to_bytes())
    ledger = LocalLedger(tmp_path / "ledger")
    reader = Reader(LocalPackage(root, (pin,)), ledger, "本地主体", "本书", lambda: now)
    bounds = Window(2, 0, 2, len(QUOTE))

    def issue(receiver, *, joint=True, revision=1):
        reading = receiver.role == "L06"
        use = Use(
            reader.subject,
            reader.project,
            "读例",
            Action.DISPLAY if reading else Action.EXAMPLE,
            receiver,
            None if reading else REVIEW,
        )
        rules = [Rule(Action.READ, bounds), Rule(Action.DISPLAY, bounds, receiver)]
        if joint and not reading:
            rules.append(Rule(Action.JOINT, bounds, REVIEW))
        for recipient in (receiver,) if reading else (receiver, REVIEW):
            rules.extend(Rule(a, bounds, recipient) for a in (Action.SEND, Action.RETAIN))
        grant = Grant(
            "私有许可",
            revision,
            pin.sha256,
            use.subject,
            use.project,
            use.purpose,
            now,
            now + timedelta(days=1),
            "a" * 64,
            tuple(rules),
        )
        ledger.issue(grant)
        return api.External(
            reader, use, (Selection(grant, bounds),), None if reading else QUESTION
        ), grant

    return issue, ledger


def compile_for(
    api, example, receiver=WRITER, *, purpose="读例", approved=None, scope="visible", limit=None
):
    req = Request("本书", "批次", 1, "发件", Versions("本书", "快照", 1, 1, 1, 1, 1, 1, 1), {})
    key = {
        "W04": RoundKey("W04"),
        "P05": RoundKey("P05", "merge"),
        "L06": RoundKey("L06", "batch"),
    }[receiver.role]
    addons = ("S02",) if receiver.role == "P05" else ()
    registry = load_registry()
    slots = registry.rounds[key].required
    for code in addons:
        slots += registry.rounds[RoundKey(code)].required
    blocks = tuple(
        api.Block(
            slot,
            SEAM if slot == "接缝" else f"本书的{slot}。",
            RecordRef(req.book_id, "task", i, 1),
            scope=scope,
        )
        for i, slot in enumerate(slots, 1)
        if slot != "原文"
    )
    return api.compile_prompt(
        req,
        key,
        blocks,
        receiver=receiver,
        purpose=purpose,
        cutoff=1,
        moment=1,
        external=example,
        addons=addons,
        approved=approved,
        budget=api.Budget(effective_limit=limit),
    )


def test_case_T02_withdrawal_recompiles_visible_request(api, examples):
    issue, ledger = examples
    example, grant = issue(WRITER)
    live = compile_for(api, example)
    assert live.template.parts == ("B02", "W04", "L08")
    assert live.system.endswith(load_registry().cards["L08"].text)
    assert live.user.index(QUOTE) < live.user.index(SEAM)
    assert QUESTION in live.user and live.reading.citations[0].quote == QUOTE
    for hidden in ("私有许可", "外书真名", "私有来源", "私有版次", "未授权", grant.catalog):
        assert hidden not in live.user + live.system

    assert ledger.revoke(grant).readings == (live.reading.fingerprint,)
    with pytest.raises(RightsError):
        compile_for(api, example, approved=live.fingerprint)
    without = compile_for(api, None)
    assert without.template.parts == ("B02", "W04") and without.reading is None
    assert SEAM in without.user and without.fingerprint != live.fingerprint
    for removed in (QUOTE, QUESTION, "【外部范例】", load_registry().cards["L08"].text):
        assert removed not in without.user + without.system
    with pytest.raises(api.CompileError):
        compile_for(api, None, approved=live.fingerprint)

    renewed, _ = issue(WRITER, revision=2)
    new = compile_for(api, renewed)
    assert (new.system, new.user) == (live.system, live.user)
    assert new.fingerprint != live.fingerprint
    with pytest.raises(api.CompileError):
        compile_for(api, renewed, approved=live.fingerprint)


def test_case_T02_example_bound_to_receiver_and_purpose(api, examples):
    issue, _ = examples
    example, _ = issue(PLANNER)
    draft = compile_for(api, example, PLANNER)
    assert draft.template.parts == ("B01", "P05", "S02", "L08")
    assert QUOTE in draft.user and "本书的本案" in draft.user
    with pytest.raises(api.CompileError):
        compile_for(api, example, WRITER)
    with pytest.raises(api.CompileError):
        compile_for(api, example, PLANNER, purpose="另一本书的取材")
    with pytest.raises(api.CompileError):
        compile_for(api, example, replace(PLANNER, region="other"))


def test_case_T02_review_endpoint_needs_joint_permission(api, examples):
    issue, _ = examples
    example, _ = issue(WRITER, joint=False)
    with pytest.raises(RightsError, match="not_permitted"):
        compile_for(api, example)


def test_case_T02_long_read_accepts_only_anonymous_book_inputs(api, examples):
    issue, _ = examples
    example, _ = issue(LEARNER)
    reading = compile_for(api, example, LEARNER, scope="anonymous")
    assert reading.template.parts == ("B01", "L06")
    assert QUOTE in reading.user and QUESTION not in reading.user
    with pytest.raises(api.CompileError):
        compile_for(api, example, LEARNER, scope="private")
    with pytest.raises(api.CompileError):
        compile_for(api, example, WRITER)


def test_case_T02_narrow_window_drops_question_and_example_together(api, examples):
    issue, _ = examples
    example, _ = issue(WRITER)
    plain = compile_for(api, None)
    # §3.67 reserves 16,000 tokens for generation and 3,000 for margin.
    limit = plain.usage.input_tokens + 19_000
    trimmed = compile_for(api, example, limit=limit)
    assert trimmed.usage.fits and trimmed.reading is None
    assert (trimmed.user, trimmed.system, trimmed.manifest) == (
        plain.user,
        plain.system,
        plain.manifest,
    )
