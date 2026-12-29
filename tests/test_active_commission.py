"""D03/D04. Carry actual two-batch intake across resolution and independent reassessment."""

import json
from contextlib import contextmanager

import pytest

from novel.book import extract, resolve, verify
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.core.rights import Receiver
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import DispatchError, Gateway
from novel.gateway.dispatch.authority import Authority
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH, PRO
from novel.workflow.lease import LeaseService
from ops.story_gateway import assemble, standard_roles
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import FIRST, NEGATIVE, SECOND, TASK, THIRD, answer, entry
from tests.test_commission_resolve import response
from tests.test_commission_verify import compared, independent
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


@pytest.fixture
def batches():
    return FIRST, SECOND, answer


@pytest.fixture
def chain(tmp_path, commission, monkeypatch, active_evidence, batches):
    first, second, reply, *inquiry = batches
    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_bytes((first + "\r\n" + second).encode())
    book = submit(target_chars=1_500_000)["book_id"]
    store = book_store(cfg, book)
    roles = tuple(
        r
        for r in standard_roles(Receiver("I01", "deepseek", "cn", 3600, True, True))
        if r.schema.key.card in {"I01", "I02", "I03", "I04"}
        or (inquiry and r.schema.key == RoundKey("B03", "I03"))
    )
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    queue = [("I01", reply(1)), ("I01", reply(2))]
    seen = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
            seen.append((job.schema.key, packet.compiled.user))
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            body = json.loads(envelope["body"])
            card = envelope["locator"]["card"]
            purpose = envelope["context"]["purpose"]
            assert body["stream"] is False and body["response_format"] == {"type": "json_object"}
            assert body["model"] == (PRO if card in ("I03", "B03") else FLASH)
            assert body["reasoning_effort"] == ("low" if card in ("I01", "B03") else "high")
            if purpose == "probe" and card == "B03":
                value = {"决定": "继续"}
            elif purpose == "probe":
                value = (
                    {"条目": [ALLOW]}
                    if card == "W01"
                    else {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
                )
            else:
                target, value = queue.pop(0)
                assert purpose == "summary" and target == card
            if value == "unknown":
                raise ConnectionError("unknown")
            if value in ("length", "exhausted"):
                from tests.test_commission_extract import meter

                usage = meter(399, body["max_tokens"])
                if value == "exhausted":
                    usage["completion_tokens_details"] = {"reasoning_tokens": body["max_tokens"]}
                frame = event(body["model"], "", "length", stream=False, usage=usage)
            else:
                frame = event(
                    body["model"], encode(value).decode(), "stop", stream=False, usage=METER
                )
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    @contextmanager
    def reopen():
        with book_database(cfg, book) as db, catalog_database(cfg) as cat:
            service = LeaseService(db, rt)
            account = Accounting(Ledger(cat, rt), policies)
            story = assemble(
                cfg, service, Authority(lambda *_: "c" * 64), account, roles, replay=Tape()
            )
            for role in roles:
                if role.schema.key.card == "B03":
                    for profile in story.profiles["B03"]:
                        story.probe(profile, send=True)
                else:
                    story.probe(story.profiles[role.schema.key], send=True)
            yield (
                db,
                story,
                resolve.Resolution(
                    story.gateway, store, story.receivers["I02"], profile=story.profiles["I02"]
                ),
                verify.Verification(story.gateway, store, story.receivers, profiles=story.profiles),
            )

    with reopen() as (_, story, _, _):
        intake = extract.Extraction(
            story.gateway,
            store,
            story.receivers["I01"],
            profile=story.profiles["I01"],
            batch_budget=7000,
        )
        assert intake.schedule() == (1, 2)
        for n in (1, 2):
            intake.execute(n)
        assert not queue
    return book, reopen, queue, seen


@pytest.mark.parametrize("batches", [(FIRST, SECOND, answer, True)])
@pytest.mark.parametrize("end", ["proceed", "return", "insufficient", "reject"])
def test_case_D04_active_metered_read_recovery(chain, end):
    from novel.gateway.tools import Broker

    book, reopen, queue, seen = chain

    def run():
        with reopen() as (db, story, _, verifier):
            verifier.service.runtime.clock.seconds += 180
            verifier.service.recover()
            verifier.broker = Broker(verifier.service, verifier.store, lambda *_: "c" * 64)
            rows = db.read(lambda c: extract.read(c, book, verifier.store))
            head = story.gateway.committer.current()
            return verifier._inquire(head, rows, {"read": [1]}, 1)

    invalid = {
        "决定": "退回",
        "受影响的事": "指代",
        "依据": [{"材料编号": "M1", "段号": 1, "引句": "无此句"}],
    }
    queue.append(("B03", invalid))
    with pytest.raises(DispatchError, match="schema_error"):
        run()
    queue.append(("B03", "length" if end == "insufficient" else "exhausted"))
    with pytest.raises(DispatchError, match="truncated"):
        run()
    if end == "insufficient":
        with pytest.raises(DispatchError, match="reread_source"):
            run()
        return
    response = {"决定": "继续"}
    if end == "return":
        response = dict(invalid, 依据=[dict(材料编号="M1", 段号=1, 引句=TASK)])
    if end == "reject":
        response = invalid
    queue.append(("B03", response))
    if end == "proceed":
        assert run().task_id == run().task_id == 1
    elif end == "return":
        for _ in range(2):
            with pytest.raises(ValueError, match="read_blocked"):
                run()
    else:
        for reason in ("schema_error", "extraction_rejected"):
            with pytest.raises(DispatchError, match=reason):
                run()
    calls = [x for k, x in seen if k.card == "B03"]
    assert len(calls) == 3 and not queue
    assert all(TASK in x for x in calls)
    assert "是否需要额外原段" in calls[-1]


@pytest.mark.parametrize("lost_commit", [None, "settle", "receive", "save"])
def test_case_D04_expired_review_stays_held_while_replacement_is_selected(
    chain, monkeypatch, lost_commit
):
    from dataclasses import replace

    from ops.story_gateway import check_holds

    book, reopen, queue, seen = chain
    bad = compared()
    bad["逐项核对"].pop()
    queue.extend([("I02", response()), ("I03", independent()), ("I03", bad), ("I03", "unknown")])
    with reopen() as (_, _, worker, check):
        worker.execute(*worker.schedule())
        check.execute(*check.schedule())
        (step,) = check.schedule()
        with pytest.raises(DispatchError, match="schema_error"):
            check.execute(step)
        with pytest.raises(ConnectionError, match="unknown"):
            check.execute(step)
        task = check._lookup(step)["task_id"]
        old = check.service.latest(task)
        assert old.attempt == 2 and old.state == "unknown"
    with reopen() as (_, story, _, check):
        svc = check.service
        job = check.job(step)
        gateway = story.gateway._pick(job.schema.key, job.profile)
        meter = gateway.accounting
        frozen = meter.ledger.balance(book)
        assert frozen.held > 0 and not meter.replace_unknown
        authorized = replace(meter, replace_unknown=True)
        with pytest.raises(PermissionError, match="unreconciled"):
            check_holds(svc, authorized, replacing=old.call_id)
        svc.runtime.clock.seconds += 610
        svc.recover()
        with pytest.raises(PermissionError, match="recovery_scope"):
            check_holds(svc, meter, replacing=old.call_id)
        with pytest.raises(PermissionError, match="unreconciled"):
            check_holds(svc, authorized, replacing="b" * 64)
        with pytest.raises(PermissionError, match="unreconciled"):
            check_holds(svc, meter)
        check_holds(svc, authorized, replacing=old.call_id)
        assert not queue and meter.ledger.balance(book) == frozen
        queue.append(("I03", compared()))
        gateway.accounting = authorized
        if lost_commit:

            def fault(*args):
                raise RuntimeError("lost_commit")

            with monkeypatch.context() as isolated:
                if lost_commit == "settle":
                    original = Ledger.settle

                    def interrupt(self, req, *args, **kwargs):
                        if req.attempt == 3:
                            fault()
                        return original(self, req, *args, **kwargs)

                    isolated.setattr(Ledger, "settle", interrupt)
                elif lost_commit == "receive":
                    isolated.setattr(LeaseService, "receive", fault)
                else:
                    isolated.setattr(verify, "save", fault)
                with pytest.raises(RuntimeError, match="lost_commit"):
                    check.execute(step, expired=old.call_id)
            assert svc.latest(task).state == ("complete" if lost_commit == "save" else "unknown")
            assert check_holds(svc, meter, restore=True) == task
            with pytest.raises(PermissionError, match="unreconciled"):
                check_holds(svc, meter)
            svc.runtime.clock.seconds += 180
            svc.recover()
            gateway.accounting = meter
            ref = check.execute(step)
        else:
            ref = check.execute(step, expired=old.call_id)
        assert svc.latest(task).attempt == 3 and svc.latest(task).result_ref == ref
        assert svc.attempt(task, 2) == old and not queue
        assert seen[-1] == seen[-2]
        after = meter.ledger.balance(book)
        assert after.held == frozen.held and after.settled > frozen.settled
        check_holds(svc, meter)
        with pytest.raises(PermissionError, match="recovery_scope"):
            check_holds(svc, authorized, replacing=old.call_id)
    with reopen() as (db, _, _, check):
        assert check.execute(step) == ref
        assert db.read(lambda c: verify.results(c, book)).publishable
        assert not queue


def _second_mention(batch):
    data = answer(batch)
    if batch == 2:
        data["条目"][0]["段号与原句"][0]["原句"] = "另有一个沈禾要签条，" + NEGATIVE
    return data


@pytest.mark.parametrize("batches", [(FIRST, "另有一个沈禾要签条，" + SECOND, _second_mention)])
@pytest.mark.parametrize("old", [False, True])
def test_case_D03_same_spelling_at_two_positions_is_not_an_identity_proof(chain, old):
    from tests.test_commission_resolve import group, person, proposal

    book, reopen, queue, seen = chain
    same = [(person(i, "沈禾"), 1, TASK) for i in (1, 2)]
    elsewhere = [(person(3, "沈禾"), 2, "另有一个沈禾要签条，" + NEGATIVE)]
    with reopen() as (_, _, worker, _):
        if old:
            worker.layout = 4
        assert worker.schedule() == (1,)
    queue.append(("I02", proposal(group(same + elsewhere, "归为同一对象"))))
    with reopen() as (db, _, worker, _):
        with pytest.raises(DispatchError, match="schema_error") as rejected:
            worker.execute(1)
        assert rejected.value.diagnostic == "resolution_merge"
        assert ("同名分处[[1,2],[3]]" in seen[-1][1]) is not old
        assert worker.pending() == (1,)
        queue.append(("I02", proposal(group(same, "归为同一对象"), group(elsewhere))))
        worker.execute(1, reread_resolution=True)
        result = db.read(lambda c: resolve.results(c, book))
        assert [item.候选号 for item in result.proposals[0].关联] == [[1, 2], [3]]
        assert not queue


@pytest.mark.parametrize("bad", [False, True])
def test_case_D03_active_association_after_cold_restart(chain, bad):
    book, reopen, queue, seen = chain
    data = response()
    if bad:
        data["关联"][0]["段号与引句"][1]["引句"] = "提前拿回。"
    queue.append(("I02", data))
    with reopen() as (db, story, worker, _):
        assert worker.schedule() == (1,)
        if bad:
            with pytest.raises(DispatchError, match="schema_error") as rejected:
                worker.execute(1)
            assert rejected.value.diagnostic == "resolution_quote"
            with pytest.raises(ValueError, match="incomplete_resolution"):
                db.read(lambda c: resolve.results(c, book))
            assert worker.pending() == (1,) and not queue
            return
        done = worker.execute(1)
        assert story.gateway.committer.current().memory == 0
    with reopen() as (db, _, worker, _):
        assert worker.execute(1) == done and not worker.schedule()
        result = db.read(lambda c: resolve.results(c, book))
        assert result.proposals[0].关联[0].保留对象 == [1, 2, 3]
        assert [(v.batch, v.local_no) for v in result.candidates.values()] == [
            (1, 1),
            (1, 2),
            (2, 1),
        ]
        assert seen[-1][0] == RoundKey("I02") and len(seen) == 3 and not queue


@pytest.mark.parametrize("missing", [False, True])
def test_case_D04_active_independent_first_then_compare(chain, missing):
    book, reopen, queue, seen = chain
    queue.extend([("I02", response()), ("I03", independent())])
    with reopen() as (db, _, worker, check):
        worker.execute(*worker.schedule())
        (step,) = check.schedule()
        check.execute(step)
        key, message = seen[-1]
        assert key == RoundKey("I03", "independent")
        assert NEGATIVE in message and all(
            t not in message for t in (TASK, THIRD, "候选与归并", "逐句对读")
        )
        with pytest.raises(ValueError, match="incomplete_verification"):
            db.read(lambda c: verify.results(c, book))
    data = compared()
    if missing:
        data["逐项核对"].pop(0)
    queue.append(("I03", data))
    with reopen() as (db, story, _, check):
        (step,) = check.schedule()
        if missing:
            with pytest.raises(DispatchError, match="schema_error"):
                check.execute(step)
            with pytest.raises(ValueError, match="incomplete_verification"):
                db.read(lambda c: verify.results(c, book))
        else:
            receipt = check.execute(step)
            assert check.execute(step) == receipt and not check.schedule()
            outcome = db.read(lambda c: verify.results(c, book))
            assert outcome.publishable and set(outcome.approved) == {1, 2, 3}
        assert story.gateway.committer.current().memory == 0
        key, message = seen[-1]
        assert (
            key == RoundKey("I03", "compare")
            and "第三章前禁止取回。" in message
            and TASK in message
        )
        assert not queue and len(seen) == 5


@pytest.mark.parametrize("legacy,wrong_again", [(True, False), (False, True), (False, False)])
def test_case_D04_verify_anchors_resume_only_once(chain, monkeypatch, legacy, wrong_again):
    book, reopen, queue, seen = chain
    bad = compared()
    bad["逐项核对"].pop(0)
    queue.extend([("I02", response()), ("I03", independent()), ("I03", bad)])
    with reopen() as (_, _, worker, check):
        worker.execute(*worker.schedule())
        check.execute(*check.schedule())
        with monkeypatch.context() as old:
            if legacy:
                old.setattr(verify, "archived", lambda: True)
            (step,) = check.schedule()
        with pytest.raises(DispatchError, match="schema_error"):
            check.execute(step)
        assert not queue
        assert ("逐证目录" in seen[-1][1]) is not legacy
    queue.append(("I03", bad if wrong_again else compared()))
    with reopen() as (db, _, _, check):
        if wrong_again:
            with pytest.raises(DispatchError, match="schema_error"):
                check.execute(step)
            with pytest.raises(DispatchError, match="extraction_rejected"):
                check.execute(step)
            with pytest.raises(ValueError, match="incomplete_verification"):
                db.read(lambda c: verify.results(c, book))
        else:
            assert check.execute(step) == check.execute(step)
            assert db.read(lambda c: verify.results(c, book)).publishable
        message = seen[-1][1]
        assert message.count("逐证目录") == 1 and "重新独立核对" in message
        assert '["1",1,' in message and '["2",1,' in message and '["3",2,' in message
        assert "无候选段[3]" in message and not queue and len(seen) == 6


@pytest.mark.parametrize("failure", ["none", "once", "twice", "length"])
def test_case_D04_active_reextraction_freezes_current_mentions_and_layout(
    chain, monkeypatch, failure
):
    from novel.prompts.compile.model import canonical
    from tests.test_commission_resolve import group, person, proposal
    from tests.test_commission_verify import line, report

    book, reopen, queue, seen = chain
    correction = compared()
    correction["结论"] = "需局部重提"
    for row in correction["逐项核对"][:2]:
        row["判定"] = "解释过强"
    queue.extend(
        [
            ("I02", response()),
            ("I03", independent()),
            ("I03", correction),
            ("I01", answer(1)),
        ]
    )
    with reopen() as (_, story, worker, check):
        worker.execute(*worker.schedule())
        for _ in range(3):
            check.execute(*check.schedule())
        (step,) = check.schedule()
        frozen = story.gateway.prepare(check.job(step)).frozen.fingerprint
        assert not queue

    # Both corrected facts refer to a single occurrence. Retired claims 1/2 are out of scope.
    ids = (4, 5)
    mentions = canonical(
        [dict(candidate=n, mention=1, paragraph=1, start=0, end=2, spelling="沈禾") for n in ids]
    )
    entries = [(person(n, "沈禾", category="事项"), 1, TASK) for n in ids]
    invalid = proposal(group(entries[:1]))
    if failure != "none":
        length = failure == "length"
        queue.append(("I02", "length" if length else invalid))
        with reopen() as (db, _, _, check):
            with pytest.raises(
                DispatchError, match="truncated" if length else "schema_error"
            ) as error:
                check.execute(step)
            assert check.pending() == (step,) and not queue
            with pytest.raises(ValueError, match="incomplete_verification"):
                db.read(lambda c: verify.results(c, book))
            if length:
                check.service.runtime.clock.seconds += 100
            else:
                assert error.value.diagnostic == "resolution_coverage"
    queue.append(("I02", invalid if failure == "twice" else proposal(group(entries))))
    with reopen() as (db, story, _, check):
        monkeypatch.setattr(resolve, "LAYOUT", 1)
        assert check.schedule() == (step,)
        assert story.gateway.prepare(check.job(step)).frozen.fingerprint == frozen
        if failure == "twice":
            with pytest.raises(DispatchError, match="schema_error"):
                check.execute(step)
            count = len(seen)
            with pytest.raises(DispatchError, match="extraction_rejected"):
                check.execute(step)
            assert check.pending() == (step,) and not queue and len(seen) == count
            assert story.gateway.committer.current().memory == 0
            return
        check.execute(step)
        key, message = seen[-1]
        assert key == RoundKey("I02") and mentions in message
        assert ("本轮独立重新核对" in message) == (failure == "once")
        assert "来源批内序号" in message and NEGATIVE not in message and THIRD not in message
        queue.append(("I03", report(*(line(1, n, TASK) for n in ids))))
        check.execute(*check.schedule())
        assert not check.schedule() and not queue
        result = db.read(lambda c: verify.results(c, book))
        assert result.publishable and set(result.approved) == {3, 4, 5}


@pytest.mark.parametrize("again", [False, True])
def test_case_D03_active_resolution_truncation_has_only_one_explicit_reread(chain, again):
    book, reopen, queue, seen = chain
    queue.append(("I02", "length"))
    with reopen() as (_, story, worker, _):
        assert worker.schedule() == (1,)
        with pytest.raises(DispatchError, match="truncated"):
            worker.execute(1)

    def expire(worker):
        worker.service.runtime.clock.seconds += 100
        worker.service.recover()

    with reopen() as (db, _, worker, _):
        expire(worker)
        queue.append(("I02", "length" if again else response()))
        if again:
            for _ in range(2):
                with pytest.raises(DispatchError, match="truncated"):
                    worker.execute(1, reread_length=True)
                expire(worker)
            assert worker.pending() == (1,)
        else:
            selected = worker.execute(1, reread_length=True)
            assert worker.execute(1) == selected
            assert db.read(lambda c: resolve.results(c, book)).proposals
        assert len([k for k, _ in seen if k.card == "I02"]) == 2 and not queue


def dense_batches(linked):
    # Eight independent errands followed by a chain whose endpoints must stay together.
    solo = "交信 寻医 赎马 取印 察水 清点 借车 购粮".split()
    route = [f"过第{i}关" for i in range(1, linked + 1)]
    quote = "沈禾须" + "、".join(solo) + "，再依次" + "、".join(route) + "。"

    def reply(batch):
        if batch == 2:
            return answer(2)
        items = []
        for i, action in enumerate(solo + route, 1):
            item = entry(i, 1, quote, "未来硬要求", action)
            if i > len(solo) + 1:
                item["关联事项"].append(
                    dict(
                        首项=str(i - 1),
                        次项=str(i),
                        关系="先于",
                        下界="未说明",
                        上界="未说明",
                        单位="未说明",
                        启用条件="未说明",
                    )
                )
            items.append(item)
        return dict(
            条目=items, 段落覆盖=[dict(段号=1, 条目序号=list(range(1, len(items) + 1)))], 待回查=[]
        )

    return FIRST.replace(TASK, quote), SECOND, reply


@pytest.fixture
def previous_target(monkeypatch):
    # Reconstruct only the historical grouping, without changing the frozen task packet.
    monkeypatch.setattr(resolve, "THINKING_PER_CLAIM", 1536)


@pytest.mark.parametrize("batches", [dense_batches(9)])
def test_case_D03_active_split_only_between_connected_components(chain, previous_target):
    book, reopen, queue, seen = chain
    with reopen() as (_, _, worker, _):
        assert worker.schedule() == (1, 2, 3)
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == (1, 2, 3)
        for part, ids in enumerate((range(1, 9), range(9, 18), range(18, 19)), 1):
            queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=list(ids))))
            worker.execute(part)
        result = db.read(lambda c: resolve.results(c, book))
        assert len(result.candidates) == 18 and len(result.conditions) == 8
        assert all(c.pending for c in result.conditions)
        assert not worker.pending() and not queue
        assert [k.card for k, _ in seen] == ["I01", "I01", "I02", "I02", "I02"]


@pytest.mark.parametrize("batches", [dense_batches(31)])
def test_case_D03_active_split_cannot_cut_oversized_connected_group(chain):
    from novel.prompts.compile import CompileError

    _, reopen, queue, seen = chain
    with reopen() as (_, _, worker, _):
        with pytest.raises(CompileError, match="split_required"):
            worker.schedule()
        assert not worker.pending() and not queue
        assert [k.card for k, _ in seen] == ["I01", "I01"]


@pytest.fixture
def frozen_resolution(chain, monkeypatch):
    # Replay the original packing rule, keeping the actual I02 model and wire unchanged.
    _, reopen, _, _ = chain
    with reopen() as (_, _, worker, _), monkeypatch.context() as old:
        old.setattr(resolve, "archived", lambda: True)
        assert worker.schedule() == (1,)
    return chain


@pytest.mark.parametrize("batches", [dense_batches(9)])
@pytest.mark.parametrize("truncated", [False, True])
def test_case_D03_active_subdivide_frozen_group_after_restart(
    frozen_resolution, truncated, previous_target
):
    book, reopen, queue, seen = frozen_resolution
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == (1,)
        original = db.read(lambda c: extract.results(c, book))
        if truncated:
            for reread in (False, True):
                queue.append(("I02", "length"))
                with pytest.raises(DispatchError, match="truncated"):
                    worker.execute(1, reread_length=reread)
                worker.service.runtime.clock.seconds += 100
                worker.service.recover()
                if not reread:
                    with pytest.raises((ValueError, DispatchError)):
                        worker.subdivide(1)
                    assert worker.pending() == (1,)
    calls = 2 if truncated else 0
    with reopen() as (db, _, worker, _):
        assert worker.subdivide(1) == (2, 3, 4)
        assert worker.pending() == (2, 3, 4)
        with pytest.raises(ValueError):
            worker.execute(1)
        with pytest.raises(ValueError):
            worker.subdivide(2)
        assert [k.card for k, _ in seen] == ["I01", "I01"] + ["I02"] * calls
        queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=list(range(1, 9)))))
        first = worker.execute(2)
        with pytest.raises(ValueError, match="incomplete_resolution"):
            db.read(lambda c: resolve.results(c, book))
    with reopen() as (db, _, worker, _):
        assert worker.subdivide(1) == (2, 3, 4)
        assert worker.schedule() == (3, 4) and worker.execute(2) == first
        queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=list(range(9, 18)))))
        second = worker.execute(3)
        queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=[18])))
        third = worker.execute(4)
        with pytest.raises(ValueError, match="incomplete_resolution"):
            db.read(lambda c: resolve.results(c, book))
    with reopen() as (db, _, worker, _):
        assert not worker.schedule() and not worker.pending()
        assert worker.subdivide(1) == (2, 3, 4)
        result = db.read(lambda c: resolve.results(c, book))
        assert result.receipts == (first, second, third)
        assert result.candidates == dict(enumerate((v for b in original for v in b.candidates), 1))
        assert len(result.conditions) == 8 and len(result.proposals) == 3
        assert db.read(lambda c: extract.results(c, book)) == original
        assert [k.card for k, _ in seen] == ["I01", "I01"] + ["I02"] * (calls + 3)
        assert not queue


@pytest.mark.parametrize("batches", [dense_batches(9)])
@pytest.mark.parametrize("unknown", [False, True])
def test_case_D03_active_subdivide_cannot_replace_unknown_or_selected(frozen_resolution, unknown):
    book, reopen, queue, seen = frozen_resolution
    with reopen() as (_, _, worker, _):
        if unknown:
            queue.append(("I02", "unknown"))
            with pytest.raises(ConnectionError, match="unknown"):
                worker.execute(1)
            worker.service.runtime.clock.seconds += 3600
            worker.service.recover()
        else:
            queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=list(range(1, 19)))))
            chosen = worker.execute(1)
    with reopen() as (db, story, worker, _):
        ledger = story.gateway.billing(worker.schema.key, worker.profile)[0].ledger
        before = ledger.balance(book)
        with pytest.raises((ValueError, DispatchError)):
            worker.subdivide(1)
        assert ledger.balance(book) == before
        if unknown:
            assert before.held > 0 and worker.pending() == (1,)
        else:
            assert not worker.pending()
            assert db.read(lambda c: resolve.results(c, book)).receipts == (chosen,)
        assert [k.card for k, _ in seen] == ["I01", "I01", "I02"] and not queue


@pytest.mark.parametrize("upgrade", [False, True, "incomplete", "length"])
def test_case_D03_active_road_repartition_and_bounded_handoff(
    commission, monkeypatch, active_evidence, upgrade
):
    from ops import story_serial as serial

    cfg, rt, _ = commission
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    lines = serial.road.ROAD.text().splitlines()
    seen = []
    calls = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
            seen.append(job.schema.key.card)
            if job.schema.key.card == "I02":
                from dataclasses import replace

                req, block = job.request, job.blocks[0]
                assert self.authority.lookup(req, block, job.receiver, "summary")
                for wrong in (
                    replace(req, parent=1),
                    replace(req, parent=999),
                    replace(req, task_id=999),
                ):
                    assert not self.authority.lookup(wrong, block, job.receiver, "summary")
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            loc = envelope["locator"]
            card = loc["card"]
            calls.append(fingerprint)
            if envelope["context"]["purpose"] == "probe":
                value = (
                    {"条目": [ALLOW]}
                    if card == "W01"
                    else {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
                )
            elif card == "I01":
                n = loc["step"]
                quote = lines[n - 1].partition("。")[0] + "。"
                row = entry(1, n, quote, "设定", quote)
                row["原称与内容"]["原称"] = "未说明"
                value = dict(条目=[row], 段落覆盖=[dict(段号=n, 条目序号=[1])], 待回查=[])
            else:
                assert card == "I02" and loc["parent"] != 1
                ids = {3: [9, 10], 4: [1, 2, 3], 5: [4, 5, 6], 6: [7, 8], 7: [1, 2, 3]}[loc["step"]]
                value = dict(关联=[], 未定项=[], 未处理编号=list(ids))
                ordinal = seen.count("I02")
                if upgrade and (ordinal == 4 or (ordinal == 3 and upgrade == "length")):
                    from tests.test_commission_extract import meter as measured

                    budget = json.loads(envelope["body"])["max_tokens"]
                    frame = event(FLASH, "", "length", stream=False, usage=measured(399, budget))
                    return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)
                if upgrade and ordinal in (2, 3):
                    value.pop("未定项")
                if upgrade and ordinal == 5:
                    value["未处理编号"] = (
                        [4, 5] if upgrade in ("incomplete", "length") else [4, 5, 6]
                    )
            frame = event(FLASH, encode(value).decode(), "stop", stream=False, usage=METER)
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    with catalog_database(cfg) as cat:
        meter = Accounting(Ledger(cat, rt), policies)

        def run(through="I02", **opts):
            return serial.run(cfg, meter, replay=Tape(), single=True, through=through, **opts)

        assert run("I01", send=True)["stage"] == "D02"
        count = len(calls)
        if upgrade:
            monkeypatch.setattr(resolve, "LAYOUT", 1)
        with monkeypatch.context() as old:
            old.setattr(resolve, "archived", lambda: True)
            assert run()["remaining"] == (1,)
        with pytest.raises(PermissionError):
            run(send=True, subdivide=1)
        with monkeypatch.context() as old:
            old.setattr(resolve, "THINKING_PER_CLAIM", 1536)
            assert run(subdivide=1)["remaining"] == (2, 3)
        assert run(subdivide=1)["remaining"] == (2, 3)
        assert run(subdivide=2)["remaining"] == (3, 4, 5, 6)
        waiting = run("D06")
        assert waiting["stage"] == "D03_pending" and waiting["remaining"] == (3, 4, 5, 6)
        assert "reread_exhausted" not in waiting
        assert len(calls) == count
        assert run(send=True, limit=1)["remaining"] == (4, 5, 6)
        assert seen == ["I01"] * 10 + ["I02"]
        if upgrade:
            for retry in (None, 4):
                reason = "truncated" if retry and upgrade == "length" else "schema_error"
                with pytest.raises(DispatchError, match=reason):
                    run(send=True, limit=1, reread_resolution=retry)
            if upgrade == "length":
                rt.clock.seconds += 100
                assert run("D06")["reread_exhausted"] == (4,)
            monkeypatch.setattr(resolve, "LAYOUT", 2)
            prior = len(calls)
            for bad in (3, 4, 99):
                with pytest.raises(PermissionError):
                    run(send=True, limit=1, only=bad)
            assert len(calls) == prior
            with pytest.raises(DispatchError, match="truncated"):
                run(send=True, limit=1, only=5)
            rt.clock.seconds += 100
            with pytest.raises(PermissionError, match="already_dispatched"):
                run(send=True, limit=1, only=5)
            if upgrade in ("incomplete", "length"):
                from ops.story_gateway import Story

                with pytest.raises(DispatchError, match="schema_error") as error:
                    run(send=True, limit=1, reread_length=5)
                assert error.value.diagnostic == "resolution_coverage"
                rt.clock.seconds += 100
                prior = len(calls)

                # A confirmed rejection or length stop can end the only reread.
                # Neither warrants a fresh capability probe, even if it has expired.
                def no_probe(*args, **kwargs):
                    pytest.fail("unexpected_probe")

                with monkeypatch.context() as blocked:
                    blocked.setattr(Story, "probe", no_probe)
                    for flags in ({}, {"reread_resolution": 4}, {"reread_length": 5}):
                        with pytest.raises(PermissionError, match="reread_exhausted"):
                            run(send=True, limit=1, **flags)
                    # The D06 shortcut uses the same pending I02 leaves.
                    with pytest.raises(PermissionError, match="reread_exhausted"):
                        run("D06", send=True)
                    waiting = run("D06")
                    assert waiting["stage"] == "D03_pending"
                    assert waiting["remaining"] == (4, 5, 6)
                    assert waiting["reread_exhausted"] == (4, 5)
                status = run()
                assert status["remaining"] == (4, 5, 6)
                assert status["reread_exhausted"] == (4, 5)
                assert len(calls) == prior
                # Unsent independent work may proceed when explicitly selected.
                status = run(send=True, limit=1, only=6)
                assert status["stage"] == "D03_pending" and status["remaining"] == status[
                    "reread_exhausted"
                ] == (4, 5)
                assert seen == ["I01"] * 10 + ["I02"] * 6
                return
            assert run(send=True, limit=1, reread_length=5)["remaining"] == (4, 6)
            prior = len(calls)
            with pytest.raises(PermissionError):
                run(send=True, recompose=4)
            assert run(recompose=4)["remaining"] == (7, 6)
            assert len(calls) == prior
            assert run(send=True, limit=1)["remaining"] == (6,)
        assert run(send=True)["stage"] == "D03"
        assert run(send=True)["remaining"] == ()
        assert seen == ["I01"] * 10 + ["I02"] * (7 if upgrade else 4)
        before = len(calls)
        checkpoint = run("D06")
        assert checkpoint["stage"] == "D03" and checkpoint["remaining"] == ()
        assert checkpoint["candidates"] and checkpoint["receipts"] == 4
        assert len(calls) == before


@pytest.mark.parametrize("still_bad", [False, True])
def test_case_D03_active_semantic_reread_only_after_rejection(chain, still_bad):
    book, reopen, queue, seen = chain
    data = response()
    data["关联"][0]["段号与引句"][1]["引句"] = "错误指认。"
    with reopen() as (db, story, worker, _):
        assert worker.schedule() == (1,)
        with pytest.raises(DispatchError, match="reread_source"):
            worker.execute(1, reread_resolution=True)
        queue.append(("I02", data))
        with pytest.raises(DispatchError, match="schema_error"):
            worker.execute(1)
        assert not queue
    with reopen() as (db, story, worker, _):
        queue.append(("I02", data if still_bad else response()))
        if still_bad:
            with pytest.raises(DispatchError, match="schema_error"):
                worker.execute(1, reread_resolution=True)
            with pytest.raises(DispatchError, match="extraction_rejected|reread_source"):
                worker.execute(1, reread_resolution=True)
            assert worker.pending() == (1,)
        else:
            chosen = worker.execute(1, reread_resolution=True)
            assert worker.execute(1) == chosen and db.read(
                lambda c: resolve.results(c, book)
            ).receipts == (chosen,)
        assert not queue and len([k for k, _ in seen if k.card == "I02"]) == 2
        assert "独立重新核对" in seen[-1][1] and "错误指认" not in seen[-1][1]


@pytest.mark.parametrize("batches", [dense_batches(9)])
def test_case_D03_active_resolution_three_claim_target_preserves_indivisible_chains(chain):
    book, reopen, queue, _ = chain
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == (1, 2, 3, 4, 5)
        for part, ids in enumerate(([1, 2, 3], [4, 5, 6], [7, 8], list(range(9, 18)), [18]), 1):
            queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=ids)))
            worker.execute(part)
        assert len(db.read(lambda c: resolve.results(c, book)).candidates) == 18


@pytest.mark.parametrize("batches", [dense_batches(9)])
@pytest.mark.parametrize("length", [False, True])
def test_case_D03_active_subdivide_second_level_after_semantic_reread(
    frozen_resolution, monkeypatch, length
):
    book, reopen, queue, seen = frozen_resolution
    bad = dict(关联=[], 未定项=[], 未处理编号=[999])
    with reopen() as (_, _, worker, _), monkeypatch.context() as old:
        old.setattr(resolve, "THINKING_PER_CLAIM", 1536)
        assert worker.subdivide(1) == (2, 3, 4)
        queue.append(("I02", bad))
        with pytest.raises(DispatchError, match="schema_error"):
            worker.execute(2)
    with reopen() as (_, _, worker, _):
        with pytest.raises((DispatchError, ValueError)):
            worker.subdivide(2)
        queue.append(("I02", "length" if length else bad))
        with pytest.raises(DispatchError, match="truncated" if length else "schema_error"):
            worker.execute(2, reread_resolution=True)
        worker.service.runtime.clock.seconds += 100
        worker.service.recover()
    with reopen() as (db, story, worker, _):
        assert not queue and [k.card for k, _ in seen] == ["I01", "I01", "I02", "I02"]
        ledger = story.gateway.billing(worker.schema.key, worker.profile)[0].ledger
        before = ledger.balance(book)
        if not length:
            with pytest.raises(DispatchError, match="reread_source"):
                worker.subdivide(2)
            assert worker.pending() == (2, 3, 4) and ledger.balance(book) == before
            return
        assert worker.subdivide(2) == (5, 6, 7)
        assert worker.subdivide(2) == (5, 6, 7)
        assert worker.subdivide(1) == (2, 3, 4)
        assert ledger.balance(book) == before
        with pytest.raises(ValueError, match="nested_subdivision"):
            worker.subdivide(5)
        with pytest.raises(ValueError, match="unsplittable_batch"):
            worker.subdivide(3)
        assert worker.pending() == (3, 4, 5, 6, 7)
        selected = []
        for part, ids in enumerate((list(range(9, 18)), [18], [1, 2, 3], [4, 5, 6], [7, 8]), 3):
            queue.append(("I02", dict(关联=[], 未定项=[], 未处理编号=ids)))
            selected.append(worker.execute(part))
        with pytest.raises(ValueError, match="incomplete_resolution"):
            db.read(lambda c: resolve.results(c, book))
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == () and not queue
        result = db.read(lambda c: resolve.results(c, book))
        assert result.receipts == tuple(selected) and len(result.candidates) == 18
        assert len([k for k, _ in seen if k.card == "I02"]) == 7


@pytest.mark.parametrize("rejected", [False, True])
@pytest.mark.parametrize("layout", [1, 5])
def test_case_D03_active_recompose_preserves_evidence_and_both_receipts(chain, rejected, layout):
    book, reopen, queue, seen = chain
    with reopen() as (_, _, worker, _):
        worker.layout = layout
        assert worker.schedule() == (1,)
        if rejected:
            for reread in (False, True):
                queue.append(("I02", {"关联": [], "未定项": []}))
                with pytest.raises(DispatchError, match="schema_error"):
                    worker.execute(1, reread_resolution=reread)
    with reopen() as (db, story, worker, _):
        ledger = story.gateway.billing(worker.schema.key, worker.profile)[0].ledger
        before = ledger.balance(book)
        n = len(seen)
        old = worker._load(1)[0].request
        assert worker.subdivide(1, recompose=True) == (2,)
        assert worker.subdivide(1, recompose=True) == (2,)
        assert worker._load(2)[0].request.payload["aliases"] == old.payload["aliases"]
        assert len(seen) == n and ledger.balance(book) == before
        with pytest.raises(ValueError, match="wrong_layout"):
            worker.subdivide(2, recompose=True)
        assert worker.pending() == (2,)
        queue.append(("I02", response()))
        ref = worker.execute(2)
        assert "虚构单项" in seen[-1][1] and "来源批内序号" in seen[-1][1]
        assert ("先区分事项和身份" in seen[-1][1]) == (layout == 5)
    with reopen() as (db, _, worker, _):
        assert not worker.schedule()
        assert db.read(lambda c: resolve.results(c, book)).receipts == (ref,)
        assert not queue and len(seen) == n + 1
        assert db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM task_calls WHERE book_id=? AND task_id=?", (book, old.task_id)
            ).fetchone()[0]
        ) == (2 if rejected else 0)


@pytest.mark.parametrize("truncated", [True, False])
def test_case_D03_active_separate_unproved_names_after_replacement(chain, truncated):
    from tests.test_commission_resolve import group, person, proposal

    book, reopen, queue, seen = chain
    same = [(person(n, "沈禾"), 1, TASK) for n in (1, 2)]
    other = [(person(3, "沈禾"), 2, NEGATIVE)]
    with reopen() as (_, _, worker, _):
        worker.layout = 5
        assert worker.schedule() == (1,)
    with reopen() as (_, _, worker, _):
        assert worker.subdivide(1, recompose=True) == (2,)
        for reread in (False, True):
            if truncated and not reread:
                queue.append(("I02", "length"))
                with pytest.raises(DispatchError, match="truncated"):
                    worker.execute(2)
                worker.service.runtime.clock.seconds += 100
                worker.service.recover()
            else:
                queue.append(("I02", proposal(group(same + other, "归为同一对象"))))
                with pytest.raises(DispatchError, match="schema_error") as err:
                    worker.execute(
                        2,
                        reread_resolution=reread and not truncated,
                        reread_length=reread and truncated,
                    )
                assert err.value.diagnostic == "resolution_merge"
            if not reread:
                with pytest.raises(DispatchError, match="reread_source"):
                    worker.subdivide(2)
    with reopen() as (db, story, worker, _):
        ledger = story.gateway.billing(worker.schema.key, worker.profile)[0].ledger
        before = ledger.balance(book)
        assert worker.subdivide(2) == worker.subdivide(2) == (3, 4)
        assert ledger.balance(book) == before
        assert worker._load(3)[0].request.payload["aliases"] == (1, 2)
        queue.append(("I02", proposal(group(same, "归为同一对象"))))
        first = worker.execute(3)
        with pytest.raises(ValueError, match="incomplete_resolution"):
            db.read(lambda c: resolve.results(c, book))
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == (4,)
        queue.append(("I02", proposal(group(other))))
        second = worker.execute(4)
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == ()
        final = db.read(lambda c: resolve.results(c, book))
        assert final.receipts == (first, second) and set(final.candidates) == {1, 2, 3}
        assert len([k for k, _ in seen if k.card == "I02"]) == 4
        assert not queue


@pytest.mark.parametrize("host", ["I03", "I04"])
def test_case_D04_active_read_window_excludes_blank_edges(commission, tmp_path, host):
    from dataclasses import replace

    from novel.core.material import RecordRef, Request
    from novel.gateway.tools import Broker, Inquiry, Passage
    from novel.prompts.compile import Block
    from novel.workflow import graph
    from ops import story_baseline as road
    from ops.story_intake import Originals

    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_bytes(
        ("书名\r\n\r\n" + TASK + "\n" + NEGATIVE + "\n\n附记。").encode()
    )
    book = submit(target_chars=90000)["book_id"]
    with book_database(cfg, book) as db:
        svc = LeaseService(db, rt)
        store = book_store(cfg, book)
        rows, head = db.read(lambda c: (extract.read(c, book, store), graph.head(c, book)))
        source = Originals({v.version.text.source: v.version for v in rows.values()}, len(rows))
        pin = "a" * 64
        _, access = road._rights(svc, store, source, pin, head)
        broker = Broker(svc, store, access)
        with pytest.raises(ValueError, match="no_read_anchor"):
            rows[2].read_window()
        for n, bounds in ((1, (1, 1)), (3, (3, 4)), (4, (3, 4)), (6, (6, 6)), (7, (1, 1))):
            obj = rows[n]
            window = obj.read_window()
            assert (window.first, window.last) == bounds
            req = Request(book, "intake", 9, "verify_read_1", head, {"paragraphs": [n]}, parent=1)
            q = Inquiry(
                req,
                host,
                replace(road.RECEIVER, role="B03"),
                "summary",
                "委托",
                0,
                0,
                Block("任务", "核对委托。", RecordRef(book, "委托", 1, 1)),
                (Passage(obj.citation, window),),
                ("回读原段",),
                True,
            )
            assert broker._pins(q) == (pin,)
            if n == 3:
                with pytest.raises(PermissionError, match="read_permission"):
                    broker._pins(
                        replace(q, materials=(Passage(obj.citation, replace(window, first=2)),))
                    )


def test_case_D03_active_layout_example_is_not_contradictory():
    from types import SimpleNamespace as S

    from novel.book.resolve.materials import _SINGLE
    from novel.book.resolve.protocol import Proposal, assess

    item = S(
        原称与内容=S(原称="云栈", 说者="未说明"),
        段号与原句=[S(段号=81, 原句="云栈建在山腰。")],
        关联事项=[],
    )
    assert assess(Proposal.model_validate(_SINGLE), {901: S(item=item)}) == ()


def _two_conditions(batch):
    data = answer(batch)
    if batch == 1:
        # Two distinct predicates refer to one named actor. Keep their order and deadline.
        for row in data["条目"]:
            row["段号与原句"][0]["原句"] = _PAIR
        owner = next(v for v in data["条目"] if v["局部序号"] == 1)
        owner["关联事项"] = [
            dict(
                首项="1",
                次项="2",
                关系="先于",
                下界="未说明",
                上界="未说明",
                单位="未说明",
                启用条件="未说明",
            ),
            dict(
                首项="1",
                次项="未说明",
                关系="取值",
                下界="无界",
                上界="2",
                单位="章",
                启用条件="未说明",
            ),
        ]
    return data


_PAIR = "沈禾须最迟在第二章交出账簿，随后取回签条。"


@pytest.mark.parametrize("batches", [(FIRST.replace(TASK, _PAIR), SECOND, _two_conditions)])
@pytest.mark.parametrize("wrong", [False, True])
def test_case_D03_active_identity_and_two_conditions_survive_restart(chain, wrong):
    from tests.test_commission_resolve import group, person, proposal

    book, reopen, queue, seen = chain
    pair = [(person(n, "沈禾"), 1, _PAIR) for n in (1, 2)]
    edges = [
        dict(来源候选号=1, 事项序号=1, 首项="1", 次项="2", 关系="先于", 时间锚="叙述章位"),
        dict(来源候选号=1, 事项序号=2, 首项="1", 次项="未说明", 关系="取值", 时间锚="叙述章位"),
    ]
    data = proposal(
        group(pair, "归为同一对象"),
        group(pair, "关联两项要求", relations=edges[:1]),
        group(pair[:1], "关联两项要求", relations=edges[1:]),
        group([(person(3, "沈禾", category="事项"), 2, NEGATIVE)]),
    )
    if wrong:
        data["关联"].pop(2)
    with reopen() as (_, _, worker, _):
        assert worker.schedule() == (1,)
    queue.append(("I02", data))
    with reopen() as (db, story, worker, _):
        if wrong:
            with pytest.raises(DispatchError) as error:
                worker.execute(1)
            assert error.value.diagnostic == "resolution_missing_edge"
            assert worker.pending() == (1,)
            return
        chosen = worker.execute(1)
        message = seen[-1][1]
        assert '"首项可选":[1]' in message and '"次项可选":[2]' in message
        assert "合并身份仍逐条保留不同事实" in message
        assert "只有这类组关系非空" in message and "没有选项或证据不足填未说明" in message
        assert story.gateway.committer.current().memory == 0
    with reopen() as (db, _, worker, _):
        assert worker.schedule() == () and worker.execute(1) == chosen and not queue
        result = db.read(lambda c: resolve.results(c, book))
        assert [(c.owner, c.position, c.lhs, c.rhs, c.high) for c in result.conditions] == [
            (1, 1, 1, 2, None),
            (1, 2, 1, None, 2),
        ]
        assert result.proposals[0].关联[0].保留对象 == [1]
        assert [result.candidates[n].item.原称与内容.动作 for n in (1, 2)] == [
            "交出账簿",
            "取回签条",
        ]


_TRIPLET = "罗峥先送到了，拿到真回执却当着杜柳的面撕了它。"
_STEPS = ("送到", "拿到", "撕了")


def _triplet(batch):
    if batch == 2:
        return answer(2)
    rows = [entry(i, 1, _TRIPLET, "前史", act) for i, act in enumerate(_STEPS, 1)]
    for item in rows:
        item["原称与内容"].update(原称="罗峥", 性质="叙述")
    return dict(条目=rows, 段落覆盖=[dict(段号=1, 条目序号=[1, 2, 3])], 待回查=[])


@pytest.mark.parametrize("batches", [(FIRST.replace(TASK, _TRIPLET), SECOND, _triplet)])
def test_case_D03_active_triplet_preserves_adjacent_evidence_after_restart(chain, monkeypatch):
    """An offline reconstruction of three predicates. No imported reply or live receipt."""
    from tests.test_commission_resolve import group, person, proposal

    book, reopen, queue, seen = chain
    with reopen() as (_, _, worker, _):
        assert worker.schedule() == (1, 2)
        assert worker._load(1)[0].request.payload["aliases"] == (4,)
        assert worker._load(2)[0].request.payload["aliases"] == (1, 2, 3)
        frozen = worker._load(2)[1]
    monkeypatch.setattr(resolve, "LAYOUT", 2)
    rows = [(person(i, "罗峥"), 1, _TRIPLET) for i in (1, 2, 3)]
    queue.extend(
        [
            ("I02", proposal(group([(person(4, "沈禾", category="事项"), 2, NEGATIVE)]))),
            ("I02", proposal(group(rows, "归为同一对象"))),
        ]
    )
    with reopen() as (_, story, worker, _):
        job, expected, _ = worker._load(2)
        assert story.gateway.prepare(job).frozen.fingerprint == expected == frozen
        worker.execute(1)
        assert "合并身份仍逐条保留不同事实" in seen[-1][1]
        assert worker.pending() == (2,)
        worker.execute(2)
    with reopen() as (db, story, worker, _):
        assert worker.schedule() == () and not queue
        result = db.read(lambda c: resolve.results(c, book))
        assert tuple(result.candidates[i].item.原称与内容.动作 for i in (1, 2, 3)) == _STEPS
        assert result.proposals[1].关联[0].候选号 == [1, 2, 3]
        assert len({v.mention for v in result.mentions if v.candidate <= 3}) == 1
        assert story.gateway.committer.current().memory == 0
