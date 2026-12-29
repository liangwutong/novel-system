"""Initial assertions have immutable source-level identities, independent of their entity IDs."""

import re
from dataclasses import dataclass

from novel.book.intent import Plan as Intent

UNKNOWN = "未说明"
STANCE = {"听闻", "采信", "存疑", "否认"}
NOW = {
    "立即公开",
    "开篇前",
    "开篇",
    "开场",
    "可公开",
    "始终公开",
    "开篇公开",
    "开篇即可公开",
    "开场公开",
    "开场即可公开",
    "全书公开",
}


@dataclass(frozen=True)
class Record:
    id: int
    candidate: int
    category: str
    kind: str
    state: str
    subject: int | None
    target: int | None
    speaker: int | None
    name: str
    action: str
    content: str
    speaker_name: str
    nature: str
    negative: str
    activation: str
    story: str
    day: int | None
    position: str
    chapter: int | None
    disclosure: str
    visible_at: int | None
    access: str
    replaced_by: int | None


@dataclass(frozen=True)
class Entity:
    id: int
    kind: str


@dataclass(frozen=True)
class Mention:
    id: int
    record_id: int
    ordinal: int
    start: int
    end: int
    spelling: str
    listener: str
    occasion: str
    term: str
    identity: str


@dataclass(frozen=True)
class Knowledge:
    record_id: int
    person: int | None
    observer: str
    stance: str
    at_day: int | None

    def available(self, record: Record, chapter: int, day: int | None) -> bool:
        """A named observer is a planning hint until the reception is in scope."""
        if (
            not self.person
            or record.position != UNKNOWN
            and (record.chapter is None or record.chapter > chapter)
        ):
            return False
        if day is not None:
            return self.at_day is not None and self.at_day <= day
        # Without a story clock, only a known starting state is safe. A
        # disclosure date alone never grants the character knowledge.
        return record.story in ("开篇前", "开篇", "开场") or (
            record.story == UNKNOWN
            and (
                record.category in ("前史", "开场")
                or record.kind == "认知"
                and record.chapter is not None
            )
        )


@dataclass(frozen=True)
class Grant:
    record_id: int
    limit_count: int | None
    delegation: str
    exercises: tuple[int, ...]

    @property
    def remaining(self):
        return None if self.limit_count is None else self.limit_count - len(self.exercises)


@dataclass(frozen=True)
class Plan:
    receipt: str
    records: tuple[Record, ...]
    entities: tuple[Entity, ...]
    mentions: tuple[Mention, ...]
    choices: tuple[tuple[int, int], ...]
    knowledge: tuple[Knowledge, ...]
    grants: tuple[Grant, ...]
    conditions: tuple
    intent: Intent

    @property
    def intent_records(self):
        """Resolve I04 candidate references in this publication's formal ID space."""
        refs = {r.candidate: r.id for r in self.records}
        return {
            item.note.编号: tuple(refs[n] for n in item.note.对应候选) for item in self.intent.items
        }

    @property
    def unresolved(self):
        return tuple(r for r in self.records if r.state == "待证")


@dataclass(frozen=True)
class Scene:
    task_id: int
    records: tuple[int, ...]
    day: int | None = None
    speaker: str = UNKNOWN
    listener: str = UNKNOWN
    occasion: str = UNKNOWN
    term: str = UNKNOWN
    cutoff: int | None = None


@dataclass(frozen=True)
class Line:
    name: str
    action: str
    text: str


def coordinate(text, unit):
    if unit == "章" and text in NOW:
        return 0
    match = re.fullmatch(r"第([0-9]{1,18})" + unit, text)
    return int(match[1]) if match else None


def classify(item):
    """Only explicit, completed acts are eligible for a semantic ledger."""
    if item.类别 == "未来硬要求":
        return "要求", "待办"
    if item.类别 == "禁令":
        return "禁令", "生效"
    if item.类别 in ("偏好", "可选办法", "明确留白"):
        return item.类别, "参考"
    info = item.原称与内容
    if info.性质 == "人物说法":
        return "说法", "已核"
    if info.性质 != "叙述":
        return "未决", "待证"
    action = info.动作
    if action in STANCE | {"持有", "隶属", "授权", "行使", "承诺"}:
        if info.否定 != "否" or info.内容 == UNKNOWN:
            return "未决", "待证"
        if action in STANCE:
            return "认知", "已核"
        if action in ("持有", "隶属"):
            return "关系", "已核"
        if action == "承诺":
            return action, "待办"
        return action, "已核"
    return ("事件" if item.类别 == "前史" else "事实"), "已核"


def grant_terms(condition):
    limit = None
    delegation = "待证"
    if condition == UNKNOWN:
        return limit, delegation
    for token in re.split("[，,；;]", condition.strip().rstrip("。")):
        count = re.fullmatch(
            r"(?:限|最多|共|仅)([0-9]{1,18}|[一二三四五六七八九两])次", token.strip()
        )
        if count and limit is None:
            literal = count[1].replace("两", "二")
            limit = int(literal) if literal.isdecimal() else "零一二三四五六七八九".index(literal)
        elif token.strip() in {"不得转授", "禁止转授", "不可转授"} and delegation == "待证":
            delegation = "禁止"
        elif token.strip() in {"允许转授", "可转授"} and delegation == "待证":
            delegation = "允许"
        else:
            return None, "待证"
    return limit, delegation
