"""E01. Only a selected, exact provisional text can supply V01 evidence."""

import json
from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.material import Span
from novel.core.rights import Receiver
from novel.gateway.schema import Reply
from novel.prompts import RoundKey
from novel.workflow import graph
from tests import test_draft as draft
from tests.test_commission_extract import meter
from tests.test_commission_verify import transport
from tests.test_draft import approved as approved
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source
from tests.test_gateway_approval import digest, encode
from tests.test_release import prepare
from tests.transport import Replay

pytestmark = pytest.mark.offline
WHO = Receiver("V01", "deepseek", "cn", 0, False, False)
PROMISE = "沈禾答应明日把原账册交给许川。"
FINAL = "他合上了原账册。"
TEXT = PROMISE + FINAL


def quote(text, p=1):
    return dict(材料别号="本稿", 段号=p, 引句=text)


def statement(kind="约定", line=PROMISE):
    return dict(
        种类=kind,
        时点="本场当时",
        主体="沈禾",
        对象="原账册",
        前态="尚未应允",
        后态="答应次日交出",
        感知者=[dict(原称="许川", 所见所闻="听到他答应")],
        引句=[quote(line)],
        附项=dict(性质="承诺", 条件="待证", 期限="明日", 进展="答复"),
    )


def answer(*items, coverage=(1,)):
    return dict(覆盖范围=list(coverage), 变化=list(items), 待辨=[], 未完=[])


def agent(api, assigned, gw=None, **options):
    return api.Extraction(
        gw or prepare(assigned).gateway,
        assigned[1][2],
        WHO,
        assigned[2],
        assigned[3].task,
        **options,
    )


def send(api, assigned, batch, data, **options):
    x = agent(api, assigned, **options)
    assert x.schedule() == (batch,)
    job = x.job(batch)
    packet = x.gateway.prepare(job)
    assert job.schema.key == RoundKey("V01") and packet.compiled.template.parts == ("B01", "V01")
    assert not job.external and not job.tools
    from novel.writing.draft.handoff import load

    original = x.db.read(lambda c: load(c, x.store, x.snapshot, x.parent)).manifest["calls"][0]
    assert job.viewpoint == original["viewpoint"] and job.moment == original["moment"]
    assert "视角" + job.viewpoint in packet.compiled.user and packet.compiled.moment == job.moment
    assert all(b.moment == job.moment for b in job.blocks)
    assert job.request.branch == assigned[3].branch
    assert "船主等着结账" not in packet.compiled.user
    replay, client = transport(assigned[1], batch, packet.frozen, data)
    result = agent(api, assigned, client, **options).execute(batch)
    assert result == x.execute(batch)
    replay.finish()
    return result


@pytest.fixture
def api():
    from novel.verify import extract

    return extract


def test_case_E01_extract_promise_and_disambiguate_repeated_mentions(api, approved):
    selected = draft.write(approved, TEXT)
    svc = approved[1][1]
    before = svc.db.read(
        lambda c: c.execute("SELECT count(*) FROM memory_publications").fetchone()[0]
    )
    item = statement()
    item["引句"].insert(0, quote("原账册"))
    send(api, approved, 1, answer(item))
    x = agent(api, approved)
    assert x.schedule() == ()
    out = x.result()
    assert out.candidate == selected and not out.doubts and not out.unfinished
    (event,) = out.changes
    assert event.key == (1, 1) and event.item.种类 == "约定" and event.item.附项.性质 == "承诺"
    assert event.citations[0].spans == (
        Span(1, PROMISE.index("原账册"), PROMISE.index("原账册") + 3),
    )
    assert event.citations[0].source.branch == selected.branch
    assert [q.quote for q in event.mentions] == ["沈禾", "原账册", "许川"]
    for q in event.mentions:
        selected.version.verify(q)
    for q in event.citations:
        selected.version.verify(q)
    assert (
        svc.db.read(lambda c: api.results(c, approved[1][2], approved[2], selected.parent)) == out
    )
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == approved[2]
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM memory_publications").fetchone()[0])
        == before
    )


def test_case_E01_empty_chapter_still_covers_blank_lines_and_each_paragraph(api, approved):
    body = "月落了。\r\n\r\n天快亮了。"
    candidate = draft.write(approved, body)
    send(api, approved, 1, answer(coverage=(1, 2, 3)))
    out = agent(api, approved).result()
    assert not out.changes and not out.unfinished and not out.doubts
    assert out.coverage == tuple(
        Span(p.number, 0, p.end - p.start) for p in candidate.version.paragraphs
    )


def test_case_E01_promise_cannot_be_used_as_delivery(api, approved):
    draft.write(approved, TEXT)
    item = statement("物件")
    item["后态"] = "许川已收到"
    item["附项"] = dict(事项="持有", 交出方="沈禾", 接收方="许川", 期限="待证", 存放处="待证")
    send(api, approved, 1, answer(item))
    out = agent(api, approved).result()
    assert not out.changes and out.doubts[0].citations[0].quote == PROMISE


def test_case_E01_exact_anchors_or_reject(api, approved):
    candidate = draft.write(approved, TEXT)
    spans = (Span(1, 0, len(TEXT)),)

    def assess(data):
        return api.verify(api.Extract.model_validate(data), candidate, 1, 1, spans)

    assert assess(answer(statement()))
    for bad in (
        answer(statement(line="原账册")),
        answer(statement(line="伪句。")),
        answer(coverage=()),
        answer(coverage=(1, 1)),
    ):
        with pytest.raises(ValueError):
            assess(bad)
    bad = answer(statement())
    bad["变化"][0]["引句"][0]["材料别号"] = "别稿"
    with pytest.raises(ValueError):
        assess(bad)
    with pytest.raises(ValueError):
        api.verify(
            api.Extract.model_validate(answer(statement())),
            replace(candidate, branch="旁支"),
            1,
            1,
            spans,
        )
    with pytest.raises(ValueError):
        assess(answer(statement(), coverage=(2,)))


def test_case_E01_only_the_twelve_exact_type_payloads_are_permitted(api):
    from novel.gateway.schema import ReplySchema

    types = {
        "行动": dict(动作="位置变化", 地点="渡口", 结果="尚在途中"),
        "言语": dict(命题="明日交账", 听者=["许川"], 来源="原发言"),
        "知情": dict(命题="交账", 途径="听闻", 态度="存疑"),
        "关系": dict(方向="沈对许", 场合="相遇", 表现="回避"),
        "称谓": dict(原称="待证", 新称="许兄", 听者=[], 所指="许川", 场合="相遇"),
        "物件": dict(事项="持有", 交出方="沈禾", 接收方="许川", 期限="待证", 存放处="待证"),
        "约定": statement()["附项"],
        "资源": dict(批次="乙", 保管处="船上", 单位="条", 增减量="一", 适用范围="渡口"),
        "能力": dict(
            能力原称="待证",
            阶段="使用",
            器具="待证",
            环境="待证",
            成本="待证",
            持续="待证",
            限制="待证",
            结果="待证",
            必要条件依据=[],
        ),
        "任职": dict(职位="掌柜", 组织="票号", 授予方="待证", 性质="代行", 任期="待证"),
        "权限": dict(
            授予方="许川", 事项="查账", 范围="当日", 起止="待证", 条件="待证", 转授限制="待证"
        ),
        "规则": dict(
            地点="渡口",
            适用方="船主",
            行为="记账",
            条件="待证",
            效果="待证",
            代价="待证",
            例外="待证",
            起止="待证",
            覆盖关系="待证",
        ),
    }
    schema = ReplySchema(RoundKey("V01"), api.Extract)
    for kind, detail in types.items():
        data = answer(dict(statement(kind), 附项=detail))
        assert api.Extract.model_validate(data).变化[0].附项.model_dump() == detail
        assert kind in schema.output_format
        broken = deepcopy(data)
        del broken["变化"][0]["附项"][next(iter(detail))]
        with pytest.raises(ValueError):
            api.Extract.model_validate(broken)
        with pytest.raises(ValueError):
            api.Extract.model_validate(answer(dict(statement(kind), 附项=dict(detail, 编号=1))))


def followups(assigned, events):
    rendered = []
    for index, (packet, data) in enumerate(events, 1):
        raw = json.loads(packet.frozen.data)
        body = json.loads(raw["body"])
        frame = dict(
            model=body["model"],
            id=f"review{index}",
            usage=meter(66, 38),
            choices=[
                dict(
                    index=0,
                    message=dict(role="assistant", content=encode(data).decode()),
                    finish_reason="stop",
                )
            ],
        )
        rendered.append(
            dict(
                name=f"提取{index}",
                request=raw,
                sha256=packet.frozen.fingerprint,
                frames=[encode(frame).decode()],
                bindings={},
                after=["提取1"] if index > 1 else [],
                output_marks=[],
                fault=None,
                evidence=False,
            )
        )
    context = rendered[0]["request"]["context"]
    deps = dict(
        rules="E01",
        models=body["model"],
        materials=digest(encode(context["materials"])),
        protocol=context["contract"],
        prompts=context["template"],
    )
    data = encode(
        dict(
            schema=1,
            case="E01",
            reviewed=True,
            dependencies=deps,
            initial="start",
            assertions=["coverage", "quotes"],
            events=rendered,
        )
    )
    return Replay(assigned[1][1].runtime, data, digest(data), dependencies=deps)


@pytest.mark.parametrize("case", ["wrap", "reread", "twice"])
def test_case_E01_wrap_or_reread_only_once(api, approved, case):
    from novel.gateway.dispatch import DispatchError

    draft.write(approved, TEXT)
    x = agent(api, approved)
    (batch,) = x.schedule()
    job = x.job(batch)
    packet = x.gateway.prepare(job)
    follow = replace(job, step=job.step + 1, attempt=2)
    correct = answer(statement())
    faulty = deepcopy(correct)
    item = faulty["变化"][0]
    if case == "wrap":
        item.update(item.pop("附项"))
        correction = packet.decode(job, Reply(encode(faulty).decode(), "stop"), lambda _: True)
        retry = x.gateway._seal(
            follow, correction.prompt, False, original=packet, correction=correction
        )
        assert "B04" in correction.prompt.template.parts
    else:
        item["引句"] = [quote("原账册")]
        retry = x.gateway._seal(follow, packet.compiled, False, reread_of=packet.frozen.fingerprint)
        assert retry.compiled == packet.compiled
    replay = followups(
        approved, [(packet, faulty), (retry, faulty if case == "twice" else correct)]
    )
    runner = agent(api, approved, prepare(approved, replay).gateway)
    if case == "twice":
        for _ in range(2):
            with pytest.raises(DispatchError):
                runner.execute(batch)
        assert (
            x.db.read(
                lambda c: c.execute("SELECT count(*) FROM candidate_extract_outputs").fetchone()[0]
            )
            == 0
        )
    else:
        runner.execute(batch)
        assert runner.result().changes[0].item.model_dump() == correct["变化"][0]
    assert x.service.latest(job.request.task_id).attempt == 2
    replay.finish()


def test_case_E01_split_reopens_pending_and_keeps_adjacent_evidence_out_of_scope(api, approved):
    from novel.prompts.compile import Budget

    def count(route, text):
        return 1000000 if "第1段 负责" in text and "第2段 负责" in text else len(text.encode())

    budget = Budget(counter=count)
    candidate = draft.write(approved, PROMISE + "\n" + FINAL)
    one = answer(statement())
    one["未完"] = [
        dict(事项="交账", 在场者=["许川"], 已到哪一步="只答应未交付", 引句=[quote(PROMISE)])
    ]
    send(api, approved, 1, one, budget=budget)
    x = agent(api, approved, budget=budget)
    with pytest.raises(ValueError):
        x.result()
    assert x.schedule() == (2,)
    assert "只答应未交付" in x.gateway.prepare(x.job(2)).compiled.user
    with pytest.raises(ValueError):
        api.verify(
            api.Extract.model_validate(answer(statement(), coverage=(2,))),
            candidate,
            2,
            2,
            (Span(2, 0, len(FINAL)),),
        )
    action = dict(
        statement("行动"),
        前态="待证",
        后态="合上",
        附项=dict(动作="合上", 地点="待证", 结果="合上了原账册"),
        引句=[quote(PROMISE), quote(FINAL, 2)],
    )
    send(api, approved, 2, answer(action, coverage=(2,)), budget=budget)
    out = x.result()
    assert [r.key for r in out.changes] == [(1, 1), (2, 1)]
    assert out.changes[-1].source.spans == (Span(2, 0, len(FINAL)),)
    assert [q.spans[0].paragraph for q in out.changes[-1].mentions if q.quote == "原账册"] == [1, 2]
    assert out.coverage == (Span(1, 0, len(PROMISE)), Span(2, 0, len(FINAL)))


def test_case_E01_transfer_can_end_before_receipt(api, approved):
    line = "沈禾已交出原账册，许川尚未收到。"
    candidate = draft.write(approved, line)
    item = dict(
        statement("物件", line),
        前态="在沈禾手中",
        后态="已交出",
        附项=dict(事项="持有", 交出方="沈禾", 接收方="许川", 期限="待证", 存放处="待证"),
    )

    def assess():
        return api.verify(
            api.Extract.model_validate(answer(item)), candidate, 1, 1, (Span(1, 0, len(line)),)
        )

    assert assess().changes[0].item.后态 == "已交出"
    item["后态"] = "已接收"
    assert not assess().changes and assess().doubts


def test_case_E01_receipt_evidence_binds_the_actual_exchange(api, approved):
    from tests.test_transfer import item

    # The first quote stops before the denial. The account of the handoff
    # remains usable as a dispatch, never as a receipt.
    offer = "钟澈把星印递给鹿原"
    cases = (
        (offer + "，后者尚未收下。", offer, False),
        (offer + "，他却没接过。", None, False),
        (offer + "，鹿原没有接过，最后鹿原还是收下了星印。", None, True),
        (offer + "，他却没接过。", offer + "，他却没", False),
        ("鹿原没有接过钟澈的星印，顾安接过了星印。", None, False),
        ("鹿原没有接过钟澈的星印，鹿原接过了竹牌。", None, False),
        ("鹿原从钟澈手里接过星印，这只是传闻。", "鹿原从钟澈手里接过星印", False),
        ("听说钟澈会把星印交给鹿原。", "钟澈会把星印交给鹿原", False),
        ("钟澈准备把星印交给鹿原，顾安接过了竹牌。", None, False),
        ("钟澈递了两次都没能交出，第三次鹿原终于接过星印。", None, True),
        ("顾安尚未收下竹牌，鹿原却接过了钟澈的星印。", None, True),
        ("鹿原从钟澈手里接过星印，顾安却没收下竹牌。", None, True),
        ("钟澈松开了手，星印便落进鹿原的掌心。", None, True),
    )
    doc = draft.write(approved, "\n".join(text for text, _, _ in cases))
    spans = tuple(Span(n, 0, len(text)) for n, (text, _, _) in enumerate(cases, 1))

    def verify(n, text, after):
        row = item(text, giver="钟澈", recipient="鹿原", name="星印", after=after)
        row.update(前态="钟澈持有", 引句=[quote(text, n)])
        value = api.Extract.model_validate(answer(row, coverage=range(1, len(cases) + 1)))
        return api.verify(value, doc, 1, 1, spans)

    assert verify(1, offer, "已交出").changes
    for n, (text, cited, expected) in enumerate(cases, 1):
        result = verify(n, cited or text, "已接收")
        assert bool(result.changes) == expected and bool(result.doubts) != expected, text
