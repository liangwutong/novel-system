"""N09. A signed outcome and a consumer's conditions have separate evidence."""

from dataclasses import replace

import pytest

from novel.memory import transfer
from novel.memory.continuity import Continuity
from novel.memory.replay.projection import derive
from novel.planning.actions.protocol import Action
from tests.test_correction_overlay import event
from tests.test_planning_actions import step
from tests.test_transfer import action, item, page

pytestmark = pytest.mark.offline


def history(tmp_path, *items, units=1, holder=1):
    chapter = page(tmp_path, transfer, items, branch=None)
    basis = transfer.Basis(
        "舟",
        {},
        (transfer.Asset("实体4", "原件", units),),
        (transfer.Interest("实体4", "持有", f"实体{holder}", units),),
        (),
    )
    state = derive(basis, [event(i, r) for i, r in enumerate(chapter.changes, 1)])
    return Continuity(
        (chapter,), state, 1, (1, len(items), 0), (), (), (), (), frozenset((1, 2, 3))
    )


def wanted(standard="许川收到原账册", *, verb="交给", audience=("实体2",)):
    data = step("交账", result=(verb,))
    data["对象"] = ["实体4"]
    data["预期结果"][0].update(对象=["实体4"], 完成标准=standard, 受众=list(audience))
    return Action.model_validate(data)


def delivery_terms(*, flexible, rule):
    a = wanted()
    scope = a.可改范围.model_copy(
        update=dict(
            执行者=flexible, 可变处="递交人和办法" if flexible else "递交办法", 保留边界=rule
        )
    )
    return a.model_copy(update={"可改范围": scope})


def match(chain, condition="无", *, spec=None, events=None, **kwargs):
    from novel.planning.impact.match import compare

    a = spec or wanted()
    if events is None:
        events = tuple(chain.projection.events)
    return compare(chain, a, a.预期结果[0], condition, events, **kwargs)


def test_case_N09_proxy_result_witness_and_knowledge_are_distinct(tmp_path):
    line = "沈禾看见许川从老吴手中接过原账册。"
    transfer_row = item(line, giver="老吴")
    chain = history(tmp_path, transfer_row, holder=3)
    proxy = delivery_terms(flexible=True, rule="可请他人代交，须由许川收到账册")
    assert match(chain, spec=proxy).status == "满足"
    assert match(chain, "亲历", spec=proxy).status == "待证"
    assert match(chain, "在场见证", spec=proxy).status == "待证"
    with_eye = dict(transfer_row, 感知者=[dict(原称="沈禾", 所见所闻="许川从老吴手中接过原账册")])
    observed = history(tmp_path / "亲眼", with_eye, holder=3)
    assert match(observed, "在场见证", spec=proxy).status == "满足"
    assert match(observed, "亲手交付", spec=proxy).status == "待证"
    assert match(observed, "永久信任", spec=proxy).status == "待证"
    assert match(observed, "仍持有", spec=proxy).status == "满足"
    assert match(observed, "已取得所有权", spec=proxy).status == "待证"


def test_case_N09_partial_amount_is_not_count_or_a_second_receipt(tmp_path):
    chain = history(tmp_path, item("许川从沈禾手中收到两份原账册。"), units=4)
    (e,) = chain.projection.events
    spec = wanted("许川收到四份原账册")
    part = match(chain, spec=spec, events=(e, e))
    assert (part.status, part.remaining, part.evidence) == ("部分", "2份", (1,))
    times = match(chain, spec=wanted("许川收到原账册两次"))
    assert (times.status, times.remaining) == ("部分", "1次")
    assert match(chain, spec=wanted("许川收到四份原账册后出具收条")).status != "满足"
    again = history(
        tmp_path / "再收",
        item("许川从沈禾手中收到两份原账册。"),
        item("许川从沈禾手里又接过两份原账册。"),
        units=4,
    )
    assert match(again, spec=spec).status == "满足"


def test_case_N09_receipt_is_historical_possession_is_current(tmp_path):
    chain = history(
        tmp_path,
        item("许川从沈禾手里接过原账册。"),
        item("老吴从许川手里接过原账册。", giver="许川", recipient="老吴"),
    )
    first, _ = chain.projection.events
    assert match(chain, events=(first,)).status == "满足"
    expired = match(chain, "持有状态未变", events=(first,))
    assert expired.status == "失效" and expired.evidence == (1, 2)
    assert match(chain, events=()).status == "待证"
    sent = history(tmp_path / "在途", item("沈禾把原账册交给许川。", after="已交出"))
    assert match(sent).status == "待证"


def test_case_N09_implicit_target_respects_identity_and_new_holder(tmp_path):
    chain = history(tmp_path, item("许川从沈禾手里接过原账册。"))
    a = wanted()
    a.预期结果[0].对象.clear()
    assert match(chain, "仍持有", spec=a).status == "满足"
    assert not a.预期结果[0].对象
    a.预期结果[0].对象.append("实体5")
    assert match(chain, "仍持有", spec=a).status != "满足"
    a.预期结果[0].对象.clear()
    a.对象[:] = ["拟议物件:账册"]
    assert match(chain, "仍持有", spec=a).status == "待证"
    assert match(chain, "仍持有", spec=a, identities={"拟议物件:账册": 4}).status == "满足"


def test_case_N09_alias_requires_a_current_formal_link(tmp_path):
    chain = history(tmp_path, item("许川从沈禾手里接过原账册。"))
    a = wanted(audience=("拟议人物:许川",))
    assert match(chain, spec=a).status == "待证"
    identities = {"拟议人物:许川": 2}
    assert match(chain, spec=a, identities=identities).status == "满足"
    assert match(chain, spec=wanted(audience=("实体3",))).status != "满足"
    (old,) = chain.projection.events
    lost = replace(
        old, parties=tuple(replace(p, entity=None) if p.name == "许川" else p for p in old.parties)
    )
    chain.projection.events[:] = [lost]
    for event_row in (old, lost):
        assert match(chain, spec=a, events=(event_row,), identities=identities).status == "待证"


def test_case_N09_action_requires_specific_object_standard_and_occurrence(tmp_path):
    record = action(
        "沈禾在渡口核对原账册，查清1号船。", "沈禾", "原账册", "查验", "已查清", "查清1号船"
    )
    chain = history(tmp_path, record)
    spec = wanted("查清1号船", verb="查验", audience=())
    assert match(chain, spec=spec).status == "满足"
    assert match(chain, spec=wanted("查清2号船", verb="查验", audience=())).status != "满足"
    spec = spec.model_copy(
        update={"预期结果": [spec.预期结果[0].model_copy(update={"对象": ["实体3"]})]}
    )
    assert match(chain, spec=spec).status != "满足"
    assert match(chain, spec=wanted("查清1号船", verb="查验")).status != "满足"


def test_case_N09_explicit_witness_and_holder_cannot_default_to_someone_else(tmp_path):
    chain = history(tmp_path, item("许川从沈禾手里接过原账册。"))
    assert match(chain, "实体1仍持有").status != "满足"
    assert match(chain, "实体2仍持有").status == "满足"
    assert match(chain, "实体1本人执行").status == "满足"
    assert match(chain, "实体2见证").status == "待证"
    assert match(chain, "持有至下月").status == "待证"


def test_case_N09_actual_result_and_later_report_or_refutation_do_not_merge(tmp_path):
    from tests.test_knowledge_memory import speech

    fact = "原账册遗失"
    first = action("沈禾查实原账册遗失。", "沈禾", "原账册", "查实", "已确认", fact)
    word = speech(1, 1, fact, {2: fact})
    word["对象"] = "原账册"
    last = action("老吴查明并非原账册遗失。", "老吴", "原账册", "查明", "明确否定", fact)
    chain = history(tmp_path, first, word, last)
    spec = wanted(fact, verb="查实", audience=())
    e, _, no = chain.projection.events
    assert match(chain, "实体2已知", spec=spec, events=(e,)).status == "满足"
    assert match(chain, "实体3已知", spec=spec, events=(e,)).status == "待证"
    assert match(chain, "事实成立", spec=spec, events=(e,)).status == "待证"  # same day conflict
    chain.projection.events[-1] = replace(no, scene_day=2)
    later = replace(chain, day=2)
    denied = match(later, "事实成立", spec=spec, events=(e,))
    assert denied.status == "失效" and denied.evidence == (1, 3)
    assert match(later, "实体2已知", spec=spec, events=(e,)).status == "满足"


def test_case_N09_performed_action_does_not_grant_scope_or_extend_a_rule(tmp_path):
    from tests.test_authority_memory import rule

    permit = rule("沈禾", "允许", site="渡口")
    permit["对象"] = "原账册"
    permit["引句"][0]["引句"] = permit["引句"][0]["引句"].replace("货船", "原账册")
    done = action("沈禾在渡口处置原账册，已完成。", "沈禾", "原账册", "处置", "已完成", "已完成")
    spec = wanted("已完成", verb="处置", audience=())
    alone = history(tmp_path, done)
    assert match(alone, "仍有权限", spec=spec).status == "待证"
    scope = history(tmp_path / "许可", permit, done)
    assert (
        match(scope, "仍有权限", spec=spec, events=tuple(scope.projection.events[1:])).status
        == "满足"
    )
    assert match(scope, "实体2仍有权限", spec=spec).status == "待证"


def test_case_N09_account_requires_current_batch_and_spendable_amount(tmp_path):
    from tests.test_resource_memory import change

    def stock(text, kind, delta):
        entry = change(text, kind, delta, after=6)
        entry["对象"] = "原账册"
        entry["附项"]["保管处"] = "渡口"
        return entry

    count = stock("沈禾核实渡口甲批原账册实存6份。", "实存", 0)
    reserve = stock("沈禾将渡口甲批原账册按文一预留2份。", "预留:文一", 2)
    chain = history(tmp_path, count, reserve)
    need = wanted("甲批原账册实存6份", verb="实存", audience=())
    assert match(chain, spec=need).status == "满足"
    take = wanted("甲批原账册可用6份", verb="可用", audience=())
    result = match(chain, spec=take)
    assert (result.status, result.remaining, result.evidence) == ("部分", "2份", (1, 2))
    other = wanted("乙批原账册实存6份", verb="实存", audience=())
    assert match(chain, spec=other).status == "待证"


def test_case_N09_actor_field_is_not_enough_for_personal_delivery_or_witness(tmp_path):
    delegated = history(tmp_path, item("沈禾请老吴代交原账册，许川当场接过原账册。"))
    proxy = delivery_terms(flexible=True, rule="允许代交")
    assert match(delegated, spec=proxy).status == "满足"
    assert match(delegated, "亲手交付", spec=proxy).status == "待证"
    line = "沈禾没看见许川从老吴手里接过原账册。"
    row = item(line, giver="老吴")
    row["感知者"] = [dict(原称="沈禾", 所见所闻="许川从老吴手里接过原账册")]
    unseen = history(tmp_path / "未见", row, holder=3)
    assert match(unseen, "在场见证").status == "待证"
    claim = action(
        "沈禾核对原账册后，仍未查清1号船。", "沈禾", "原账册", "查验", "未查清", "查清1号船"
    )
    unclear = history(tmp_path / "未查清", claim)
    spec = wanted("查清1号船", verb="查验", audience=())
    assert match(unclear, spec=spec).status == "待证"


def test_case_N09_receipt_keeps_occasion_and_public_requirement(tmp_path):
    chain = history(tmp_path, item("许川私下从沈禾手里接过原账册。"))
    a = wanted()

    def with_terms(site, rule="无"):
        return a.model_copy(
            update={
                "预期结果": [a.预期结果[0].model_copy(update={"场合": site})],
                "可改范围": a.可改范围.model_copy(update={"保留边界": rule}),
            }
        )

    assert match(chain, spec=with_terms("渡口。")).status == "满足"
    assert match(chain, spec=with_terms("议事厅")).status == "待证"
    assert match(chain, spec=with_terms("不限", "须当众交接")).status == "待证"
    assert match(chain, spec=with_terms("不限", "不得公开")).status == "满足"


def test_case_N09_delivery_who_may_act_is_inherited_even_without_a_consumer_condition(tmp_path):
    from novel.planning.actions.evidence import supports

    proxy = history(tmp_path, item("许川从老吴手里接过原账册。", giver="老吴"), holder=3)
    named = history(tmp_path / "记名交付", item("沈禾请老吴代交原账册，许川当场接收。"))
    direct = history(
        tmp_path / "本人", item("沈禾拒绝代交。随后亲手把原账册转交给许川，后者当场接收。")
    )
    relayed = history(tmp_path / "转托", item("沈禾托老吴转交原账册，许川收下了。"))
    assert match(direct, "亲手交付").status == "满足"
    for spec in (
        wanted(),
        delivery_terms(flexible=False, rule="无"),
        delivery_terms(flexible=True, rule="须由沈禾本人交付"),
        delivery_terms(flexible=True, rule="不得由他人代交"),
    ):
        assert match(proxy, spec=spec).status == "待证"
        assert match(named, spec=spec).status == "待证"
        assert match(relayed, spec=spec).status == "待证"
        assert match(proxy, "仍持有", spec=spec).status == "待证"
        assert match(direct, spec=spec).status == "满足"
    spec = delivery_terms(flexible=True, rule="无须亲手，允许代交")
    assert match(proxy, spec=spec).status == "满足"
    assert match(named, spec=spec).status == "满足"
    row = named.projection.events[0].row
    assert supports(row, spec.预期结果[0], spec.可改范围.保留边界)
    assert not supports(row, spec.预期结果[0], "须亲手")
    assert not supports(row, spec.预期结果[0], "禁止代办")
    assert supports(direct.projection.events[0].row, spec.预期结果[0], "须亲手")
