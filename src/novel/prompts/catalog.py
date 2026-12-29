"""Round policies. Names here identify internal slots, not text to send to models."""

import re
from dataclasses import dataclass

from .routes import Route, route


class RegistryError(ValueError):
    """Fixed diagnostics, never actual messages or source fragments."""


def require(ok, code):
    if not ok:
        raise RegistryError(code)


@dataclass(frozen=True, slots=True, order=True)
class RoundKey:
    card: str
    mode: str = "main"
    revision: int = 1

    def __post_init__(self):
        require(
            type(self.card) is str
            and re.fullmatch("[A-Z][0-9]{2}", self.card)
            and type(self.mode) is str
            and bool(self.mode)
            and type(self.revision) is int
            and self.revision > 0,
            "invalid_round_key",
        )


@dataclass(frozen=True, slots=True)
class Round:
    key: RoundKey
    kind: str
    required: tuple[str, ...]
    optional: tuple[str, ...]
    returns: str
    failure: str
    tables: tuple[str, ...]
    protocol: str
    consumer: str
    route: Route | None
    actions: tuple[str, ...] = ()
    external: str = "never"
    enabled: bool = False


# Ordered slots, accepted result, rejection target and adjacent condition tables.
# A question mark denotes an optional slot. Per-mode changes follow below.
_RULES = {
    "B01": ("岗位指令", "合并指令", "拒绝独发", "1.8"),
    "B02": ("文字指令", "合并指令", "拒绝独发", "1.8 1.8#2"),
    "B03": ("任务 可见依据 操作 回执和余额", "单一决定与参数", "退父项", "1.13 4.15"),
    "B04": ("原消息 原回复 格式差异 期望类型", "原结构整份重交", "退原岗", "1.8"),
    "L01": ("版本 责任原文 邻段 ?上批接缝 ?人物", "场景与事件覆盖", "补原段", "2.11"),
    "L02": ("问题 版本 原段与事件 读权 ?未决", "跨章过程及出处", "待核", "2.11 2.24"),
    "L03": ("版本 范围 原文 邻段", "索引核验依据", "存疑隔离", "2.11"),
    "L04": ("任务 本书依据 可变处 外查限制", "继续、先查或申请", "退发起方", "2.17 2.23 2.29"),
    "L05": ("匿名问题 候选与目录 排除范围 缺口 余量", "定选及原文范围", "撤例", "2.23 2.30"),
    "L06": ("问题 原文 已读范围 未解处", "分批交接", "回选例补读", "2.23 2.24"),
    "L07": ("疑点 双方材料 事件前后 独立构想 修改边界", "成对依据与处置", "补证重核", "2.35"),
    "L08": ("外部原文 ?阅读问题 本书现场 任务", "沿原岗", "撤例重审", "2.7"),
    "I01": ("委托版 责任段 ?表头 邻段 ?关联附件", "逐段候选引证", "回责任段", "3.3"),
    "I02": ("候选与原句 关系目录 修订证据 ?重叠提及", "归并与未决", "隔离歧义", "3.3 3.9"),
    "I03": ("范围 委托原段 ?表头", "独读核验", "回原岗", "3.5"),
    "I04": ("委托 ?示例 核准条目 未定项 公开范围", "故事意图和声音", "撤回重拟", "3.6"),
    "P01": ("范围 委托 意图 开场 条件 责任清单", "全书与卷草案", "退回覆盖检查", "3.16 3.22"),
    "P02": (
        "范围 委托 意图 前态 候选 修改边界 依赖试算",
        "逐项计划核验",
        "退规划或取证",
        "3.16 3.60",
    ),
    "P03": (
        "范围 全书计划 开篇或交接 关系与所知 期限 篇幅 保留项",
        "卷与近期行动",
        "回卷规划",
        "3.31",
    ),
    "P04": ("父问题 依据 设计 专项目录 余量", "任务拆分决定", "拒绝建图", "3.37 3.39"),
    "P05": ("父问题 修改范围 本书依据 前置结果 交付要求", "专项设计与条件", "退父项", "3.41"),
    "P06": ("问题 边界 子项版本与结果 待证处 保留项", "合并与回传", "回父规划", "3.39"),
    "P07": (
        "章位 起点 委托 卷计划 前情 称谓与所知 期限 修改范围 后文",
        "章计划与逐场待决列表",
        "退回核查",
        "3.59 3.60",
    ),
    "P08": (
        "起点 声音 称谓 视角 必要行动 新消息与来源 可变处 篇幅 停点",
        "公开任务或缺项",
        "退章计划",
        "3.61",
    ),
    "P09": (
        "层级 委托 意图 起点 硬边界 匿名双案",
        "单一选择及两案依据",
        "回可行性或来源核验",
        "3.21",
    ),
    "A01": ("选择范围 硬条件 起止 视角 共同清单 比较约定", "原意或比较项", "结束该支", "3.35.1"),
    "A02": (
        "共同处境 硬条件 许可范围 共用原段 匿名两案 ?可比经历",
        "差别、取舍与试写建议",
        "复核原案",
        "3.35.1",
    ),
    "W01": (
        "用途 接收端 双时点 完整拟发件 既发材料 限制 私有依据",
        "逐件批准决定",
        "回发布方",
        "3.61 3.71.1",
    ),
    "W02": ("题号 视角 双时点 依据 查询清单 ?结果 余量", "充分、未知或续查", "未决转取证", "3.66"),
    "W03": (
        "公开任务 视角 接缝 问题别号与动作 原句 回执 余额 全局决定",
        "单选及条件字段",
        "退原发布方",
        "3.71 3.71.1 4.13",
    ),
    "W04": ("任务 叙述 现场 ?规则 ?本书原段 接缝", "连续正文", "退当前场", "1.8#2 3.67 3.75 3.79"),
    "W05": (
        "任务 视角 共同上下文 匿名片段 所知 悬念",
        "甲、乙、均可或复核",
        "回候选核验",
        "3.78 3.104",
    ),
    "W06": ("委托 邻段 疑点 ?语气依据", "保留、试改或核验", "回候选核验", "3.101"),
    "V01": (
        "任务 前态 未完 候选原段 责任区间 字段表",
        "覆盖、变化、待辨和未完",
        "重提受影响区间",
        "3.85 3.86 3.88 3.89",
    ),
    "V02": ("模式 责任目录 原文 视角 前态", "候选裁定及证据", "补证或定点返修", "3.81 3.99 3.100"),
    "V03": ("旧记录或漏项 修订 实体 相关原段 时点 依赖", "记忆复核", "隔离受影响项", "3.107"),
    "V04": ("问题 视角 修改范围 通过条件 待换原文或原意 接缝", "替换原文", "撤回改稿", "3.104"),
    "V05": ("题名范围 委托 可见时点 称谓与意象 目录", "单一题名", "重拟或序号", "3.124"),
    "V06": (
        "问题 类型 相关原段 边界 视角 时点 前态",
        "单题证据复核",
        "回候选或定稿核验",
        "3.98 3.98#2",
    ),
    "F01": (
        "已锁版本 原句 委托与期限 清单 可改项 保留项",
        "逐项处置与可否续写",
        "退复核",
        "3.110 3.113",
    ),
    "F02": (
        "卷范围 章序 定稿 修订 目标 证据 末场 剩余责任",
        "卷末交接",
        "补组或核误记",
        "3.119 3.120",
    ),
    "F03": ("结局要求 期限 承诺 现状 末场 余量 披露 ?专项结论", "收束可行性", "暂停签发", "3.121"),
    "F04": ("终章许可 委托 兑现证据 承诺 终章候选 实际规模", "终章裁定", "撤销许可", "3.121"),
    "F05": ("要求原话 候选清单 章序 题名 定稿 公开与覆盖", "逐条最终裁定", "暂停交付", "3.124"),
}
_SPECIAL = (
    "处境与经历",
    "双向经历与称谓",
    "制度例外与约束",
    "各方目标与资源",
    "各时点披露与真相",
    "各线时序与行程",
    "后果与获知途径",
    "结局约束与余量",
)
for i, slot in enumerate(_SPECIAL, 1):
    _RULES[f"S{i:02d}"] = (slot, "随专项交付", "退专项", "3.41")

# A named mode adds required inputs or replaces the default response. An empty
# tuple inherits the base slots. Unlisted cards have exactly one "main" round.
_MODES = {
    "F02": {"main": (), "batch": (), "merge": ("分组证据", "")},
    "F05": {"main": (), "merge": ()},
    "I03": {"independent": (), "compare": ("候选与归并 独读记录 待核项", "对照结论")},
    "I04": {"main": (), "batch": (), "merge": ("分批记录 关键原段", "")},
    "L02": {"main": (), "merge": ("来源标签 已核场景", "")},
    "L03": {"initial": (), "verify": ("初读结果 候选索引", "索引复核")},
    "L05": {"gather": ("", "单次查找、扩读或结束"), "select": ()},
    "L06": {
        "batch": (),
        "merge": ("目录 前后依据", "汇合依据与缺口"),
        "stop": ("停读问句", "已证、可选去向与回读位置"),
        "contrast": ("对照问句 初读结果", "仍成立、新增依据、受影响者与连读范围"),
    },
    "L07": {"main": (), "plan": (), "book": ()},
    "P01": {"main": (), "merge": ("分段计划", ""), "alternate": ("问题", "独立乙案"), "replan": ()},
    "P02": {
        "main": (),
        "book": (),
        "volume": (),
        "chapter": ("待决项核验别号", ""),
        "closing": (),
        "replacement": (),
    },
    "P03": {
        "main": (),
        "alternate": ("问题", "独立乙案"),
        "rolling": ("", "完整六栏，近期行动仅列缺位"),
        "replan": (),
    },
    "P05": {"main": (), "merge": ("本案", "")},
    "P07": {
        "main": (),
        "compare": ("共同清单 比较要求", "章计划、比较项与逐场待决列表"),
        "merge": ("本案 获准变化或阅读材料", ""),
    },
    "P08": {"main": (), "trial": ()},
    "V01": {"main": (), "scene": (), "merge": ()},
    "V02": {
        "main": (),
        "independent": (),
        "compare": ("必核项 硬条件 披露 许可 实际变化", ""),
        "batch": (),
        "trial": (),
        "escalated": (),
    },
    "V04": {"main": (), "trial": ()},
    "V05": {"volume": (), "chapter": ()},
    "V06": {"main": (), "review": ("首轮记录", "")},
    "W01": {"main": (), "combined": (), "title": ()},
    "W02": {"main": (), "review": ("实收结果", "")},
    "W03": {"main": (), "revision": ()},
    "W04": {"main": (), "continue": (), "trial": ()},
    "W05": {"revision": ("试改疑点", ""), "trial": ()},
}
# B03 may request exactly one action. No dedicated decision is wrapped in B03.
_READ = ("回读原段",)
_BOOK = ("查本书", *_READ)
_DESIGN = (*_BOOK, "申请子任务")
_TOOLS = {
    **{k: _READ for k in ("I03", "I04", "W01")},
    **{k: _BOOK for k in ("P02", "P06", "V02", "V03", "V06", "F01", "F02", "F03", "F04", "F05")},
    **{k: ("扩读原作",) for k in ("L02", "L03")},
    **{k: _DESIGN for k in ("P01", "P03", "P05", "P07")},
    **{k + ".after": (*_DESIGN, "请求范例") for k in ("P01", "P03", "P05", "P07")},
    "P01.alternate": _DESIGN,
    "P03.alternate": _DESIGN,
}
_MODES["B03"] = dict.fromkeys(_TOOLS, ())
_EXTERNAL = {
    "P01.alternate": "required",
    "P03.alternate": "required",
    "P05.merge": "required",
    "P07.merge": "allowed",
}
_DECISIONS = {"B03", "P04", "L04", "W02", "W03"}
_TEXT = {"V04", "V05", "W04"}


def _kind(code, mode):
    if code in ("B01", "B02"):
        return "prefix"
    if code.startswith("S") or code == "L08":
        return "attachment"
    if code == "B04":
        return "repair"
    if code in _TEXT:
        return "text"
    return "decision" if code in _DECISIONS or (code == "L05" and mode == "gather") else "work"


def rounds(cards):
    require(cards.keys() == _RULES.keys(), "missing_card")
    for code, card in cards.items():
        targets = card.targets
        for mode, delta in _MODES.get(code, {"main": ()}).items():
            key = RoundKey(code, mode)
            kind = _kind(code, mode)
            inputs, output, failure, tables = _RULES[code]
            label = f"{code}.{mode}"
            more, override = delta or ("", "")
            words = (inputs + " " + more).split()
            required = tuple(w for w in words if not w.startswith("?"))
            optional = tuple(w[1:] for w in words if w.startswith("?"))
            if code == "B03":
                actions = _TOOLS[mode]
            elif label == "L05.gather":
                actions = ("查范例", "扩读原作")
            elif code == "W02":
                actions = _BOOK
            else:
                actions = ()
            endpoint = route(code, mode, kind) if kind in {"decision", "work", "text"} else None
            yield Round(
                key,
                kind,
                required,
                optional,
                override or output,
                failure,
                tuple(tables.split()),
                targets["协议"],
                targets["接线"],
                endpoint,
                actions,
                _EXTERNAL.get(label, "allowed" if code == "W04" else "never"),
            )
    for code, mode, owner in (("P07", "trial", "J05"), ("P02", "pair", "J06")):
        yield Round(
            RoundKey(code, mode, 2),
            "reserved",
            (),
            (),
            "待协议接线",
            "禁派",
            (),
            owner,
            owner,
            None,
        )


def check_catalog(cards, tables, specs=None, consumers=None):
    expected = {}
    for spec in rounds(cards):
        require(spec.key not in expected, "duplicate_round")
        expected[spec.key] = spec
    if specs is None:
        specs = expected.values()
    consumers = consumers or {}
    seen = set()
    for spec in specs:
        require(spec.key in expected and spec.key not in seen, "unknown_or_duplicate_round")
        seen.add(spec.key)
        require(all(ref in tables for ref in spec.tables), "missing_condition_table")
        require(
            not spec.enabled or (spec.route and callable(consumers.get(spec.key))),
            "missing_consumer",
        )
        require(spec == expected[spec.key], "unapproved_round")
    require(
        seen == expected.keys() and set(consumers) == {k for k, v in expected.items() if v.enabled},
        "missing_round",
    )
    return expected
