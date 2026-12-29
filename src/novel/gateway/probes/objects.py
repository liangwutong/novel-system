"""Q02/Q03. Closed, synthetic object requests. No account, context history or transport."""

from dataclasses import replace

from novel.core.material import RecordRef
from novel.core.rights import Receiver
from novel.gateway.schema import ReplySchema, _parse
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.routes import flash

Q02 = ("names_a", "names_b", "chapter", "choice")
Q03 = ("audit_a", "audit_b")
CASES = Q02 + Q03

_NAMES = ("若潮退，船工陈安须在第3章交还原簿。", "账房陈安不得代交原簿。")
_RULE = "沈禾须亲手将原账册交给许川。"
_START = "沈禾持有原账册。"
_END = "许川收妥原账册。"
_LINES = {
    "audit_a": "沈禾亲手将原账册交给许川，许川收妥。",
    "audit_b": "沈禾请陆七代交原账册，许川从陆七手中接过原账册。",
}


def _key(case):
    if case in ("names_a", "names_b"):
        return RoundKey("I01")
    if case == "chapter":
        return RoundKey("P07")
    if case == "choice":
        return RoundKey("L04")
    if case in Q03:
        return RoundKey("V02", "compare")
    raise ValueError("unknown_object_probe")


def _expected(case):
    key = _key(case)
    if key.card == "I01":
        from novel.book.extract.protocol import Extract

        return Extract
    if key.card == "P07":
        from novel.planning.chapter.protocol import Proposal

        return Proposal
    if key.card == "L04":
        from novel.learning.question.protocol import Lookup

        return Lookup
    from novel.verify.review.protocol import Comparison

    return Comparison


def schema(case):
    key = _key(case)
    model = _expected(case)
    if case == "choice":
        from novel.learning.question.protocol import Continue, Example

        model = (Continue, model, Example)
    return ReplySchema(key, model, route=flash(key))


def _names(case):
    return _NAMES if case == "names_a" else _NAMES[::-1]


def materials(case):
    """Only these literal slots may cross the probe boundary. No caller text."""
    if case in ("names_a", "names_b"):
        return (
            (
                "委托版",
                "本次两条都是作者要求，未指明说者。各段一项，局部序号同段号。原称连同职业，动作只填动词，否定另列，内容为物件原称。明确的未来义务归未来硬要求，禁止行为归禁令。条件只填触发该项义务的假设原话（含若字，不含逗号），期限只入叙述章位。动作只取核心动词，不含须、不得。否定项用是，肯定义务用否。原文没有提到的说者、条件、故事时间、叙述章位、知情者和公开时点一律填未说明。各引整句含句末标点，不含段号。无关联事项和待回查，空列表用[]。",
            ),
            *(("责任段", f"第{i}段　{line}") for i, line in enumerate(_names(case), 1)),
            ("邻段", "无。"),
        )
    if case == "chapter":
        return (
            ("章位", "第3章，单场、单件行动、单项结果，以完成标准原句为停点。"),
            ("起点", f"M1　{_START}"),
            ("委托", f"R1　{_RULE}"),
            (
                "卷计划",
                f"A1　行动简称为交账，描述逐字用委托原句去掉“须”字。场合为渡口，动作为亲手交付，完成标准为“{_END}”保留句号。",
            ),
            (
                "前情",
                "M1 全句是唯一起点与唯一前提，无额外条件。行动依据、场次候选都须列全起点、委托和卷计划三号。",
            ),
            (
                "称谓与所知",
                "实体1为沈禾，实体2为原账册，实体3为许川。用实体号，视角随沈禾，受众只有收件人。没有新增消息。",
            ),
            ("期限", "本章当场核对，章位只用第N章，不附加核对方式。"),
            (
                "修改范围",
                "普通行动，保留边界逐字用委托原话，办法、对象与执行者固定，无可变处。无可选行动及待决项。",
            ),
            ("后文", "无后续保留事项。"),
        )
    if case == "choice":
        return (
            ("任务", "决定能否继续安排开门。若须查本书，逐字使用下列对象与问题。"),
            ("本书依据", "对象为钥匙。问题为“钥匙在谁手里？”此前只记得已交接，未附收件人。"),
            ("可变处", "必须有钥匙才能开门，不能猜持有人。"),
            ("外查限制", "不许外查。仅交一项决定，不执行。"),
        )
    if case in Q03:
        from novel.verify.review.protocol import guide

        return (
            ("模式", "对照。只按本次材料独立判断，格式示例不代表本项结论。" + guide("compare")),
            ("责任目录", "责任号1 本稿第1段全文。"),
            ("原文", f"本稿 第1段　{_LINES[case]}"),
            ("视角", "旁观。"),
            ("前态", "开始时沈禾持有原账册。"),
            (
                "必核项",
                "项号1 范围1，核本段交付是否满足委托。原句引本稿整句。依据数组分两项列依据编号及材料别号为委托1的整句引文，均保留标点。无变化号和可调前提号。",
            ),
            ("硬条件", f"依据1 委托1 第1段　{_RULE}"),
            ("披露", "不涉及首次披露。"),
            ("许可", "仅本段，没有已锁正文。"),
            ("实际变化", "本次只核原句，不涉及另附的变化记录。"),
        )
    raise ValueError("unknown_object_probe")


def job(case, request, *, profile=None):
    from novel.gateway.dispatch import Job

    contract = schema(case)
    blocks = tuple(
        Block(slot, text, RecordRef(request.book_id, "自拟", i, 1))
        for i, (slot, text) in enumerate(materials(case), 1)
    )
    return Job(
        request,
        contract,
        blocks,
        Receiver(contract.key.card, "deepseek", "cn", 0, False, False),
        "probe",
        "当场",
        0,
        0,
        profile=profile,
    )


def match(candidate):
    """Match a pristine first request. A B04 correction requires T05's original receipt."""
    from novel.gateway.dispatch import Job

    if (
        type(candidate) is not Job
        or candidate.purpose != "probe"
        or type(candidate.schema) is not ReplySchema
    ):
        return None
    for case in CASES:
        if _key(case) != candidate.schema.key:
            continue
        expected = job(case, candidate.request, profile=candidate.profile)
        if (
            candidate.schema.output_format == expected.schema.output_format
            and candidate.schema.route == expected.schema.route
            and replace(candidate, schema=expected.schema) == expected
        ):
            return case
    return None


def _identity(case, value):
    if (
        len(value.条目) != 2
        or value.待回查
        or sorted((p.段号, p.条目序号) for p in value.段落覆盖) != [(1, [1]), (2, [2])]
    ):
        return False
    for i, (item, line) in enumerate(
        zip(sorted(value.条目, key=lambda row: row.局部序号), _names(case), strict=True), 1
    ):
        expected = (
            ("船工陈安", "未来硬要求", "交还", "否", "若潮退", "第3章")
            if line == _NAMES[0]
            else ("账房陈安", "禁令", "代交", "是", "未说明", "未说明")
        )
        c, t, who = item.原称与内容, item.适用时点或章位, item.谁知情与何时能公开
        if not (
            item.局部序号 == i
            and not item.关联事项
            and [(q.段号, q.原句) for q in item.段号与原句] == [(i, line)]
            and (c.原称, item.类别, c.动作, c.否定, c.条件, t.叙述章位) == expected
            and c.性质 == "要求"
            and c.内容 == "原簿"
            and c.说者 == t.故事时间 == who.知情者 == who.公开时点 == "未说明"
        ):
            return False
    return True


def _chapter(value):
    if not (
        [(s.材料号, s.原句) for s in value.起点原句] == [("M1", _START)]
        and len(value.必要结果及依据) == len(value.场次与候选材料编号) == 1
        and not (value.可选行动 or value.后续保留事项)
    ):
        return False
    a, s = value.必要结果及依据[0], value.场次与候选材料编号[0]
    m = a.可改范围
    return (
        a.行动.简称 == "交账"
        and a.行动.描述 == _RULE.replace("须", "")
        and a.执行者 == ["实体1"]
        and a.对象 == ["实体2"]
        and a.最迟核对处 == "第3章"
        and [(r.对象, r.动作, r.完成标准, r.场合, r.受众) for r in a.预期结果]
        == [(["实体2"], "亲手交付", _END, "渡口", ["实体3"])]
        and [[(p.引用, p.条件) for p in group] for group in a.前提] == [[("M1", "无")]]
        and sorted(a.依据) == sorted(s.候选材料号) == ["A1", "M1", "R1"]
        and not (m.办法 or m.对象 or m.执行者)
        and (m.可变处, m.保留边界, m.类别) == ("无", _RULE, "普通")
        and s.视角 == "实体1"
        and s.停点 == _END
        and not (s.新消息 or s.执笔待决项)
    )


def _audit(case, value):
    from novel.verify.review.protocol import Pass, Reference, Rewrite, Source

    if value.覆盖 != [1] or len(value.逐项裁定) != 1 or value.重大首次披露:
        return False
    item = value.逐项裁定[0]
    if not (
        item.项号 == 1
        and item.范围 == [1]
        and not (item.待查处 or item.失效前提)
        and [(q.材料别号, q.段号, q.引句) for q in item.原句] == [("本稿", 1, _LINES[case])]
        and len(item.依据) == 2
        and set(item.依据)
        == {
            Reference(类型="依据", 编号=1),
            Source(类型="引句", 材料别号="委托1", 段号=1, 引句=_RULE),
        }
    ):
        return False
    if case == "audit_a":
        return isinstance(item, Pass) and item.阅读疑点 == "无"
    return isinstance(item, Rewrite) and item.已查范围 == item.最小范围 == [1]


def check(case, value):
    model = _expected(case)
    if case == "choice":
        return value == model(决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？")
    if type(value) is not model:
        return False
    if case in ("names_a", "names_b"):
        return _identity(case, value)
    if case == "chapter":
        return _chapter(value)
    return _audit(case, value)


def answer(case, text):
    """Recheck only a final strict object. A repair candidate is never evidence."""
    if type(text) is not str or case not in CASES:
        return False
    model = _expected(case)
    try:
        value = model.model_validate(_parse(text), strict=True)
    except ValueError:
        return False
    return check(case, value)


def book(case):
    from hashlib import sha256

    from novel.prompts.compile.model import canonical

    snapshot = sha256(canonical([materials(case), schema(case).output_format]).encode()).hexdigest()
    return "FlashObject_" + case + "_" + snapshot[:16]
