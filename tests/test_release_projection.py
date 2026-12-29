"""D13. An approved chapter still needs a visible, audience-specific handoff."""

from dataclasses import replace

import pytest

from tests import test_planning_book as book
from tests import test_planning_chapter as planning
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline
PUBLIC = "从沈禾持有原账册写起，跟着沈禾到渡口，写他亲手将原账册交给许川，让许川收到原账册。写到目送渡船为止。"


@pytest.fixture
def released(monkeypatch):
    original = book.item

    def available(*args, **kwargs):
        if args[0:2] == (1, 1):
            kwargs["public"] = "开篇"
        return original(*args, **kwargs)

    monkeypatch.setattr(book, "item", available)


def approved(planned):
    worker, (chapter, (_, svc, store, _), *_) = planned
    s = worker.adopt().actual
    return svc.db, store, s, svc.db.read(lambda c: chapter.results(c, s))


def test_case_D13_projection_rebuilds_public_scene_only(released, planned):
    from novel.writing.release.projection import Assignment, Missing, project

    db, store, s, plan = approved(planned)
    p = db.read(lambda c: project(c, store, s, plan))
    text = "".join(b.text for b in (*p.blocks, *p.writer_blocks))
    assert p.viewpoint == "沈禾" and p.start == "沈禾持有原账册。" and p.stop == "目送渡船"
    assert p.minimum == p.maximum == 2300
    voice = next(b.text for b in p.writer_blocks if b.slot == "叙述")
    assert "完整一篇" in voice and "概述" in voice and "全篇预期" in voice
    assert "选择造成的结果" in voice and "不照录任务句" in voice
    assert "本次允许" not in text and "6000" not in text
    assert p.writer_blocks[-1].slot == "接缝" and p.writer_blocks[-1].text == p.start
    assert "船主等着结账" in p.basis and "许川收到原账册" in p.limits
    for hidden in (
        "船主等着结账",
        "原账册为原件",
        "到约定渡口",
        "outline.txt",
        "实体",
        "M1",
        "船行复航",
        "receipt",
        "候选材料号",
    ):
        assert hidden not in text
    assert p.accept(Assignment(给主笔的任务=PUBLIC))
    assert p.accept(Missing(材料不足=True, 缺项=["缺少接缝原句"]))
    assert not p.accept(Missing(材料不足=True, 缺项=[]))
    with pytest.raises(ValueError):
        Missing(材料不足=True, 缺项=["原句"], 给主笔的任务=PUBLIC)
    for bad in (
        "从渡口起笔。",
        PUBLIC.replace("亲手", "托人"),
        PUBLIC.replace("许川收到原账册", "许川准备收账"),
        PUBLIC.replace("渡船", "船夫"),
        PUBLIC + "下一卷要写船主等着结账。",
        PUBLIC + "请查M1。",
        PUBLIC + "还有船行复航。",
        PUBLIC.replace("让许川收到原账册", "不要让许川收到原账册"),
        PUBLIC + "正文必须正好九万字。",
    ):
        assert not p.accept(Assignment(给主笔的任务=bad))


def test_case_D13_unapproved_start_or_wrong_view_cannot_publish(planned):
    from novel.writing.release.projection import project

    db, store, s, plan = approved(planned)
    with pytest.raises(ValueError):
        db.read(lambda c: project(c, store, s, plan))
    with pytest.raises(ValueError):
        db.read(lambda c: project(c, store, replace(s, plan=0), plan))


def test_case_D13_user_fixed_method_still_requires_original(released, planned, monkeypatch):
    from novel.writing.release.projection import project

    db, store, s, plan = approved(planned)
    original = plan.graph.actions[1]
    assert "要求3" in original.依据

    def render(sentence):
        label = original.行动.model_copy(update={"描述": sentence})
        limits = original.可改范围.model_copy(
            update={"办法": False, "可变处": "无", "保留边界": sentence}
        )
        item = original.model_copy(update={"行动": label, "可改范围": limits})
        monkeypatch.setitem(plan.graph.actions, 1, item)
        return db.read(lambda c: project(c, store, s, plan))

    # A plan's own rule cannot rewrite this user's mandatory method.
    with pytest.raises(ValueError, match="method_needs_evidence"):
        render("沈禾把原账册交给船夫代转。")
    shown = render(book.QUOTE)
    for blocks in (shown.blocks, shown.writer_blocks):
        assert sum(b.text.count(book.QUOTE) for b in blocks) == 1


def test_case_D13_private_changes_only_affect_review(released, planned):
    from novel.writing.release.projection import project

    db, store, s, plan = approved(planned)
    volume = plan.position.volume
    d = volume.proposal.私有披露安排[0].model_copy(update={"命题": "商人是巡按"})
    changed = volume.proposal.model_copy(update={"私有披露安排": [d]})
    other = replace(plan, position=replace(plan.position, volume=replace(volume, proposal=changed)))
    p, q = db.read(lambda c: (project(c, store, s, plan), project(c, store, s, other)))
    assert p.basis != q.basis and "商人是巡按" in q.basis
    assert p.blocks == q.blocks and p.writer_blocks == q.writer_blocks


@pytest.mark.parametrize("who", ["沈禾", "另一人"])
def test_case_D13_new_information_rechecks_scene_and_actual_recipient(
    request, monkeypatch, released, who
):
    from novel.writing.release.projection import project

    item = book.item
    person = book.person
    original = planning.proposal

    def first_appearance(*args, **kwargs):
        if args[:2] == (2, 1):
            kwargs["public"] = "第1章"
        return item(*args, **kwargs)

    def condition(i, *args, **kwargs):
        p = person(i, *args, **kwargs)
        if i == 2:
            p.update(听者=who, 场合="渡口", 任期="上任后")
        return p

    def mention(prepared):
        data = original(prepared)
        scene = data["场次与候选材料编号"][0]
        scene["候选材料号"].append("M2")
        scene["新消息"] = [dict(来源="M2", 听者=["实体1"], 可说范围="原账册为原件。")]
        return data

    monkeypatch.setattr(book, "item", first_appearance)
    monkeypatch.setattr(book, "person", condition)
    monkeypatch.setattr(planning, "proposal", mention)
    db, store, s, plan = approved(request.getfixturevalue("planned"))

    def handoff(listener="沈禾", occasion="渡口", term="上任后"):
        return db.read(
            lambda c: project(c, store, s, plan, listener=listener, occasion=occasion, term=term)
        )

    if who == "沈禾":
        p = handoff()
        assert "原账册为原件" in next(b.text for b in p.blocks if b.slot == "新消息与来源")
        assert all("原账册为原件" not in b.text for b in p.blocks if b.slot != "新消息与来源")
        assert not any(b.slot == "本书原段" for b in p.writer_blocks)
    else:
        with pytest.raises(ValueError):
            handoff()
    for wrong in (dict(listener="许川"), dict(occasion="城内"), dict(term="上任前")):
        with pytest.raises(ValueError):
            handoff(**wrong)


def test_case_D13_rebuild_action_without_private_planning_comment(released, request, monkeypatch):
    from novel.writing.release.projection import project

    original = planning.proposal

    def draft(prepared):
        data = original(prepared)
        data["必要结果及依据"][0]["行动"]["描述"] += "此处为第三卷的师门旧案铺路。"
        return data

    monkeypatch.setattr(planning, "proposal", draft)
    db, store, s, plan = approved(request.getfixturevalue("planned"))
    p = db.read(lambda c: project(c, store, s, plan))
    shown = "".join(b.text for b in (*p.blocks, *p.writer_blocks))
    assert "师门旧案" not in shown and "亲手" in shown and "许川收到原账册" in shown
    assert "师门旧案" in p.basis


def test_case_D13_viewpoint_natural_commission_to_real_projection(released, request, monkeypatch):
    from novel.bootstrap import intake
    from novel.writing.release.projection import project

    submit = intake.submit
    choice = "第三人称，主要跟随沈禾，偶尔切换到许川。"

    def submit_with_view(*args, **kwargs):
        return submit(*args, **kwargs, viewpoint=choice)

    from novel.planning.chapter import ChapterPlan

    private = set()
    job = ChapterPlan.job

    def check_preference(worker, step):
        result = job(worker, step)
        assert any(b.scope == "private" and choice in b.text for b in result.blocks)
        private.add(result.schema.key.card)
        return result

    monkeypatch.setattr(ChapterPlan, "job", check_preference)
    monkeypatch.setattr(intake, "submit", submit_with_view)
    db, store, snapshot, plan = approved(request.getfixturevalue("planned"))
    assert private == {"P07", "P02"}
    handoff = db.read(lambda c: project(c, store, snapshot, plan))
    voice = next(b.text for b in handoff.writer_blocks if b.slot == "叙述")
    assert "第三人称" in voice and "沈禾" in voice and "许川" not in voice
    assert choice not in "".join(b.text for b in (*handoff.blocks, *handoff.writer_blocks))
