"""I01 candidates and their local, sentence-complete supporting quotations."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from novel.gateway.schema import StrictModel

from .materials import references

Text = Annotated[str, Field(pattern=r"\S")]
Number = Annotated[int, Field(ge=1, lt=2**63)]


class Content(StrictModel):
    原称: Text = Field(description="主体原称。授权填获权方，行使填实际行使者，不用后文真名代替。")
    说者: Text = Field(description="话语来源，授权填明确的授权人。未说明保留未说明。")
    性质: Literal["叙述", "人物说法", "假想", "例子", "要求", "未说明"]
    动作: Text = Field(
        description="逐项拆开。原句有依据时区分听闻、采信、存疑、否认、授权、行使、持有、隶属、承诺，逐字使用对应动词。行使不推出授权，听闻不推出采信。其他动作保留原义，不明处待回查。"
    )
    否定: Literal["是", "否", "未说明"]
    条件: Text = Field(description="保留期限、次数、能否转授及其他限制原话。未说明不补全。")
    内容: Text = Field(description="该动作的命题、事项或对象原称。不可可靠拆开的列入待回查。")


class Time(StrictModel):
    故事时间: Text = Field(
        description="事件在故事中发生的时间，有明示可用第N日、开篇前，其他保留原话，不编数字。"
    )
    叙述章位: Text = Field(
        description="叙述位置，明示时用第N章、开篇前。无确切位置保留原话或未说明。"
    )


class Disclosure(StrictModel):
    知情者: Text = Field(description="本时点获知者的原称，传闻、推测与事实分开，不外推到同伴。")
    公开时点: Text = Field(
        description="允许向读者公开的最早章位或条件。仅有明确依据时用第N章或开篇前，未说明不默认为已公开。"
    )


class Relation(StrictModel):
    首项: Text
    次项: Text
    关系: Literal["取值", "差值", "先于"]
    下界: Text
    上界: Text
    单位: Text
    启用条件: Text = Field(description="保留期限、次数、能否转授及其他限制原话。未说明不补全。")


class Proof(StrictModel):
    段号: Number
    原句: Text


class Item(StrictModel):
    局部序号: Number
    类别: Literal["设定", "前史", "开场", "未来硬要求", "禁令", "偏好", "可选办法", "明确留白"]
    原称与内容: Content
    适用时点或章位: Time
    谁知情与何时能公开: Disclosure
    关联事项: list[Relation]
    段号与原句: list[Proof]


class Coverage(StrictModel):
    段号: Number
    条目序号: list[Number]


class Question(StrictModel):
    问题: Text
    段号: Number
    缺项或并列读法: Text


class Extract(StrictModel):
    条目: list[Item]
    段落覆盖: list[Coverage]
    待回查: list[Question]


@dataclass(frozen=True, slots=True)
class Evidence:
    local_id: int
    paragraph: int
    start: int
    end: int
    sha256: str


def _locate(row, quote):
    if "\r" in quote or "\n" in quote or not row.citation:
        return None
    matches = row.version.locate(row.unit.number, quote, within=row.citation)
    if len(matches.candidates) != 1:
        return None
    citation = matches.unique()
    span = citation.spans[0]
    # An exact substring can still omit the governing negation, qualifier or speaker.
    text = row.citation.quote
    for pos in (span.start, span.end):
        for s in row.unit.sentences:
            if s.start < pos < s.end and text[s.start : pos].strip() and text[pos : s.end].strip():
                return None
    return Evidence(row.file, span.paragraph, span.start, span.end, citation.sha256)


def verify(value, records, owned):
    return assess(value, records, owned)[0]


def assess(value, records, owned):
    """Check both directions; array order does not identify an item or a source."""
    covered = {n: set() for n in owned}
    ids = {i.局部序号 for i in value.条目}
    if len(ids) != len(value.条目):
        return None, "duplicate_item"
    missing = {n: set(records[n].missing) for n in covered if records[n].missing}
    for q in value.待回查:
        if q.段号 not in covered:
            return None, "question_scope"
        if q.段号 in missing:
            for text in (q.问题, q.缺项或并列读法):
                missing[q.段号].difference_update(name for name, _, _ in references(text))
    if any(missing.values()):
        return None, "missing_reference"
    evidence = {}
    for item in value.条目:
        for relation in item.关联事项:
            for end in (relation.首项, relation.次项):
                if end.isdecimal() and end not in {str(i) for i in ids}:
                    return None, "relation_id"
        found = []
        for proof in item.段号与原句:
            if proof.段号 not in covered:
                return None, "citation_scope"
            record = _locate(records[proof.段号], proof.原句)
            if not record or record in found:
                return None, "citation_boundary"
            found.append(record)
            covered[proof.段号].add(item.局部序号)
        if not found:
            return None, "no_evidence"
        evidence[item.局部序号] = tuple(found)
    for line in value.段落覆盖:
        if sorted(line.条目序号) != sorted(covered.pop(line.段号, {-1})):
            return None, "coverage_mismatch"
    return (None, "coverage_mismatch") if covered else (evidence, None)
