"""N07. Test the actual V03 wire schema against located V01 records."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.commit.publish.entities import roles
from novel.core.material import Domain, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import Reply, ReplySchema
from novel.memory import transfer
from novel.memory.replay.projection import Event, Party
from novel.prompts import RoundKey
from novel.prompts.compile import compile_prompt
from tests.test_transfer import item, page

pytestmark = pytest.mark.offline

FIRST = "同一刻，沈禾将唯一原账册交给许川，后者接过。"
SECOND = "同一刻，沈禾将唯一原账册交给岳平，后者接过。"
THIRD = "第1日，同名的沈禾将原账册交给许川，后者接过。"


def setup(tmp_path, *, days=(1, 1, 3), lines=(FIRST, SECOND, THIRD), first_state="已接收"):
    from novel.memory.correction import protocol as p
    from novel.memory.correction.model import Case, Doubt

    rows = [item(s, recipient=r) for s, r in zip(lines, ("许川", "岳平", "许川"), strict=True)]
    rows[0]["后态"] = first_state
    doc = page(tmp_path, transfer, rows, branch=None)
    frame = SimpleNamespace(chapter=1, version=doc.version, day_at=lambda k: days[k - 1])
    people = {"沈禾": 1, "许川": 2, "原账册": 3, "岳平": 4}
    events = tuple(
        Event(
            i,
            1,
            2,
            days[i - 1],
            row,
            tuple(Party(k, n, people.get(n), *rest) for k, n, *rest in roles(row.item)),
        )
        for i, row in enumerate(doc.changes[:2], 1)
    )
    return p, Case(
        Versions("舟", "锁后", 1, 1, 2, 1, 1, 1, 1),
        Doubt("冲突", "谁接了原账册？", (1, 2), ((1, 1, 3),), ("行动1",)),
        events,
        tuple(r.source for r in doc.changes),
        (frame,),
    )


def q(i, line=None):
    return dict(材料别号=f"M{i}", 段号=i, 引句=line or (FIRST, SECOND, THIRD)[i - 1])


def answer(conclusion, *, old=(1,), new=(2,)):
    return dict(
        旧判断="许川收了原件" if old else "未记",
        当时依据=[q(i) for i in old],
        新依据=[q(i) for i in new],
        已查范围=["M1", "M2", "M3"],
        解释="核交接和当时见闻",
        受影响项=["行动1"],
        结论=conclusion,
    )


def update(op, **extra):
    return dict(
        判定="需要更正",
        替代解释="原本同名",
        适用时段="第1日",
        可见者=[],
        修订=dict(操作=op, **extra),
    )


def test_case_N07_wire_conflict_checks_both_originals_and_effects(tmp_path):
    p, case = setup(tmp_path)
    key = RoundKey("V03")
    schema = ReplySchema(key, p.Answer)
    compiled = compile_prompt(
        Request("舟", "planning", 11, "锁后复核", case.snapshot, {}),
        key,
        p.blocks(case),
        receiver=Receiver("V03", "deepseek", "cn", 0, False, False),
        purpose="review",
        cutoff=1,
        moment=3,
        output_format=schema.output_format,
    )
    assert not compiled.tools
    assert all(
        x in compiled.user for x in ("M1", "M2", "M3", FIRST, SECOND, THIRD, case.doubt.question)
    )
    data = answer(dict(判定="定稿冲突", 相斥条件="唯一原件同刻异地独占", 解除条件="重核交接"))
    value = p.Answer.model_validate(data)
    accepted = schema.receive(
        compiled, Reply(value.model_dump_json(), "stop"), check=lambda v: bool(p.validate(case, v))
    )
    effect = p.validate(case, accepted.value)
    assert (effect.kind, effect.proof, effect.affects) == ("定稿冲突", case.quotes[:2], ("行动1",))
    with pytest.raises(ValueError):
        p.validate(replace(case, doubt=replace(case.doubt, reason="误认")), value)
    for invalid in (
        dict(当时依据=[q(3)]),
        dict(新依据=[q(1)]),
        dict(已查范围=["M1"]),
        dict(受影响项=[]),
        dict(新依据=[q(2, "他接过。")]),
        dict(新依据=[dict(q(2), 段号=1)]),
    ):
        with pytest.raises(ValueError):
            p.validate(case, p.Answer.model_validate(dict(data, **invalid)))
    with pytest.raises(ValueError):
        p.Answer.model_validate(dict(data, 结论=dict(判定="原判断有据", 修订={})))
    with pytest.raises(ValueError):
        p.blocks(
            replace(
                case,
                quotes=(
                    replace(
                        case.quotes[0],
                        source=replace(case.quotes[0].source, domain=Domain.CANDIDATE, branch="甲"),
                    ),
                ),
            )
        )


def test_case_N07_same_spelling_cannot_bridge_copies_or_different_days(tmp_path):
    p, case = setup(tmp_path)
    conflict = p.Answer.model_validate(
        answer(dict(判定="定稿冲突", 相斥条件="唯一原件", 解除条件="须新证"))
    )
    changed = p.Answer.model_validate(answer(update("变化")))
    a, b = case.events
    for other in (
        replace(b, scene_day=2),
        replace(
            b, parties=tuple(replace(r, entity=7) if r.role == "对象" else r for r in b.parties)
        ),
        replace(b, scene_day=None),
        replace(
            b,
            parties=tuple(replace(r, entity=None) if r.role == "接收方" else r for r in b.parties),
        ),
    ):
        with pytest.raises(ValueError):
            p.validate(replace(case, events=(a, other)), conflict)
    moved = replace(
        case, events=(a, replace(b, scene_day=2)), doubt=replace(case.doubt, reason="变化")
    )
    assert p.validate(moved, changed).kind == "变化"
    with pytest.raises(ValueError):
        p.validate(replace(moved, events=case.events), changed)


def test_case_N07_split_requires_a_unique_identified_occurrence(tmp_path):
    p, case = setup(tmp_path)
    a = case.events[0]
    one = replace(case, events=(a,), doubt=replace(case.doubt, events=(1,), reason="误认"))
    data = answer(update("拆分", 原称="沈禾"), new=(1, 3))
    value = p.Answer.model_validate(data)
    out = p.validate(one, value)
    assert (out.name, out.events, out.proof[0]) == ("沈禾", (1,), case.quotes[0])
    for bad in (
        dict(新依据=[q(3)]),
        dict(结论=update("拆分", 原称="岳平")),
        dict(结论=dict(data["结论"], 可见者=[1])),
    ):
        with pytest.raises(ValueError):
            p.validate(one, p.Answer.model_validate(dict(data, **bad)))
    with pytest.raises(ValueError):
        p.validate(replace(one, events=(replace(a, parties=()),)), value)
    line = "沈禾找另一位沈禾借来原账册交给许川。"
    _, same = setup(tmp_path / "混名", lines=(line, SECOND, THIRD))
    with pytest.raises(ValueError):
        p.validate(
            replace(one, events=same.events[:1], quotes=same.quotes, pages=same.pages),
            p.Answer.model_validate(dict(data, 当时依据=[q(1, line)], 新依据=[q(1, line), q(3)])),
        )


def test_case_N07_reextract_at_disclosure_without_conferring_names(tmp_path):
    p, case = setup(tmp_path)
    case = replace(case, events=(), doubt=replace(case.doubt, events=(), reason="补叙"))
    change = dict(item(THIRD), 时点="第1日", 引句=[q(3)])
    record = update(
        "重提",
        变化=change,
        发生日=1,
        处置=dict(类型="补叙", 披露位置=q(3), 所涉旧事="交接", 原知情者=[]),
    )
    data = answer(record, old=(), new=(3,))
    out = p.validate(case, p.Answer.model_validate(data))
    assert out.day == 1 and out.change.source == case.quotes[2] and out.change.mentions
    assert not any(person.entity for person in out.parties)
    for change_to in (
        dict(处置=dict(record["修订"]["处置"], 披露位置=q(1))),
        dict(发生日=3),
        dict(处置=dict(record["修订"]["处置"], 原知情者=[1])),
        dict(变化=dict(change, 时点="本场当时")),
        dict(变化=dict(change, 引句=[q(2)])),
    ):
        wrong = dict(record, 修订=dict(record["修订"], **change_to))
        with pytest.raises(ValueError):
            p.validate(case, p.Answer.model_validate(dict(data, 结论=wrong)))
    gap = answer(dict(判定="证据不足", 待查范围=["知情来源"]), old=(), new=())
    assert p.validate(case, p.Answer.model_validate(gap)).kind == "证据不足"


def test_case_N07_resolution_binds_new_evidence_and_rechecks_only_the_replaced_end(tmp_path):
    p, case = setup(tmp_path)
    # The second report mistook the day. There is independent, later confirmation.
    d = replace(case.doubt, resolves=8)
    case = replace(case, doubt=d)

    def decision(*, day=1, target=2, number=8, new=(2, 3)):
        change = dict(item(SECOND, recipient="岳平"), 时点=f"第{day}日", 引句=[q(2)])
        return p.Answer.model_validate(
            answer(
                update(
                    "重提",
                    变化=change,
                    发生日=day,
                    处置=dict(类型="解除", 冲突号=number, 订正事件=target),
                ),
                new=new,
            )
        )

    for invalid in (
        decision(),
        decision(day=2),
        decision(target=9),
        decision(new=(2,)),
        decision(number=7),
    ):
        with pytest.raises(ValueError):
            p.validate(case, invalid)

    # A supported correction of the mistaken day changes the one affected event only.
    line = "岳平解释，原账册是第2日沈禾才交给他接过的。"
    _, other = setup(tmp_path / "后来", lines=(FIRST, SECOND, line))
    other = replace(other, doubt=d)
    good = decision(day=2)
    data = good.model_dump()
    data["新依据"][-1] = q(3, line)
    with pytest.raises(ValueError):
        p.validate(replace(other, new_materials=("M1",)), p.Answer.model_validate(data))
    out = p.validate(replace(other, new_materials=("M3",)), p.Answer.model_validate(data))
    assert out.kind == "解除" and out.events == (2,) and out.day == 2
    assert out.change.source == other.quotes[1] and out.proof[-1] == other.quotes[2]


def test_case_N07_replacement_does_not_move_identity_or_give_knowledge_to_bystanders(tmp_path):
    p, case = setup(tmp_path)
    case = replace(
        case, events=case.events[:1], doubt=replace(case.doubt, events=(1,), reason="误认")
    )
    change = dict(item(FIRST), 引句=[q(1)])
    data = answer(update("重提", 变化=change, 发生日=1, 处置=dict(类型="更正")), new=(1,))
    result = p.validate(case, p.Answer.model_validate(data))
    assert result.kind == "更正" and result.day == 1 and result.viewers == ()
    assert any(t.role == "对象" and t.entity == 3 for t in result.parties)
    false_witness = dict(change, 感知者=[dict(原称="许川", 所见所闻="交接")])
    invalid = dict(
        data,
        结论=dict(update("重提", 变化=false_witness, 发生日=1, 处置=dict(类型="更正")), 可见者=[2]),
    )
    with pytest.raises(ValueError):
        p.validate(case, p.Answer.model_validate(invalid))
    short = dict(change, 引句=[q(1, "沈禾")])
    with pytest.raises(ValueError):
        p.validate(
            case,
            p.Answer.model_validate(
                answer(update("重提", 变化=short, 发生日=1, 处置=dict(类型="更正")), new=(1,))
                | {"新依据": [q(1, "沈禾")]}
            ),
        )


def test_case_N07_reextract_cannot_clip_the_denied_receipt(tmp_path):
    offer = "沈禾把原账册递给许川，要他接过"
    line = offer + "，许川却没接。"
    p, case = setup(tmp_path, lines=(line, SECOND, THIRD), first_state="已交出")
    case = replace(
        case, events=case.events[:1], doubt=replace(case.doubt, reason="误认", events=(1,))
    )
    clipped = q(1, offer)
    change = dict(item(offer), 引句=[clipped])
    data = answer(update("重提", 变化=change, 发生日=1, 处置=dict(类型="更正")))
    data.update(当时依据=[q(1, line)], 新依据=[clipped])
    with pytest.raises(ValueError, match="unproved_correction"):
        p.validate(case, p.Answer.model_validate(data))


def test_case_N07_name_link_is_not_copied_from_receipt_to_first_unidentified_offer(tmp_path):
    line = "沈禾把原账册递给许川，许川当场接过原账册。"
    observers = [dict(原称=name, 所见所闻="许川当场接过原账册") for name in ("沈禾", "许川")]
    p, case = setup(tmp_path, lines=(line, SECOND, THIRD))
    first = case.events[0]
    witness = item(line) | dict(感知者=observers)
    recorded = page(tmp_path / "双证", transfer, [witness], branch=None).changes[0]
    first = replace(first, row=replace(first.row, item=recorded.item))
    case = replace(case, events=(first,), doubt=replace(case.doubt, reason="误认", events=(1,)))
    offer = q(1, "沈禾把原账册递给许川")
    change = dict(item(offer["引句"], after="已交出"), 引句=[offer])
    data = answer(update("重提", 变化=change, 发生日=1, 处置=dict(类型="更正")))
    data.update(当时依据=[q(1, line)], 新依据=[offer])
    result = p.validate(case, p.Answer.model_validate(data))
    assert {r.role: r.entity for r in result.parties if r.role in ("交出方", "接收方", "对象")} == {
        "交出方": 1,
        "接收方": None,
        "对象": None,
    }


def test_case_N07_no_conflict_when_same_object_has_an_intervening_change(tmp_path):
    p, case = setup(tmp_path)
    third = "同一刻，沈禾把唯一原账册交给岳平。"
    _, updated = setup(tmp_path / "later", lines=(FIRST, SECOND, third))
    middle = updated.events[1]
    c = replace(middle, event=4, row=replace(middle.row, citations=(updated.quotes[2],)))
    case = replace(
        updated,
        events=(updated.events[0], c),
        history=(middle,),
        doubt=replace(case.doubt, events=(1, 4)),
    )
    data = answer(dict(判定="定稿冲突", 相斥条件="同刻", 解除条件="核原件"))
    data["新依据"] = [q(3, third)]
    value = p.Answer.model_validate(data)
    assert p.validate(replace(case, history=()), value).kind == "定稿冲突"
    with pytest.raises(ValueError, match="intermediate_change"):
        p.validate(case, value)
