"""N01. Cross-scene evidence uses the chapter's own receipt and responsibility intervals."""

from dataclasses import replace

import pytest

from novel.core.material import Span
from novel.memory import transfer
from novel.verify import extract
from novel.workflow import graph
from tests import test_release as public
from tests.test_candidate_extract import WHO, answer, quote, statement
from tests.test_continue_runner import Stream
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import end as end
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import one, run
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source
from tests.test_scene_chain import two as two
from tests.test_transfer import item

pytestmark = pytest.mark.offline


def test_case_N01_two_signed_groups_bind_their_actual_voices_without_new_extraction(two):
    from novel.verify.coverage import Merge, groups

    options = dict(moments=(1, 2))
    _, left = one(two, 1, **options)
    right, part = one(two, 2, **options)
    stages = run(two, **options)
    base = stages.assemble()
    s, root, db = stages.snapshot, stages.root, stages.db
    draft = base.candidate

    def read(c):
        return extract.results(c, stages.store, s, root)

    with pytest.raises(ValueError, match="uncommitted_extract"):
        db.read(read)
    x = Merge(stages.gateway, stages.store, WHO, s, root)
    assert not x.schedule()
    with pytest.raises(ValueError, match="no_extract_batch"):
        x.execute(1)  # An old V01.scene with the same writer is not a merge attempt.
    merged = x.result()
    assert merged == base == db.read(read) and merged.batches == 2
    assert draft.writer == part.candidate.writer and draft.revision != part.candidate.revision
    assert draft.extract_task not in {p.candidate.extract_task for p in [left, part]}

    def inspect(c):
        a, b = groups(c, stages.store, s, draft)
        assert (a.unit.root, b.unit, a.part, b.part) == (root, right, left, part)
        assert [(v.first, v.last, v.viewpoint, v.moment) for v in (a, b)] == [
            (1, 3, "全知", 1),
            (4, 4, "沈禾", 2),
        ]
        assert any(label == "前场实发接缝" for label, _ in b.facts)
        assert graph.current(c, s.book_id, draft.extract_task)["state"] == "done"
        assert (
            c.execute(
                "SELECT count(*) FROM receipts WHERE operation='candidate_extract'"
            ).fetchone()[0]
            == 3
        )
        assert c.execute("SELECT count(*) FROM candidate_extract_batches").fetchone()[0] == 2
        assert not c.execute("SELECT 1 FROM candidate_reviews").fetchone()
        assert not c.execute("SELECT 1 FROM chapters").fetchone()
        altered = dict(draft.manifest, calls=draft.manifest["calls"][::-1])
        with pytest.raises(ValueError):
            groups(c, stages.store, s, replace(draft, manifest=altered))

    db.read(inspect)
    with pytest.raises(ValueError):
        Merge(stages.gateway, stages.store, WHO, s, root, recheck="all").schedule()


PROMISE = "沈禾答应把原账册交给许川。"
BREAK = "船桨碰了两下石阶。"
GIVE = "沈禾将原账册递给许川。"
TAKE = "许川接过了原账册。"
WAIT = "许川抬手，示意稍等。"
AFTER = "沈禾走到桥头，回头问起开船的时辰。"


def facts(lines, paragraph=1, first=1):
    data = answer(coverage=range(first, first + len(lines)))
    for n, line in enumerate(lines, paragraph):
        if line == PROMISE:
            change = statement(line=line)
        elif line == GIVE:
            change = item(line, after="已交出")
            if TAKE not in lines:
                data["未完"].append(
                    dict(
                        事项="接册",
                        在场者=["沈禾", "许川"],
                        已到哪一步="递给许川",
                        引句=[quote(line, n)],
                    )
                )
        elif line == TAKE:
            change = item(line)
        else:
            continue
        data["变化"].append(dict(change, 引句=[quote(line, n)]))
    return data


def script(two, split, tail):
    from novel.writing.scenes import Scenes

    cfg, svc, store, _ = two[1]
    tape = Stream(cfg, svc)
    lines = (PROMISE, BREAK, GIVE, tail, AFTER)
    for block, message in (
        (
            lines[:split],
            "从沈禾持有原账册。接着写，跟随全知。写沈禾亲手将原账册交给许川，让许川收到原账册。写到渡口私语。",
        ),
        (lines[split:], "从沈禾此刻可见的现场接起。跟随沈禾。让沈禾在桥上追问开船。"),
    ):
        tape.expect("P08", "main", dict(给主笔的任务=message))
        tape.expect("W01", "main", public.PASS)
        tape.expect("W04", "main", "\n".join(block))
        tape.expect("V01", "scene", facts(block))
    scenes = Scenes(tape.gateway(), store, dict(public.ROLES, V01=WHO), two[2])
    base = scenes.run()
    assert len(tape.calls) == 8 and not tape.queue
    return base, tape


@pytest.mark.parametrize("split,tail", [(2, TAKE), (3, TAKE), (4, TAKE), (3, WAIT)])
def test_case_N01_across_handoff_splits_only_the_receipt_is_performance(two, split, tail):
    from novel.verify.coverage import Merge

    base, tape = script(two, split, tail)
    draft = base.candidate
    s, store = two[2], two[1][2]

    def restart(**config):
        return Merge(tape.gateway(), store, WHO, s, draft.parent, **config)

    if split == 3:
        tape.expect("V01", "merge", facts([GIVE], 3, 1), GIVE)
        assert restart().schedule() == (3,)
        assert restart().job(3).scene == 1
        restart().execute(3)
        data = facts([tail], 4, 2)
        tape.expect("V01", "merge", data, "接册", "递给许川", tail)
        assert restart().schedule() == (4,)
        step = restart().job(4)
        assert step.scene == 2 and step.viewpoint == "沈禾"
        pin = restart().execute(4)
        assert restart().execute(4) == pin
    assert not restart().schedule()
    result = restart().result()
    assert not tape.queue and len(tape.calls) == (10 if split == 3 else 8)
    assert result == restart().db.read(lambda c: extract.results(c, store, s, draft.parent))
    assert len(result.coverage) == 5 and result.candidate.text == "\n".join(
        (PROMISE, BREAK, GIVE, tail, AFTER)
    )
    assert [x.source.quote for x in result.changes] == [PROMISE, GIVE] + (
        [TAKE] if tail == TAKE else []
    )
    view = restart().db.read(
        lambda c: transfer.candidate(c, store, s, draft.parent, branch=draft.branch)
    )
    assert view.digest == result.digest
    assert len(view.agreements) == 1
    assert view.amount("实体2", "持有", "拟议人物:许川") == int(tail == TAKE)
    assert view.amount("实体2", "持有", "实体1") == int(tail != TAKE)
    assert view.balance(3) == int(tail != TAKE)
    if tail == TAKE:
        assert not result.unfinished
        assert view.credits[0].events[-1].source.quote == TAKE
    else:
        assert view.in_transit and not view.credits
        assert result.unfinished and result.unfinished[0].source.quote == GIVE


def test_case_N01_restart_keeps_larger_manual_scope_and_replaces_only_its_rows(two):
    from novel.verify.coverage import Merge

    base, tape = script(two, 4, TAKE)

    def restart(scope=None):
        return Merge(tape.gateway(), two[1][2], WHO, two[2], base.candidate.parent, recheck=scope)

    target = (Span(1, 0, 2), Span(5, 0, len(AFTER)))
    tape.expect("V01", "merge", facts([PROMISE]), PROMISE)
    assert restart(target).schedule() == (3,)
    with pytest.raises(ValueError):
        restart(target[:1]).schedule()
    restart().execute(3)
    tape.expect("V01", "merge", facts([AFTER], 5, 2), AFTER)
    assert restart().schedule() == (4,)
    restart().execute(4)
    assert restart().schedule() == ()
    result = restart().result()
    assert result.digest != base.digest and result.batches == 4
    assert result.changes[1:] == base.changes[1:]
    assert result.changes[0].key == (3, 1)
    assert not tape.queue


def test_case_N01_recheck_disjoint_splits_cannot_import_future_actions(tmp_path):
    from types import SimpleNamespace

    from novel.verify.coverage.ranges import connected, next_spans
    from novel.verify.extract.materials import shorten
    from tests.test_scene_evidence import candidate

    left, right = "渡船到了。绳子还没摘。", "掌柜早已离开。"
    draft = candidate(tmp_path, 1, left + "\n\n" + right, last=2)
    units = (
        SimpleNamespace(first=1, last=1, moment=3),
        SimpleNamespace(first=2, last=3, moment=2),
    )
    (first,) = next_spans(draft, units, (1, 2, 3), ())
    (sentence,) = shorten(draft, (first,))
    assert sentence == Span(1, 0, len("渡船到了。"))
    assert shorten(draft, (sentence,))[0].end == 2
    assert next_spans(draft, units, (1, 3), (sentence,)) == (Span(1, sentence.end, len(left)),)
    assert next_spans(draft, units, (1, 3), (first,)) == (Span(3, 0, len(right)),)
    for wrong in ((Span(1, 1, 2),), (first, first), (first, Span(2, 0, 0))):
        with pytest.raises(ValueError, match="coverage_gap"):
            next_spans(draft, units, (1, 3), wrong)
    assert not connected(units, 1, 2)
    units[1].moment = 3
    assert connected(units, 1, 2)
    assert not connected(units, 1, 3)
