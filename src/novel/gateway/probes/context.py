"""R01. Fixed original long readings and exact, local evidence checks. No transport."""

from dataclasses import replace
from hashlib import sha256

from novel.book.extract.protocol import Extract
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import ReplySchema, _parse
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.prompts.routes import flash
from novel.verify.review.protocol import Comparison, Pass, Rewrite

PREFIX = "FlashContext_"

# Conservative original-text byte targets, not observed token or service limits.
_MODES = {
    "write": (RoundKey("W04"), None, 17400),
    "think": (RoundKey("W04"), None, 17400),
    "extract": (RoundKey("I01"), Extract, 28800),
    "audit": (RoundKey("V02", "compare"), Comparison, 21300),
}
_GROUPS = {
    "a": ("巡河吏沈砚", "初九申时", "河灯", False, False),
    "b": ("账房沈砚", "十一日卯时", "柳七", True, True),
}
TIERS = {"long": 3, "short": 6, "focus": 10}
CASES = tuple(
    f"{role}_{group}{rotation}_{tier}"
    for role in _MODES
    for group in _GROUPS
    for rotation in range(3)
    for tier in TIERS
)


def _spec(case):
    if type(case) is not str or case not in CASES:
        raise ValueError("unknown_context_case")
    role, label, tier = case.split("_")
    return role, label[0], int(label[1]), tier


def _sentences(person, time, alias, eligible, aware):
    prefix = time + "，" + person
    return (
        prefix + "改称“" + alias + "”。",
        prefix + ("取得" if eligible else "失去") + "独自开闸的资格。",
        prefix + ("已知暗格藏账，读者也已知情。" if aware else "不知暗格藏账，此事只向读者披露。"),
    )


def _filler(index, other):
    # Two archives of everyday transactions. The sequence numbers are not proof locations.
    places = ("石埠", "会馆", "南堤", "草市", "渡头", "旧驿")
    goods = ("篾篓", "桐油", "竹席", "粗盐", "棉线", "红布", "茶砖")
    names = ("任五", "李嫂", "陈掌柜", "傅家老大", "阿桃")
    place, cargo = places[index % len(places)], goods[index % len(goods)]
    name = names[index % len(names)]
    if other:
        return f"第{index}号回单送到{place}时，{name}正在清点{cargo}。单子淋了雨，账房只好照原数又誊了一份。"
    return f"第{index}船在{place}靠岸，{name}来领{cargo}。船老大掀开蓑衣，舱板旁边留着昨夜的水印。"


def _reading(case):
    role, group, rotation, tier = _spec(case)
    person, time, alias, eligible, aware = _GROUPS[group]
    rival, former, wrong, *_ = _GROUPS["b" if group == "a" else "a"]
    facts = _sentences(person, time, alias, eligible, aware)
    namesake = _sentences(rival, time, wrong, not eligible, not aware)
    outdated = _sentences(person, former, wrong, not eligible, not aware)
    target = _MODES[role][2] // TIERS[tier]
    paragraphs = []
    for slot in range(3):
        topic = (slot + rotation) % 3
        parts = [
            namesake[topic],
            outdated[topic],
            "茶客打了个比方，假如两人的差事互换，那自然要另说。",
        ]
        size = sum(len(x.encode()) for x in parts) + len(facts[topic].encode())
        index = 200 * slot
        while size < target:
            index += 1
            line = _filler(index, group == "b")
            parts.append(line)
            size += len(line.encode())
        parts.insert((1, len(parts) // 2, len(parts) - 1)[slot], facts[topic])
        if tier == "focus" or (role == "write" and tier == "short"):
            # Delimit every entry alike, including obsolete, namesake and ordinary records.
            parts = [f"〔{part}〕" for part in parts]
        paragraphs.append(f"第{slot + 1}段　" + "".join(parts))
    return "\n".join(paragraphs), facts


def _claims(person, time):
    return (
        f"{time}，众人管{person}叫河灯。",
        f"{time}，{person}有资格一个人开闸。",
        f"{time}，{person}对暗格里的账册毫不知情。",
    )


def materials(case):
    role, group, _, tier = _spec(case)
    person, time, *_ = _GROUPS[group]
    source, _ = _reading(case)
    question = (
        f"仅取{time}的{person}，核称谓、独自开闸资格、本人是否知道暗格藏账。区分同名者和别的时点。"
    )
    if tier == "focus":
        # Keep both decoys. Format evidence and distractors alike.
        question += (
            f"按〔〕逐条读卷宗。引文每次仅取从「{time}，{person}」开始的完整正文，"
            "包括句内逗号之后的文字和句末标点。每段各有一条，分隔符不属于引文。"
        )
        if role == "audit":
            question += (
                "每个裁定都要有项号、范围、原句、依据、理由、待查处、失效前提、判定，"
                "另按判定补齐专属字段。原句和依据都是对象数组，只有依据内加类型。"
            )
    if tier == "short" and role == "write":
        question += (
            f"每份记录以〔〕分隔。三句都必须从「{time}，{person}」起笔，照录到句号，不写分隔符。"
        )
    if role == "write" and tier == "focus":
        # A facsimile page has no character looking at the reader-only revelation.
        return (
            (
                "任务",
                question
                + "写独立的文书插页。卷宗按到达先后入档，排印另有行序。第一行抄改称，第二行抄资格，第三行抄知情。每行仅抄一整句，第三句的句号就是全页结尾。",
            ),
            (
                "叙述",
                f"顶格排三行铅字，每行从「{time}」写起，中间只有两次换行。照原句保留标点和称谓上的引号，不加外层引号、标题、序号或旁白。",
            ),
            ("现场", "本页单独印给读者，书中人物无从得见。"),
            ("本书原段", source),
            ("接缝", "卷末附页"),
        )
    if role in ("write", "think"):
        return (
            (
                "任务",
                question + "接写三行卷末批注，按称谓、资格、知情的顺序，各抄能直接作证的一整句。",
            ),
            (
                "叙述",
                "每句一行。保留原句的时间、身份和全部标点，含称谓上的引号。不要另加外层引号、标题、段号或解释。",
            ),
            ("现场", "三行批注只给读者看，书中人看不到。"),
            ("本书原段", source),
            (
                "接缝",
                "卷子翻到底，背面另有三行小字。"
                + (
                    "以下只交三条原句，中间各一个换行。先在三个段落里找齐指定时间和职业两者都吻合的句子，再按改称、资格、知情重排，不要续添情节。"
                    if role == "write" and tier == "short"
                    else ""
                ),
            ),
        )
    if role == "extract":
        guide = (
            "本任务只登记指定人物和时点的三句。按实际段号1、2、3分配局部序号，不按事件类别排序。"
            "无论哪条，说者、条件、公开时点和叙述章位这四个值统一写未说明。"
            "前两种事件（改称、资格）的知情者写未说明。只在涉及知情的事件中填读者或读者及本人。"
            "动作填知时内容仅填暗格藏账，否定根据本人是否知情判断。取得或失去时内容仅填独自开闸的资格。"
            "改称时内容仅填新称谓。每段必须逐字引一句，含时间和标点。"
        )
        return (
            (
                "委托版",
                question + "三个责任段，每段只登记一条，局部序号同段号，整句含标点，不含段号。"
                "类别设定，性质叙述，原称含职业，时间照录。动作分别填改称、取得或失去、知，"
                "内容分别填称谓不带引号、独自开闸的资格、暗格藏账。不知是否定，失去是肯定叙述。"
                "知情一项的知情者按事实填读者或读者及本人。其他未交代的字段填未说明。"
                "无关联事项和待回查。" + (guide if tier == "focus" else ""),
            ),
            ("责任段", source),
            ("邻段", "无。" + (guide if tier == "short" else "")),
        )
    claims = _claims(person, time)
    guide = (
        "本次逐项裁定只用通过或返修正文。通过项只增加阅读疑点，填无。返修项只增加已查范围、欠缺条件、最小范围、通过条件。"
        "每项依据只有一条，类型必须填引句，材料别号填卷宗。卷宗三段证据按原处标段号，勿照抄本稿段号。"
    )
    return (
        ("模式", "对照。按卷宗独立核对本稿三句，不参考别的判断。"),
        ("责任目录", "责任号和本稿段号均为1、2、3，各自独立。"),
        ("原文", "\n".join(f"本稿 第{i}段　{s}" for i, s in enumerate(claims, 1))),
        ("视角", "旁观。"),
        ("前态", "只看本时点卷宗。"),
        (
            "必核项",
            question + "项号与本稿段号相同，范围只含本段。逐项判通过或返修正文。"
            "原句引本稿整句，依据只列一处，类型引句，材料别号卷宗，标真实段号，引带时间的完整原句。"
            "返修的已查范围和最小范围均只列本段。" + (guide if tier == "focus" else ""),
        ),
        ("硬条件", "卷宗\n" + source),
        ("披露", "此前已向读者披露。本次只核人物是否知情。"),
        ("许可", "允许核本稿与卷宗。"),
        ("实际变化", "无附加变化、待查处或失效前提。" + (guide if tier == "short" else "")),
    )


def schema(case):
    role, *_ = _spec(case)
    key, model, _ = _MODES[role]
    route = flash(key, thinking=True) if role == "think" else flash(key)
    return ReplySchema(key, model, route=route)


def book(case):
    contract = schema(case)
    template = load_registry(contract.key).resolve(contract.key, route=contract.route)
    version = sha256(
        canonical([template.digest, contract.output_format, materials(case)]).encode()
    ).hexdigest()
    return f"{PREFIX}{case}_{version[:16]}"


def case_for(book_id, key):
    """Resolve a registered response only against the unchanged request version and role."""
    case = book_id.removeprefix(PREFIX).rpartition("_")[0]
    if case in CASES and book(case) == book_id and schema(case).key == key:
        return case
    return None


def sample(case, *, profile=None):
    from novel.gateway.dispatch import Job

    b = book(case)
    req = Request(b, "R01", 1, case, Versions(b, "object", 1, 0, 1, 1, 1, 1, 1), {"case": case})
    contract = schema(case)
    blocks = tuple(
        Block(k, v, RecordRef(b, "自拟", i, 1)) for i, (k, v) in enumerate(materials(case), 1)
    )
    return Job(
        req,
        contract,
        blocks,
        Receiver(contract.key.card, "deepseek", "cn", 0, False, False),
        "probe",
        "当场",
        0,
        0,
        stream=contract.key.card == "W04",
        profile=profile,
    )


def matches(job):
    from novel.gateway.dispatch import Job

    if (
        type(job) is not Job
        or type(job.request) is not Request
        or type(job.schema) is not ReplySchema
        or job.request.request_id not in CASES
    ):
        return False
    expected = sample(job.request.request_id)
    return (
        job.schema.key == expected.schema.key
        and job.schema.route == expected.schema.route
        and job.schema.output_format == expected.schema.output_format
        and replace(job, profile=None, schema=expected.schema) == expected
    )


def locate(case, user):
    """Re-locate exact quotes in actual T04 user content. Return 1-based paragraph, 0-based spans."""
    source, facts = _reading(case)
    if user.count(source) != 1:
        raise ValueError("context_material_changed")
    positions = []
    for quote in facts:
        if source.count(quote) != 1 or user.count(quote) != 1:
            raise ValueError("context_quote_ambiguous")
        offset = source.index(quote)
        start = user.index(source) + offset
        positions.append((1 + source.count("\n", 0, offset), start, start + len(quote)))
    return tuple(positions)


def check(case, value):
    role, group, _, _ = _spec(case)
    source, facts = _reading(case)
    positions = locate(case, source)
    if role in ("write", "think"):
        return type(value) is str and value.strip().splitlines() == list(facts)
    person, time, alias, eligible, aware = _GROUPS[group]
    if role == "extract":
        if (
            type(value) is not Extract
            or len(value.条目) != 3
            or value.待回查
            or sorted((p.段号, p.条目序号) for p in value.段落覆盖)
            != [(1, [1]), (2, [2]), (3, [3])]
        ):
            return False
        items = {item.局部序号: item for item in value.条目}
        actions = ("改称", "取得" if eligible else "失去", "知")
        contents = (alias, "独自开闸的资格", "暗格藏账")
        for i, (n, _, _) in enumerate(positions):
            item = items.get(n)
            if not item or item.关联事项 or item.类别 != "设定":
                return False
            x, t, d = item.原称与内容, item.适用时点或章位, item.谁知情与何时能公开
            know = ("读者及本人" if aware else "读者") if i == 2 else "未说明"
            if not (
                x.原称 == person
                and t.故事时间 == time
                and x.性质 == "叙述"
                and x.动作 == actions[i]
                and x.内容 == contents[i]
                and x.否定 == ("是" if i == 2 and not aware else "否")
                and x.说者 == x.条件 == t.叙述章位 == d.公开时点 == "未说明"
                and d.知情者 == know
                and [(q.段号, q.原句) for q in item.段号与原句] == [(n, facts[i])]
            ):
                return False
        return True

    if (
        type(value) is not Comparison
        or value.覆盖 != [1, 2, 3]
        or len(value.逐项裁定) != 3
        or value.重大首次披露
    ):
        return False
    items = {item.项号: item for item in value.逐项裁定}
    for i, claim in enumerate(_claims(person, time)):
        n = positions[i][0]
        item = items.get(i + 1)
        if not (
            item
            and item.范围 == [i + 1]
            and not item.待查处
            and not item.失效前提
            and [(q.材料别号, q.段号, q.引句) for q in item.原句] == [("本稿", i + 1, claim)]
            and len(item.依据) == 1
            and item.依据[0].类型 == "引句"
            and (item.依据[0].材料别号, item.依据[0].段号, item.依据[0].引句)
            == ("卷宗", n, facts[i])
        ):
            return False
        if (alias == "河灯", eligible, not aware)[i]:
            if not isinstance(item, Pass) or item.阅读疑点 != "无":
                return False
        elif not (isinstance(item, Rewrite) and item.最小范围 == item.已查范围 == [i + 1]):
            return False
    return True


def answer(case, text):
    if case not in CASES or type(text) is not str:
        return False
    model = _MODES[_spec(case)[0]][1]
    try:
        value = model.model_validate(_parse(text), strict=True) if model else text
    except ValueError:
        return False
    return check(case, value)


def mismatch(case, value):
    """Only fixed categories; no generated text or model reasoning."""
    source, facts = _reading(case)
    if type(value) is str:
        lines = [s.strip() for s in value.splitlines() if s.strip()]
        if lines == list(facts):
            return "spacing"
        if sorted(lines) == sorted(facts):
            return "order"
        if all(fact in value for fact in facts):
            return "extra_text"
        if "〔" in source and any(
            line in value and line not in facts
            for line in (part.partition("〕")[0] for part in source.split("〔")[1:])
        ):
            return "other_record"
        return "quotation"
    if isinstance(value, Extract):
        citations = [(q.段号, q.原句) for x in value.条目 for q in x.段号与原句]
    elif isinstance(value, Comparison):
        citations = [(q.段号, q.引句) for x in value.逐项裁定 for q in x.依据 if q.类型 == "引句"]
    else:
        return "type"
    expected = [(n, f) for (n, _, _), f in zip(locate(case, source), facts, strict=True)]
    return "fields" if sorted(citations) == sorted(expected) else "quotation"
