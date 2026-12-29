"""D04. A local reread must account for each source without replacing confirmed neighbours."""

import json

import pytest

from novel.book import extract, verify
from novel.book.resolve.protocol import Proposal
from novel.gateway.dispatch import DispatchError
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import FIRST, NEGATIVE, SECOND, THIRD, answer, entry
from tests.test_commission_resolve import group, person, proposal
from tests.test_commission_verify import independent, line, report

pytestmark = pytest.mark.offline
SHARED = "沈禾须交出账簿，并取回签条，再向县令作证。"
ESCORT = "沈禾须送人出城。"
RETURN = "沈禾须赶回铺子。"


def claims(*facts):
    items = [entry(i, 1, q, "未来硬要求", a) for i, (q, a) in enumerate(facts, 1)]
    return dict(
        条目=items, 段落覆盖=[dict(段号=1, 条目序号=list(range(1, len(items) + 1)))], 待回查=[]
    )


def identities(*refs):
    return proposal(
        group([(person(i, "沈禾", category="事项"), 2 if q == NEGATIVE else 1, q) for i, q in refs])
    )


@pytest.fixture
def batches():
    def reply(batch):
        if batch == 1:
            return claims((SHARED, "交出账簿"), (SHARED, "持有签条"))
        return answer(batch)

    return SHARED + ESCORT + RETURN + FIRST[FIRST.index("见附件") :], SECOND, reply


def test_case_D04_targeted_repair_preserves_neighbours_and_resumes_local_groups(chain):
    book, reopen, queue, seen = chain
    queue.extend(
        [
            ("I02", identities((1, SHARED), (2, SHARED), (3, NEGATIVE))),
            ("I03", independent()),
            (
                "I03",
                report(
                    line(1, 1, SHARED),
                    line(1, 2, SHARED, "解释过强"),
                    *(line(1, "漏项", q, "漏提") for q in (SHARED, ESCORT, RETURN)),
                    line(2, 3, NEGATIVE),
                    line(3, "无须登记", THIRD, "无须登记"),
                    conclusion="需局部重提",
                ),
            ),
        ]
    )
    with reopen() as (db, story, worker, audit):
        worker.execute(*worker.schedule())
        audit.execute(*audit.schedule())
        audit.execute(*audit.schedule())
        (step,) = audit.schedule()
        state, inputs = audit._read()
        scope = json.loads(audit._lookup(step)["scope"])
        current, gap = (SHARED, "取回签条"), (SHARED, "向县令作证")
        wrong = (SHARED, "交出账簿")
        for facts in [
            (current,),
            (current, current),
            (current, wrong),
            (current, (ESCORT, "送人出城")),
        ]:
            data = extract.Extract.model_validate(claims(*facts))
            assert verify._check(scope, state, inputs.rows, data) is None
        queue.append(("I01", claims(current, gap)))
        audit.execute(step)
        assert "已保留" in seen[-1][1]
        (step,) = audit.schedule()
        frozen = story.gateway.prepare(audit.job(step)).frozen.fingerprint
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
    queue.extend(
        [
            ("I01", claims((ESCORT, "送人出城"), (RETURN, "赶回铺子"))),
            ("I02", identities((4, SHARED), (5, SHARED), (6, ESCORT))),
            ("I02", identities((7, RETURN))),
            (
                "I03",
                report(
                    *(line(1, i, SHARED) for i in (1, 4, 5)), line(1, 6, ESCORT), line(1, 7, RETURN)
                ),
            ),
        ]
    )
    with reopen() as (db, story, _, audit):
        assert audit.schedule() == (step,)
        assert story.gateway.prepare(audit.job(step)).frozen.fingerprint == frozen
        audit.execute(step)
        (part,) = audit.schedule()
        current, inputs = audit._read()
        scope = json.loads(audit._lookup(part)["scope"])
        assert scope["ids"] == [4, 5, 6] and scope["later"] == [7]
        unsafe = identities((4, SHARED), (5, SHARED), (6, ESCORT))
        unsafe["关联"][0].update(决定="归为同一对象", 保留对象=[4])
        assert verify._check(scope, current, inputs.rows, Proposal.model_validate(unsafe)) is None
        audit.execute(part)
        assert "候选号" in seen[-1][1]
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
    with reopen() as (db, _, _, audit):
        audit.execute(*audit.schedule())
        audit.execute(*audit.schedule())
        assert not audit.schedule() and not queue
        assert "局部重提复核" in seen[-1][1] and "持有签条" in seen[-1][1]
        result = db.read(lambda c: verify.results(c, book))
        assert result.publishable and set(result.approved) == {1, 3, 4, 5, 6, 7}
        assert result.approved[1] == state.candidates[1]
        assert result.approved[3] == state.candidates[3]
        assert not any(g.决定 == "归为同一对象" for g in result.groups)
        assert (
            db.read(lambda c: extract.results(c, book))[0].candidates[1].item.原称与内容.动作
            == "持有签条"
        )


@pytest.mark.parametrize("old", [False, True])
def test_case_D04_repeated_neighbour_never_supersedes_current_claim(chain, monkeypatch, old):
    book, reopen, queue, seen = chain
    queue.extend(
        [
            ("I02", identities((1, SHARED), (2, SHARED), (3, NEGATIVE))),
            ("I03", independent()),
            (
                "I03",
                report(
                    line(1, 1, SHARED),
                    line(1, 2, SHARED, "解释过强"),
                    line(2, 3, NEGATIVE),
                    line(3, "无须登记", THIRD, "无须登记"),
                    conclusion="需局部重提",
                ),
            ),
        ]
    )
    with reopen() as (_, story, worker, audit):
        worker.execute(*worker.schedule())
        audit.execute(*audit.schedule())
        audit.execute(*audit.schedule())
        with monkeypatch.context() as patch:
            if old:
                patch.setattr(verify, "archived", lambda: True)
            (step,) = audit.schedule()
            frozen = story.gateway.prepare(audit.job(step)).frozen.fingerprint
    with reopen() as (db, story, _, audit):
        job = audit.job(step)
        assert story.gateway.prepare(job).frozen.fingerprint == frozen
        if old:
            queue.append(("I01", claims((SHARED, "取回签条"))))
            audit.execute(step)
            assert "已保留" not in seen[-1][1]
            return
        queue.extend([("I01", claims((SHARED, "交出账簿")))] * 2)
        with pytest.raises(DispatchError, match="schema_error"):
            audit.execute(step)
        assert not queue and audit.pending() == (step,)
        state, _ = audit._read()
        assert set(state.candidates) == {1, 2, 3} and state.approved == {1, 3}
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
