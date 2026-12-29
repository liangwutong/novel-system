"""C08. Project-written local control, real local feature vector. No transport, service or author text."""

from datetime import timedelta

import pytest

from novel.bootstrap import config
from novel.bootstrap.material import book_store
from novel.core.material import Domain, Kind, Source, TextVersion
from novel.core.rights import Action, Receiver, RightsError, Use
from novel.gateway.budget.window import FlashWindow
from novel.library.alignment import event_step
from novel.library.checks import Request
from novel.library.evidence import Event, Name
from novel.storage.material import LocalMaterialStore
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


def request(port, text):
    store = port.store
    origin = Source(Domain.CANDIDATE, store.owner_id, 1, 1, "甲")
    doc = TextVersion.load(
        store, *(store.put(origin, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    q = doc.excerpt(1, 0, 1, len(text))
    event = Event(scene=1, actor=1, target="茶水", choice="叫卖凉茶", result="收到铜钱")
    step = event_step(
        port.checks.index.encoder,
        event,
        {1: Name(scene=1, person=1, original="闻小九")},
        q,
        action=1,
    )
    return Request(
        "main",
        doc.text.sha256,
        "正文",
        doc,
        (step,),
        port.background.genre,
        "卖茶",
        "收摊",
        "本书",
        "自拟",
        editable=("开头",),
    )


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "test.toml"
    path.write_text('space="replay"\npurposes=["compare"]')
    cfg = config.load_config(path, environ={})
    clock = Clock()
    window = FlashWindow(clock.utc_now(), clock.utc_now() + timedelta(days=30))
    return cfg, book_store(cfg, "核对"), window, clock.utc_now


def test_case_C08_control_uses_real_local_encoder_rejects_collision_send_and_revocation(local):
    from ops.story_comparison import control

    with control(*local) as plan:
        service = plan.checks
        assert not plan.receipts and service.review is None
        (source,) = plan.sources
        grant = source.selection.grant
        assert not any(
            r.receiver or r.action in (Action.SEND, Action.EXAMPLE, Action.DISPLAY)
            for r in grant.rules
        )
        foreign = Use(
            grant.subject,
            grant.project,
            grant.purpose,
            Action.COMPARE,
            Receiver("L07", "deepseek", "cn", 0, False, False),
        )
        with pytest.raises(RightsError):
            service.library.prepare(foreign, (source.selection,))
        plain = request(plan, "闻小九叫卖了半天凉茶，收摊时，铁盒里才多了三枚铜钱。")
        result = service.check(plain, plan.sources, background=plan.background)
        assert result.passed and len(result.checked) == 1 and result.checked[0].events
        excerpt = source.readings[0].citations[0].quote
        copied = request(plan, excerpt)
        refused = service.check(copied, plan.sources, background=plan.background)
        assert not refused.passed and refused.pending and not refused.outcomes
        assert service.confirm(result, plain, plan.sources, background=plan.background)
        service.library.authority.revoke(grant)
        assert not service.confirm(result, plain, plan.sources, background=plan.background)
    with pytest.raises(RightsError), control(*local):
        pytest.fail("revoked control reissued")


def test_case_C08_wrong_book_and_expired_control_fail_before_assembly(local):
    from ops.story_comparison import control

    cfg, store, window, now = local
    with pytest.raises(RightsError), control(cfg, store, window, lambda: window.end):
        pytest.fail("expired")
    with (
        pytest.raises(RightsError),
        control(cfg, LocalMaterialStore(store.root, "换书"), window, now),
    ):
        pytest.fail("wrong_book")
