"""Invariants of one adopted action, shared by planning, release and replay."""

import re

from novel.core.material.model import check

UNSET = frozenset(("", "无", "不限", "未说明", "待证", "无额外条件"))


def _label(text):
    # Remove only layout around a contract value. Never strip qualifiers inside it.
    return text.strip().rstrip("。；;").strip()


def occasion_allowed(before, after):
    return _label(before) in UNSET or _label(before) == _label(after)


def bound_result(action, result):
    """Read an omitted target from its action without changing the adopted proposal."""
    if result.对象 or not action.对象:
        return result
    return result.model_copy(update={"对象": action.对象})


def same_outcome(before, after):
    """Can this result stand in for the parent when linking a lower-level occurrence?"""
    from .evidence import same_result

    return (
        before.动作 == after.动作
        and before.对象 == after.对象
        and before.受众 == after.受众
        and same_result(_label(before.完成标准), _label(after.完成标准))
        and occasion_allowed(before.场合, after.场合)
    )


def check_scope(original, new):
    """Only narrow switches. Boundaries and the scope of permission are owned upstream."""
    check(
        (not new.对象 or original.对象)
        and (not new.执行者 or original.执行者)
        and (not new.办法 or original.办法),
        "widened_changes",
    )
    if _label(original.保留边界) not in UNSET:
        check(_label(original.保留边界) == _label(new.保留边界), "lost_boundary")
    if new.对象 or new.执行者 or new.办法:
        check(_label(original.可变处) == _label(new.可变处), "widened_changes")
    else:
        check(_label(new.可变处) in ("无", _label(original.可变处)), "widened_changes")


# Only unambiguous affirmative requirements enable the additional evidence checks.
# V02 remains responsible for interpreting the act, its consequences and context.
def _asserts(text, pattern):
    for clause in re.split(r"[，。；！？,;!?\n]", text):
        for match in re.finditer(pattern, clause):
            if not re.search(
                r"(?:无需|无须|不必|禁止|不得|未能|没有|不能|不可|不|未|没|拒绝|打算|准备|听说|据说|是否|尚待|答应|要求|计划|希望|拟)(?:再|让|曾|要|向.{1,6})?$",
                clause[: match.start()],
            ):
                return True
    return False


def public(text):
    return _asserts(text, "当众|公开")


def visual(text):
    return _asserts(text, "亲眼|亲见|目睹|现场见证|在场见证")


def personal(rule):
    """The original action can require personal performance independently of its consumers."""
    return _asserts(
        rule,
        r"亲手|亲自|本人(?:执行|履行|完成|交付|交给|递交|交出|归还|办理|接收|签收|$)"
        r"|(?:不得|不可|禁止|不许|不能)(?:由|托|让|请)?(?:他人|别人)?(?:代交|代送|代办|代为|代收|代劳|代理)",
    )


def delegated(text):
    # A forwarding verb alone does not say that somebody else performed the act.
    return _asserts(
        text,
        r"(?<!并非)(?<!不是)(?:代交|代办|代送|代收|代劳|代为(?:交|送|递|收|转交)"
        r"|(?:委托|托|请|让|派|替|代).{1,8}?(?:转交|交给|交付|递交|归还))",
    )


def boundary(action):
    return getattr(getattr(action, "可改范围", None), "保留边界", "")


def compatible_method(rule, description):
    if public(rule) and not public(description):
        return not _asserts(description, "仅私下|只私下|改为私下|私下完成|不公开|不当众")
    return True


INHERITANCE = (
    "承接时沿用已经明确的场合、受众、完成标准和保留边界。未限定场合可具体安排。"
    "可改范围是权限上限。可收紧开关，不得重写可变处来扩大权限。"
    "保留边界和仍生效的可变处作为原案条款原样保留，具体做法、现场细节写在获准调整的行动描述和场景里。"
    "公开、本人履行、指定见证和消息传达分别核对。非交接行动有指定亲眼见证人时，将其列入相应结果的受众并在保留边界明确亲见要求，交接的受众只填收件人。若做法、停点或披露安排抵触条款，应退回。"
)
