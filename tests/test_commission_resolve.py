"""I02 associations. Only self-authored receipts and the offline replay port."""

import json
from copy import deepcopy

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from tests.test_commission_extract import (
    GRANT,
    NEGATIVE,
    TASK,
    WHO,
    connect,
    digest,
    encode,
    entry,
    meter,
    verify_flash,
)
from tests.test_commission_extract import source as source
from tests.transport import Replay

pytestmark = pytest.mark.offline
TARGET = Receiver("I02", "deepseek", "cn", 0, False, False)


@pytest.fixture
def api():
    from novel.book import resolve

    return resolve


def person(i, name, role="未说明", category="人物"):
    return dict(
        候选号=i,
        原称=name,
        类别=category,
        说者="未说明",
        听者="未说明",
        场合="未说明",
        任期="未说明",
        身份=role,
        互斥候选=[],
    )


def group(entries, decision="保持不同", *, relations=None, revision=None):
    ids = [p[0]["候选号"] for p in entries]
    keep = {"归为同一对象": ids[:1], "明确修订": ids[:1], "暂待辨认": []}.get(decision, ids)
    return dict(
        候选号=ids,
        决定=decision,
        保留对象=keep,
        原称=[p[0] for p in entries],
        适用范围="原委托",
        段号与引句=[dict(候选号=p["候选号"], 段号=n, 引句=t) for p, n, t in entries],
        关系=relations or [],
        新旧编号=revision or [],
    )


def proposal(*items):
    return dict(关联=list(items), 未定项=[], 未处理编号=[])


def sample(records, actions=None):
    from novel.book.extract.protocol import Item
    from novel.book.extract.results import Candidate

    result = {}
    for i, (p, n, text) in enumerate(records, 1):
        raw = entry(i, n, text, "设定", actions[i - 1] if actions else "值守")
        raw["原称与内容"]["原称"] = p["原称"]
        result[i] = Candidate(1, Item.model_validate(raw), ())
    return result


def test_case_D03_mentions_must_not_imply_identity(api):
    records = [
        (person(1, "守门人", "前任"), 1, "前任守门人辞任。"),
        (person(2, "守门人", "继任"), 2, "继任守门人到任。"),
        (person(3, "沈禾"), 3, "沈禾又名阿禾。"),
        (person(4, "阿禾"), 4, "阿禾替邻居代班。"),
        (person(5, "账册", "原件", "物件"), 5, "账册原件由他保管。"),
        (person(6, "账册", "复制品", "物件"), 6, "账册复制品留在库房。"),
    ]
    candidates = sample(records)
    answer = proposal(group(records[:2]), group(records[2:4], "归为同一对象"), group(records[4:]))

    def validate(raw):
        return api.verify(api.Proposal.model_validate(raw), candidates)

    assert validate(answer) == ()
    for index in (0, 2):
        wrong = deepcopy(answer)
        wrong["关联"][index]["决定"] = "归为同一对象"
        wrong["关联"][index]["保留对象"] = wrong["关联"][index]["候选号"][:1]
        assert validate(wrong) is None
    for bad in ("conflict", "quote", "lost", "group", "unwitnessed"):
        wrong = deepcopy(answer)
        pair = wrong["关联"][1]
        if bad == "conflict":
            pair["原称"][0]["互斥候选"] = [4]
        if bad == "quote":
            pair["段号与引句"][0]["段号"] = 4
        if bad == "lost":
            pair["段号与引句"].pop()
        if bad == "group":
            wrong["关联"].pop()
        if bad == "unwitnessed":
            test = deepcopy(records)
            test[2] = (records[2][0], 3, "沈禾在阿禾旁边。")
            pair["段号与引句"][0]["引句"] = test[2][2]
            assert api.verify(api.Proposal.model_validate(wrong), sample(test)) is None
            continue
        assert validate(wrong) is None


def test_case_D03_must_preserve_unknown_and_explicit_revisions(api):
    records = [
        (person(1, "沈禾"), 1, "沈禾交账。"),
        (person(2, "沈禾"), 2, "沈禾的交账要求改为查账。"),
    ]
    candidates = sample(records, ["交账", "查账"])
    revised = proposal(group(records[::-1], "明确修订", revision=[2, 1]))
    assert api.verify(api.Proposal.model_validate(revised), candidates) == ()
    unrelated = [records[0], (person(2, "沈禾"), 2, "沈禾的登岸改为离岸。")]
    wrong = proposal(group(unrelated[::-1], "明确修订", revision=[2, 1]))
    assert (
        api.verify(api.Proposal.model_validate(wrong), sample(unrelated, ["交账", "离岸"])) is None
    )
    revised["关联"][0]["新旧编号"] = [1, 2]
    revised["关联"][0]["保留对象"] = [1]
    assert api.verify(api.Proposal.model_validate(revised), candidates) is None
    pending = proposal(group(records[:1], "暂待辨认"))
    pending["未处理编号"] = [2]
    assert api.verify(api.Proposal.model_validate(pending), candidates) is None
    pending["未定项"] = [
        dict(候选号=1, 可能读法=["同人", "同名"], 可能所指=[2], 缺证="任期", 影响="不能归并")
    ]
    assert api.verify(api.Proposal.model_validate(pending), candidates) == ()
    unknown = deepcopy(pending)
    unknown["未定项"][0]["可能所指"] = [99]
    assert api.verify(api.Proposal.model_validate(unknown), candidates) is None
    pending["未处理编号"] = [1, 2]
    assert api.verify(api.Proposal.model_validate(pending), candidates) is None


def test_case_D03_cross_attachment_direction_and_unbounded_vs_unread(api):
    from novel.book.extract.protocol import Relation
    from novel.book.extract.results import Candidate

    records = [
        (person(1, "交账", category="事项"), 1, "交账在第八章。"),
        (person(2, "催款", category="事项"), 2, "催款至少早于交账一章。"),
    ]
    candidates = sample(records)
    raw = dict(
        首项="交账", 次项="催款", 关系="差值", 下界="1", 上界="无界", 单位="章", 启用条件="欠款未清"
    )

    def set_rule(fields):
        item = candidates[2].item.model_copy(update={"关联事项": [Relation.model_validate(fields)]})
        candidates[2] = Candidate(2, item, ())

    set_rule(raw)
    link = dict(来源候选号=2, 事项序号=1, 首项="1", 次项="2", 关系="差值", 时间锚="叙述章位")
    answer = proposal(group(records, "关联两项要求", relations=[link]))

    def verify():
        return api.verify(api.Proposal.model_validate(answer), candidates)

    (rule,) = verify()
    assert (rule.owner, rule.lhs, rule.rhs, rule.low, rule.high, rule.high_state) == (
        2,
        1,
        2,
        1,
        None,
        "无界",
    )
    assert rule.activation == "欠款未清" and rule.unit == "章"
    link.update(首项="2", 次项="1")
    assert verify() is None
    link.update(首项="1", 次项="2")
    set_rule(raw | {"下界": "未说明"})
    (rule,) = verify()
    assert rule.low is None and rule.low_state == "待查" and rule.pending
    set_rule(raw | {"关系": "先于", "下界": "未说明", "上界": "未说明"})
    link.update(关系="先于")
    (rule,) = verify()
    assert rule.allow_same_chapter and rule.low is None
    link.update(时间锚="未说明")
    assert verify()[0].pending


def d02(api, source):
    from novel.book import extract

    _, service, store, _ = source
    replay, gw = connect(extract, source)
    worker = extract.Extraction(gw, store, WHO)
    for n in worker.schedule():
        worker.execute(n)
    replay.finish()
    return service, store


def response():
    return proposal(
        group(
            [
                (person(1, "沈禾", category="事项"), 1, TASK),
                (person(2, "沈禾", category="事项"), 1, TASK),
                (person(3, "沈禾", category="事项"), 2, NEGATIVE),
            ]
        )
    )


def make_gateway(api, source, data, service, store):
    cfg = source[0]
    authority = Authority(lambda *_: GRANT)
    # Freeze before any transport. Audit the actual bytes and attach a fixed, independent answer.
    from novel.book import extract
    from novel.book.resolve.materials import pack, read
    from novel.core.material import Request, Versions
    from novel.gateway.dispatch import Job
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey

    _, gw = connect(extract, source)
    inputs = service.db.read(lambda c: read(c, service.book, store))
    ids = (1, 2, 3, 4) if len(inputs.candidates) == 4 else (1, 2, 3)
    req = Request(
        service.book,
        "intake",
        4,
        "I02_4",
        Versions(service.book, "intake1", 1, 0, 0, 0, 1, 0, 0),
        {"part": 1, "aliases": ids, "sources": inputs.sources},
        parent=1,
    )
    schema = ReplySchema(RoundKey("I02"), api.Proposal)
    job = Job(req, schema, pack(service.book, inputs, ids), TARGET, "summary", "委托", 0, 0, step=1)
    original = gw.prepare(job).frozen
    expected = original.fingerprint
    request = json.loads(original.data)
    body = verify_flash(request, 8000)
    assert body["model"] == "deepseek-flash" and body["response_format"] == {"type": "json_object"}
    user = body["messages"][1]["content"]
    assert TASK in user and NEGATIVE in user and "候选号" in user
    assert not request["context"]["tools"]
    frame = dict(
        model="deepseek-flash",
        id="resolution",
        usage=meter(111, 72),
        choices=[
            dict(
                index=0,
                message=dict(role="assistant", content=encode(data).decode()),
                finish_reason="stop",
            )
        ],
    )
    event = dict(
        name="归并",
        request=request,
        sha256=expected,
        frames=[encode(frame).decode()],
        bindings={},
        after=[],
        output_marks=[],
        fault=None,
        evidence=False,
    )
    context = request["context"]
    deps = dict(
        rules="D03",
        models=body["model"],
        materials=digest(encode(context["materials"])),
        protocol=context["contract"],
        prompts=context["template"],
    )
    raw = encode(
        dict(
            schema=1,
            case="D03",
            reviewed=True,
            dependencies=deps,
            initial="intake1",
            assertions=["claims", "mentions"],
            events=[event],
        )
    )
    replay = Replay(service.runtime, raw, digest(raw), dependencies=deps)
    client = replay_gateway(cfg, service, authority, replay=replay)
    assert api.Resolution(client, store, TARGET).schedule() == (1,)
    return replay, client


def test_case_D03_frozen_handoff_recovery_and_no_promotion(api, source):
    service, store = d02(api, source)
    replay, gw = make_gateway(api, source, response(), service, store)
    worker = api.Resolution(gw, store, TARGET)
    first = worker.execute(1)
    assert api.Resolution(gw, store, TARGET).execute(1) == first
    assert worker.schedule() == () and len(replay.receipts()) == 1
    replay.finish()
    out = service.db.read(lambda c: api.results(c, service.book))
    assert [(i.batch, i.local_no) for i in out.candidates.values()] == [(1, 1), (1, 2), (2, 1)]
    assert out.proposals[0].关联[0].保留对象 == [1, 2, 3]
    assert {(m.candidate, m.mention, m.paragraph, m.start, m.end) for m in out.mentions} == {
        (1, 1, 1, 0, 2),
        (2, 1, 1, 0, 2),
    }
    assert gw.committer.current().memory == 0
    assert service.recover().tasks[0].action == "execute"


def test_case_D03_wrong_citation_blocks_and_no_partial_results(api, source):
    service, store = d02(api, source)
    bad = response()
    bad["关联"][0]["段号与引句"][1]["引句"] = "交账。"
    replay, gw = make_gateway(api, source, bad, service, store)
    worker = api.Resolution(gw, store, TARGET)
    with pytest.raises(DispatchError, match="schema_error"):
        worker.execute(1)
    assert len(replay.receipts()) == 1 and worker.pending() == (1,)
    with pytest.raises(ValueError, match="incomplete_resolution"):
        service.db.read(lambda c: api.results(c, service.book))
    replay.finish()


def test_case_D03_attachment_and_both_endpoints_survive_restart(api, source, tmp_path, monkeypatch):
    from novel.bootstrap import intake
    from novel.bootstrap.database import book_database
    from novel.bootstrap.material import book_store
    from novel.core.runtime import Phase
    from novel.workflow.lease import LeaseService
    from tests import test_commission_extract as fixed

    cfg, original, _, clock = source
    statement = "沈禾取回签条至少早于交出账簿一章。"
    (tmp_path / "gap.txt").write_text(statement)
    listing = tmp_path / "gap.json"
    listing.write_text('["gap.txt"]')
    book = intake.submit(
        cfg, "另书", tmp_path / "outline.txt", listing, tmp_path / "other", runtime=original.runtime
    )["book_id"]
    before = fixed.answer

    def extended(batch):
        result = before(batch)
        if batch == 2:
            add = entry(2, 3, statement, "未来硬要求", "交付期限")
            add["关联事项"] = [
                dict(
                    首项="交出账簿",
                    次项="取回签条",
                    关系="差值",
                    下界="1",
                    上界="无界",
                    单位="章",
                    启用条件="未说明",
                )
            ]
            result["条目"].append(add)
            result["段落覆盖"][0]["条目序号"] = [2]
        return result

    monkeypatch.setattr(fixed, "THIRD", statement)
    monkeypatch.setattr(fixed, "answer", extended)
    with book_database(cfg, book) as db:
        service = LeaseService(db, original.runtime)
        store = book_store(cfg, book)
        case = (cfg, service, store, clock)
        d02(api, case)
        data = response()
        data["关联"].append(
            group(
                [
                    (person(1, "沈禾", category="事项"), 1, TASK),
                    (person(2, "沈禾", category="事项"), 1, TASK),
                    (person(4, "沈禾", category="事项"), 3, statement),
                ],
                "关联两项要求",
                relations=[
                    dict(
                        来源候选号=4, 事项序号=1, 首项="1", 次项="2", 关系="差值", 时间锚="叙述章位"
                    )
                ],
            )
        )
        replay, gw = make_gateway(api, case, data, service, store)

        def interrupt(event):
            if event.phase == Phase.AFTER_RECEIVE:
                raise InterruptedError

        clock.pause = interrupt
        with pytest.raises(InterruptedError):
            api.Resolution(gw, store, TARGET).execute(1)
        assert (
            db.read(lambda c: c.execute("SELECT count(*) FROM resolve_conditions").fetchone()[0])
            == 0
        )
        clock.pause = lambda e: None
        clock.seconds = 100
        api.Resolution(gw, store, TARGET, worker="接管").execute(1)
        replay.finish()
        assert len(replay.receipts()) == 1
        result = db.read(lambda c: api.results(c, book))
        (condition,) = result.conditions
        assert (condition.owner, condition.lhs, condition.rhs, condition.low) == (4, 1, 2, 1)
        assert result.candidates[condition.owner].evidence[0].local_id == 2
        assert result.candidates[condition.owner].item.段号与原句[0].原句 == statement
        for n in (1, 2, 4):
            assert db.read(lambda c, n=n: api.conditions(c, book, n)) == (condition,)
        assert db.read(lambda c: api.conditions(c, book, 3)) == ()
