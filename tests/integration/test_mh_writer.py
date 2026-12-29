"""MH. One commission, a replaced scene and two selected segments. Stop before N01."""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.core.material import RecordRef
from novel.core.rights import Receiver
from novel.learning.question import Desk
from novel.learning.question.protocol import Example, Span
from novel.learning.receipts import guard_candidate
from novel.writing.draft import DraftRun
from novel.writing.examples import Examples, Voice
from novel.writing.scenes import Scenes
from tests import test_library_selection as short
from tests import test_release as public
from tests import test_writer_examples as samples
from tests.integration.learning.replay import Script
from tests.test_candidate_extract import WHO
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import end as end
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source
from tests.test_scene_chain import two as two
from tests.test_scene_evidence import FIRST, SECOND, reply

pytestmark = pytest.mark.offline

OPEN = "从沈禾持有原账册。接着写，跟随全知。写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。采用白描语体。"
NEXT = "从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。"
EXAMPLE = short.TEXT[0]


def _scene(two, path, request, history, *, retire=False):
    _, (cfg, service, store, _), snapshot, _ = two
    main = Script(cfg, service)
    gateway = main.gateway()
    desk = Desk(
        gateway,
        gateway,
        lambda _: samples.PERMIT,
        Receiver("L04", "deepseek", "cn", 0, False, False),
        public.REVIEWER,
    )
    roles = dict(public.ROLES, V01=WHO)

    def initial(unit):
        previous = (
            (unit.prior[-1].candidate.manifest["calls"][0]["viewpoint"], "白描")
            if unit.prior
            else None
        )
        return Examples(desk, voice=Voice(previous=previous))

    scenes = Scenes(gateway, store, roles, snapshot, examples=initial)
    unit = scenes.schedule()
    first = unit.first == 1
    release = scenes.release(unit)
    voice = release.examples.voice
    main.expect("P08", "main", dict(给主笔的任务=OPEN if first else NEXT))
    release.execute()
    assert release.status() == "learning"
    query = Example(
        决定="请求范例",
        眼前写法="用动作表现交还物件" if first else "离开后回头追问",
        关系与处境="一方急着归还，另一方接下" if first else "一方不知动向，另一方未答",
        需读范围=Span(起="伸手" if first else "停步", 止="交还" if first else "问话", 粒度="场景"),
        回避条件="避免直接解释心情",
    )
    main.expect("L04", "main", query.model_dump(), "白描语体" if first else "追问开船")
    main.expect("W01", "main", public.PASS, "本地作品学习服务")
    raw = release.execute()
    assert raw and release.status() == "L05"
    anonymous = json.loads(raw)["匿名请求号"]
    restricted = (service.book, "沈禾", "许川", "原账册", "渡口", "船主等着结账", "今夜不走")
    assert all(x not in raw.decode() for x in restricted)
    path.mkdir()
    # Use the same U12 issuance as H15, bound to a fresh anonymous G09 workspace.
    with ExitStack() as stack:
        patch = stack.enter_context(pytest.MonkeyPatch.context())
        recall = replace(short.recall(), question=query)
        patch.setattr(short, "recall", lambda: recall)
        channel = contextmanager(samples.channel.__wrapped__)(
            (release, main, raw), path, patch, request
        )
        resume, _, study, reader, display = stack.enter_context(channel)
        if not first:
            study.tape.frames[-1] = (
                short.SELECT,
                dict(
                    结论="无合适材料",
                    原段依据=short.used()["原段依据"],
                    取舍理由="缺追问",
                    缺口=["只见还债，未见追问。"],
                ),
            )
        example = resume().examples
        example.voice = voice
        scenes = Scenes(main.gateway(reader), store, roles, snapshot, examples=lambda _: example)
        release = scenes.release(unit)
        pin = release.execute()
        assert not study.tape.frames and len(study.tape.calls) == 2
        assert all(x not in message for _, message in study.tape.calls for x in restricted)
        assert release.status() == "W01"
        review = release.job()
        ((job, packet),) = review.review_items
        compiled = packet.compiled
        sent = packet.frozen.fingerprint
        assert (
            tuple(b.reason for b in review.blocks if b.slot == "既发材料" and b.reason) == history
        )
        assert all(b.scope == "private" and EXAMPLE not in b.text for b in release.history)
        assert "船主等着结账" not in compiled.user
        if first:
            assert pin == sent and compiled.template.parts == ("B02", "W04", "L08")
            assert compiled.user.index(OPEN) < compiled.user.index(EXAMPLE)
            assert compiled.user.endswith("沈禾持有原账册。")
            sample = example.ledger.trace(pin)
            assert sample.state == "拟发" and sample.anonymous == anonymous
            assert sample.manifest["identity"] == sha256(raw).hexdigest()
            (source,) = sample.sources
            assert source["display"] == display.fingerprint
            assert source["example"] == compiled.reading.selections[0].grant.fingerprint
            assert source["evidence"]["hashes"] == [sha256(EXAMPLE.encode()).hexdigest()]
        else:
            assert pin is None and not job.external and not compiled.reading
            assert "L08" not in compiled.template.parts and EXAMPLE not in compiled.user
            assert compiled.user.endswith("从沈禾此刻可见的现场接起。")
            assert "许川持有原账册" in compiled.user
            assert "今夜不走" not in compiled.user and "许川低声" not in compiled.user
        main.expect("W01", "main", public.PASS, compiled.user)
        release.execute()
        data = reply(unit.first)
        text = FIRST if first else SECOND
        if retire:
            text = text.replace("低声", "压低嗓子")
            data["变化"][-1]["引句"][0]["引句"] = text.splitlines()[-1]
        patch.setattr(samples.draft, "PROSE", text)
        writer, tape = samples._story(two, packet, reader)
        work = Scenes(writer, store, roles, snapshot, examples=lambda _: example)
        candidate = DraftRun(work.release(unit)).execute()
        tape.finish()
        assert candidate.writer == job.request.task_id and candidate.text == text
        assert candidate.manifest["calls"][0]["packet"] == sent
        assert scenes.db.read(lambda c: guard_candidate(c, scenes.b, candidate.writer)) == pin
        if pin:
            entry = example.ledger.trace(pin)
            assert entry.transport == "complete" and entry.state == "已发送" and not entry.adoption
            assert entry.manifest["reading"] == candidate.manifest["calls"][0]["origins"]["reading"]
        main.expect("V01", "scene", data)
        pickup = scenes.extract(unit)
        assert pickup.schedule() == (1,)
        pickup.execute(1)
        assert not pickup.schedule() and not main.queue
        assert EXAMPLE not in main.calls[-1][1]
        if not first:
            assert "今夜不走" not in main.calls[-1][1]
        return scenes, pickup.result(), sent, anonymous, example.ledger


def test_case_MH_only_the_current_selected_scene_binds_a_reading(two, tmp_path, request):
    before, old, ignored, a, _ = _scene(two, tmp_path / "retired", request, (), retire=True)
    before.reopen(1)
    _, current, active, b, ledger = _scene(two, tmp_path / "active", request, (ignored,))
    scenes, second, plain, c, _ = _scene(two, tmp_path / "plain", request, (ignored, active))
    assert len({a, b, c}) == 3 and len({ignored, active, plain}) == 3
    assert ledger.find() == (ignored, active)
    assert all(ledger.trace(p).state == "已发送" for p in (active, ignored))
    complete = scenes.assemble()
    assert scenes.assemble() == complete and complete.candidate.text == FIRST + "\n" + SECOND
    assert complete.candidate.manifest["segments"] == [current.digest, second.digest]
    assert old.digest != current.digest and "压低嗓子" not in complete.candidate.text
    assert ledger.trace(ignored).state == "已发送" and not ledger.trace(ignored).adoption
    trace = ledger.trace(active)
    assert trace.state == "已选" and not trace.chapters and not ledger.find(chapter=1)
    assert trace.adoption.candidate == RecordRef(
        scenes.b, "待核稿", current.candidate.writer, current.candidate.revision
    )
    assert trace.adoption.plan == RecordRef(scenes.b, "章计划", 1, scenes.plan.version)
    assert trace.adoption.basis == RecordRef(
        scenes.b, "候选", complete.candidate.writer, complete.candidate.revision
    )
    assert ledger.find(plan=trace.adoption.plan) == (active,)
    assert not scenes.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
