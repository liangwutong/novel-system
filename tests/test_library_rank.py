"""G06. Ground the fusion and shortlist in independent hand-ranked examples."""

from dataclasses import replace
from fractions import Fraction

import pytest

from novel.core.rights import RightsError, Window
from novel.learning.question.protocol import Example, Span
from novel.library.retrieve import Candidate, Recall

pytestmark = pytest.mark.offline


def item(n, *, p=1, group=None, genres=("行旅",), event=True, parent=None, done=False):
    position = Window(p, 0, p, 4)
    return Candidate(
        "keyword",
        1,
        f"{n:064x}",
        "3" * 64,
        "4" * 64,
        group or str(n),
        genres,
        position,
        position,
        parent,
        (p,),
        (1, 2),
        (p,) if event else (),
        f"第{n}项",
        f"{n:04}",
        (),
        (),
        (),
        (),
        done,
    )


def recall(**routes):
    question = Example(
        决定="请求范例",
        眼前写法="代为还债",
        关系与处境="行动者师父，对象徒弟。选择代为还债。",
        需读范围=Span(起="开口", 止="付清", 粒度="完整过程"),
        回避条件="不能作检索词",
    )
    return Recall(
        "8" * 64,
        question,
        ("行旅",),
        {
            route: tuple(replace(c, route=route, rank=i) for i, c in enumerate(items, 1))
            for route, items in routes.items()
        },
        (),
    )


class Scores:
    def __init__(self, values=()):
        self.values = dict(values)
        self.calls = []

    def score(self, question, choices):
        from novel.library.rank import Batches, Score

        assert "不能作检索词" not in question and "开口" in question and "付清" in question
        self.calls.append(choices)
        return Batches(
            "7" * 64,
            tuple(Score(float(self.values.get(int(quote), 1)), 9, 1, 2) for _, quote in choices),
        )


def test_case_G06_rrf_best_rank_per_parent_and_edition_not_hit_count():
    from novel.library.rank import Ranker

    x = item(2, parent=5)
    y = item(1, parent=5)
    z = item(3)
    duplicate = item(2, p=2, parent=5)
    request = recall(keyword=[x, x, duplicate, y, z], original=[y, z, item(5), x])
    score = Scores()
    result = Ranker(score, verify=lambda _: True).rank(request)
    rows = {r.candidate.key: r for r in result.audit}
    assert rows[x.key].ranks == {"keyword": 1, "original": 4}
    assert rows[x.key].rrf == rows[y.key].rrf == Fraction(1, 61) + Fraction(1, 64)
    assert rows[z.key].rrf == Fraction(1, 65) + Fraction(1, 62)
    assert rows[duplicate.key].reason == "duplicate_process" and len(rows[x.key].hits) == 3
    assert [q for _, q in score.calls[0]] == ["0001", "0002", "0003", "0005"]
    assert [c.key for c in result.selected] == [y.key, x.key, z.key]
    assert rows[x.key].score.quote_end == 2 and rows[x.key].score.description_end == 1


def test_case_G06_top_twelve_lane_leader_and_daily_scene_keep_separate_places():
    from novel.library.rank import Ranker

    many = [item(n) for n in range(1, 16)]
    last = item(35)
    daily = item(41, event=False)
    scorer = Scores()
    result = Ranker(scorer, verify=lambda _: True).rank(
        recall(keyword=many, original=[*many, daily], links=[last])
    )
    assert len(scorer.calls) == 1
    assert {q for _, q in scorer.calls[0]} == {f"{n:04}" for n in (*range(1, 13), 35, 41)}
    assert {r.candidate.quote for r in result.audit if r.reason == "fusion_cut"} == {
        "0013",
        "0014",
        "0015",
    }


def test_case_G06_three_editions_one_slot_reverse_pair_excluded_and_other_genre_retained():
    from novel.library.rank import Direction, Ranker

    same = [item(n, group="同一作品") for n in (1, 2, 3)]
    matching = item(4, done=True)
    other = item(5, genres=("职场",))
    backwards = item(6)
    extra = item(7)
    request = recall(
        keyword=[*same, matching, backwards, extra], situation=[backwards, extra, other]
    )
    scorer = Scores({1: 9, 2: 8, 3: 7, 4: 5, 5: 4, 6: 10, 7: 6})

    def direction(identity, c):
        assert identity == request.identity
        if c.key == backwards.key:
            return Direction("徒弟", "师父", "代为还债")

    result = Ranker(scorer, verify=lambda _: True, direction=direction).rank(request)
    assert [c.key for c in result.selected] == [same[0].key, matching.key, other.key]
    rejected = {r.candidate.key: r.reason for r in result.audit if r.reason}
    assert rejected[backwards.key] == "opposite_direction"
    assert rejected[same[1].key] == rejected[same[2].key] == "same_source"
    assert rejected[extra.key] == "shortlist_cut"
    for incomplete in [
        None,
        Direction("徒弟", "师父", "另谋出路"),
        Direction("弟子", "师父", "代为还债"),
    ]:
        line = Ranker(scorer, verify=lambda _: True, direction=lambda *_args, d=incomplete: d).rank(
            recall(keyword=[backwards])
        )
        assert line.selected[0].key == backwards.key


def test_case_G06_no_receipt_no_stale_rank_or_malformed_scores():
    from novel.library.rank import Batches, Ranker, Score

    request = recall(keyword=[item(1)])
    scorer = Scores()
    with pytest.raises(RightsError):
        Ranker(scorer, verify=lambda _: False).rank(request)
    assert not scorer.calls
    valid = iter((True, False))
    with pytest.raises(RightsError):
        Ranker(scorer, verify=lambda _: next(valid)).rank(request)
    assert len(scorer.calls) == 1
    for bad in (
        (),
        (Score(float("nan"), 12, 0, 1),),
        (Score(0.5, 12, 0, 5),),
        (Score(0.5, 12, 0, 0),),
    ):
        scorer.score = lambda *_args, items=bad: Batches("7" * 64, items)
        with pytest.raises(RightsError):
            Ranker(scorer, verify=lambda _: True).rank(request)
    assert Ranker(None, verify=lambda _: True).rank(recall()).selected == ()


def test_case_G06_scoped_selection_does_not_guess_roles_or_reuse_after_publication_switch():
    from hashlib import sha256
    from types import SimpleNamespace

    from novel.core.rights import Action, Selection, Use
    from novel.learning.question.protocol import Permit, render
    from novel.library.evidence import Event, Name
    from novel.library.rank import select
    from novel.library.retrieve import Access, Source
    from tests.test_rights import ACTOR, grant

    c = item(1)
    g = grant(SimpleNamespace(fingerprint=c.version))
    use = Use(ACTOR, g.project, g.purpose, Action.SEARCH)
    choice = Selection(g, c.target)
    request = recall(keyword=[replace(c, stamp=g.fingerprint)])
    token = "9" * 64
    anonymous = "1" * 32
    packet = render(request.question, Permit(token, 1, 1), anonymous)
    key = sha256(packet).hexdigest()
    handoff = replace(request, identity=key)
    permit = Access(anonymous, token, use, (Source(choice),))
    publication = SimpleNamespace(batch=c.batch)

    def observed(n, kind, data):
        return SimpleNamespace(kind=kind, number=n, data=data)

    facts = [
        observed(1, "name", Name(scene=1, person=1, original="徒弟")),
        observed(2, "name", Name(scene=1, person=2, original="师父")),
        observed(
            1, "event", Event(scene=1, actor=1, target="师父", choice="代为还债", result=None)
        ),
    ]

    def read(purpose, selection, *, scene):
        assert purpose == use and selection == choice and scene == 1
        return facts

    service = SimpleNamespace(
        access=lambda digest: permit if digest == key else None,
        search=lambda raw: handoff,
        publication=SimpleNamespace(current=lambda *args: publication),
        evidence=SimpleNamespace(read=read),
    )
    scorer = Scores()
    blocked = select(service, scorer, packet)
    assert not blocked.selected and blocked.audit[0].reason == "opposite_direction"
    facts.append(observed(3, "name", Name(scene=1, person=3, original="师父")))
    assert select(service, scorer, packet).selected[0].key == c.key
    with pytest.raises(RightsError):
        select(service, scorer, packet + b" ")
    original = scorer.score

    def swap(*args):
        publication.batch = "b" * 64
        return original(*args)

    scorer.score = swap
    with pytest.raises(RightsError, match="stale_recall"):
        select(service, scorer, packet)


@pytest.mark.parametrize("other", [False, True])
def test_case_G06_story_complete_competes_before_source_dedup(other):
    from novel.library.rank import Ranker

    local = item(1, group="渡口")
    full = replace(item(2, p=3, group="渡口", parent=4, done=True), version=local.version)
    second = item(3)
    choices = [local, full] + ([second] if other else [])
    task = recall(keyword=choices)
    result = Ranker(Scores({1: 9, 2: 8, 3: 6}), verify=lambda _: True).rank(task)
    assert [c.key for c in result.selected] == [full.key] + ([second.key] if other else [])
    assert next(r for r in result.audit if r.candidate.key == local.key).reason == "same_source"

    for scope in ("对话", "场景"):
        question = task.question.model_copy(
            update={"需读范围": Span(起="开口", 止="付清", 粒度=scope)}
        )
        chosen = Ranker(Scores({1: 9, 2: 8, 3: 6}), verify=lambda _: True).rank(
            replace(task, question=question)
        )
        assert chosen.selected[0].key == local.key
        assert full.key not in {c.key for c in chosen.selected}
    far = Ranker(Scores({1: 9, 2: -8, 3: 6}), verify=lambda _: True).rank(task)
    assert local.key == far.selected[0].key and full.key not in {c.key for c in far.selected}


def test_case_G06_story_independent_arcs_share_spare_capacity_but_not_versions():
    from novel.library.rank import Ranker

    first = item(1, group="竹海", parent=10, done=True)
    duplicate = replace(first, hit=Window(1, 1, 1, 3))
    adjacent = replace(first, target=Window(2, 0, 2, 4))
    second = replace(item(2, p=4, group="竹海", parent=11, done=True), version=first.version)
    edition = item(3, p=5, group="竹海", parent=12, done=True)
    intersect = replace(
        item(4, p=6, group="竹海", parent=13, done=True),
        version=first.version,
        target=Window(1, 0, 6, 4),
    )
    third = replace(item(5, p=8, group="竹海", parent=14, done=True), version=first.version)
    different = item(6)
    choices = [first, duplicate, adjacent, edition, intersect, second, third]
    scores = Scores({1: 10, 2: 9, 3: 9.9, 4: 9.8, 5: 8, 6: 7})
    ranker = Ranker(scores, verify=lambda _: True)
    one = ranker.rank(recall(keyword=choices))
    assert [c.key for c in one.selected] == [first.key, second.key, third.key]
    rows = {r.candidate.key: r for r in one.audit}
    assert rows[adjacent.key].reason == "duplicate_process"
    assert len(rows[first.key].hits) == 2
    assert rows[edition.key].reason == rows[intersect.key].reason == "same_source"
    two = ranker.rank(recall(keyword=[*choices, different]))
    assert [c.key for c in two.selected] == [first.key, second.key, different.key]


def test_case_G06_story_long_tail_reaches_rerank_and_overrides_wrong_direction():
    from novel.library.rank import Batches, Direction, Ranker, Score
    from novel.library.retrieve import Step

    reverse = "师父替徒弟还债，连田也卖了。"
    weak = "是要帮师父还债吗？他摇了摇头。"
    actual = "徒弟把最后一匹马牵进了当铺。"
    later = "掌柜将老先生的欠条交给徒弟，撕成两半。"
    wrong = replace(item(1), quote=reverse)
    local = replace(item(2), quote=weak)
    tail = replace(
        item(3, done=True, parent=9),
        quote=actual,
        target=Window(1, 0, 600, 4),
        steps=(
            Step(Window(1, 0, 1, 4), 1, actual, (1,), 1, None),
            Step(Window(72, 0, 72, 4), 25, "他将当票交给账房。", (1,), 2, None),
            Step(Window(600, 0, 600, 4), 177, later, (1,), 3, None),
        ),
    )
    rows = [wrong, local, *(item(n) for n in range(4, 15)), tail]
    task = recall(original=rows)
    q = task.question.model_copy(update={"需读范围": Span(起="开口", 止="付清", 粒度="跨卷过程")})

    class Model:
        strong = True

        def score(self, question, choices):
            assert "跨卷过程" in question and any(text == actual for _, text in choices)
            values = {reverse: 11, weak: 8, actual: 6.5 if self.strong else -10}
            return Batches(
                "d" * 64, tuple(Score(values.get(t, 7), 18, len(d), len(t)) for d, t in choices)
            )

    model = Model()
    ranker = Ranker(
        model,
        verify=lambda _: True,
        direction=lambda _, c: (
            Direction("徒弟", "师父", "代为还债") if c.key == wrong.key else None
        ),
    )
    result = ranker.rank(replace(task, question=q))
    assert result.audit[0].reason == "opposite_direction"
    assert result.audit[-1].score and result.audit[-1].candidate.key == tail.key
    assert result.selected[-1].steps[-1].chapter == 177
    assert result.selected[-1].steps[-1].quote == later
    model.strong = False
    assert tail.key not in {c.key for c in ranker.rank(replace(task, question=q)).selected}


@pytest.mark.parametrize(
    ("surface", "related"), [(("行旅",), ("职场",)), (("职场",), ("行旅",)), ((), ())]
)
def test_case_G06_situation_hit_from_unseen_work_gets_one_comparison(surface, related):
    from novel.library.rank import Ranker

    # Repeated keyword and original hits occupy the conventional first twelve.
    many = [item(n, group="同一作品", genres=surface) for n in range(1, 13)]
    alternative = item(13, genres=related)
    tail = item(14)
    request = recall(keyword=many, original=many, situation=[many[0], alternative, tail])
    question = request.question.model_copy(
        update={"需读范围": Span(起="开口", 止="付清", 粒度="场景")}
    )
    scorer = Scores({1: 8, 13: 9})
    result = Ranker(scorer, verify=lambda _: True).rank(replace(request, question=question))
    assert len(scorer.calls) == 1 and len(scorer.calls[0]) == 13
    assert [c.key for c in result.selected] == [alternative.key, many[0].key]
    entries = {r.candidate.key: r for r in result.audit}
    assert entries[alternative.key].ranks == {"situation": 2}
    assert entries[tail.key].reason == "fusion_cut"


@pytest.mark.parametrize(
    ("second", "score", "genres", "chosen"),
    [
        (7, 5, ("职场",), [1, 3, 4]),
        (7, -8, ("职场",), [1, 2, 3]),
        (10, 5, ("职场",), [1, 2, 3]),
        (7, 5, ("职场", "行旅"), [1, 2, 3]),
        (7, 5, (), [1, 2, 3]),
    ],
)
def test_case_G06_other_genre_cannot_displace_a_much_better_local_match(
    second, score, genres, chosen
):
    from novel.library.rank import Ranker

    # A complete process already earned a slot. Compare against the actual displaced work.
    request = recall(
        keyword=[item(1), item(2), item(3, done=True)], situation=[item(4, genres=genres)]
    )
    result = Ranker(Scores({1: 11, 2: second, 3: 6, 4: score}), verify=lambda _: True).rank(request)
    assert [int(c.quote) for c in result.selected] == chosen
