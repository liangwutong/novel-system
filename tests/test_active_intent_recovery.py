"""A metered pair only reopens intake for the same verified, not-yet-adopted main reading."""

import pytest

from novel.book import intent
from novel.book.intent.protocol import Direction, evaluate, restore_quotes
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_active_intent import batches as batches
from tests.test_active_intent import direction, interpret
from tests.test_active_intent import verified as verified
from tests.test_commission_intent import PUBLIC, SECRET

pytestmark = pytest.mark.offline


def stopped(verified):
    book, reopen, queue, seen = verified
    queue.extend([("I04", "length"), ("I04", "length")])
    for attempt in (1, 2):
        with reopen() as (_, story, _, check):
            owner = interpret(story, check.store)
            assert owner.schedule() == (1,)
            with pytest.raises(DispatchError, match="truncated"):
                owner.execute(1)
            owner.service.runtime.clock.seconds += 100
            owner.service.recover()
            if attempt == 1:
                with pytest.raises(DispatchError, match="reread_source"):
                    owner.prepare_recovery()
    assert not queue
    return verified


def test_case_D05_recovery_checks_metered_pair_without_adopting(verified):
    book, reopen, queue, seen = stopped(verified)
    with reopen() as (db, story, _, check):
        owner = interpret(story, check.store)
        n = len(seen)
        parent = owner.prepare_recovery()
        assert owner.prepare_recovery() == parent
        assert db.read(lambda c: graph.current(c, book, parent))["state"] == "ready"
        with pytest.raises(ValueError, match="intent_basis_changed"):
            owner.recover_main()
        assert owner.pending() == (1,) and len(seen) == n
        with pytest.raises(ValueError, match="incomplete_intent"):
            db.read(lambda c: intent.results(c, book))


def test_case_D05_compact_binds_current_quote_identity_and_visibility(verified):
    _, reopen, _, _ = verified
    with reopen() as (_, story, _, check):
        worker = interpret(story, check.store)
        inputs = worker._inputs()
    scope = dict(mode="main", paragraphs=list(inputs.rows))
    data = direction()
    private = data["整书意图"][0]
    private["依据"][0]["引句"] = private["解释"] = "引2-1"
    raw = Direction.model_validate(data)
    expanded = restore_quotes(raw, inputs)
    assert raw.整书意图[0].解释 == "引2-1"
    assert expanded.整书意图[0].解释 == expanded.整书意图[0].依据[0].引句 == SECRET
    assert evaluate(expanded, scope, inputs, ())["action"] == "final"
    assert expanded.可见短版[0].短句 == PUBLIC
    data["可见短版"][0]["短句"] = "引2-1"
    assert (
        evaluate(restore_quotes(Direction.model_validate(data), inputs), scope, inputs, ())[
            "action"
        ]
        == "rewrite"
    )
    private["依据"][0]["段号"] = 2
    assert (
        evaluate(restore_quotes(Direction.model_validate(data), inputs), scope, inputs, ()) is None
    )
    private["依据"][0].update(段号=1, 引句="引1-1")
    assert (
        evaluate(restore_quotes(Direction.model_validate(data), inputs), scope, inputs, ()) is None
    )


def test_case_D05_selected_main_cannot_be_replaced(verified):
    book, reopen, queue, seen = verified
    queue.append(("I04", direction()))
    with reopen() as (db, story, _, check):
        owner = interpret(story, check.store)
        receipt = owner.execute(*owner.schedule())
        with pytest.raises(ValueError, match="wrong_recovery"):
            owner.prepare_recovery()
        assert owner.execute(1) == receipt and not queue


def _bind(story, check, monkeypatch):
    from ops import story_baseline as road
    from ops.story_intake import Originals

    s = story.gateway.service
    inputs = interpret(story, check.store)._inputs()
    files = {row.version.text.source: row.version for row in inputs.rows.values()}
    originals = Originals(files, len(inputs.rows))
    monkeypatch.setattr(road, "RECEIVER", story.receivers["I01"])
    auth, _ = road._rights(s, check.store, originals, "c" * 64, story.gateway.committer.current())
    story.gateway.authority = auth
    for gateway in story.gateway._routes.values():
        gateway.authority = auth


@pytest.mark.parametrize("recovery", [False, True])
def test_case_D05_bound_semantic_before_new_reading(verified, monkeypatch, recovery):
    book, reopen, queue, seen = stopped(verified) if recovery else verified
    with reopen() as (db, story, _, check):
        _bind(story, check, monkeypatch)
        parent = interpret(story, check.store).prepare_recovery() if recovery else 1
        state, inputs = check._read()
        readings = [
            dict(段号=i, 必要含义="原文已见", 仍可有的读法=[])
            for i, row in inputs.rows.items()
            if row.citation and row.citation.quote.strip()
        ]
        rows = []
        for n in (2, 3, 4):
            item = state.candidates[n].item
            fields = item.原称与内容.model_dump()
            rows.append(
                dict(
                    候选号=n,
                    来源段号=item.段号与原句[0].段号,
                    类别=item.类别,
                    主体=fields.pop("原称"),
                    **fields,
                    故事时间=item.适用时点或章位.故事时间,
                    知情者=item.谁知情与何时能公开.知情者,
                    理由="保留原句的时态",
                )
            )
        queue.extend(
            [
                ("I03", dict(独读=readings)),
                ("I03", dict(逐项核对=rows, 结论="可发布", 范围=[1, 2], 待补原句=[])),
            ]
        )
        check.semantic_review(parent=parent)
        assert not queue and check._read()[0].semantic_done
        check.semantic_review(parent=parent)
        assert db.read(lambda c: graph.current(c, book, parent))["state"] == "ready"
    with reopen() as (db, story, _, check):
        _bind(story, check, monkeypatch)
        owner = interpret(story, check.store)
        if recovery:
            assert owner.recover_main() == 1
            assert owner.recover_main() == 1
            assert owner.job(1).request.parent == parent
        else:
            assert owner.schedule() == (1,)
    with reopen() as (db, story, _, check):
        _bind(story, check, monkeypatch)
        owner = interpret(story, check.store)
        response = direction()
        if recovery:
            private = response["整书意图"][0]
            private["解释"] = private["依据"][0]["引句"] = "引2-1"
        queue.append(("I04", response))
        owner.execute(*owner.schedule())
        assert not owner.schedule() and not queue
        assert db.read(lambda c: graph.current(c, book, 1))["state"] == "ready"
        assert db.read(lambda c: intent.public(c, book)) == (intent.Public(1, PUBLIC, "偏好"),)
