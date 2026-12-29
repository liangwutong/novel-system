"""I04 returns interpretations. The program alone decides what can be projected to P08."""

import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Literal

from novel.book.extract.protocol import Number, Text, _locate
from novel.book.verify import Comparison, Independent
from novel.gateway.schema import StrictModel
from novel.prompts.compile.model import canonical


class Proof(StrictModel):
    段号: Number
    引句: Text


class Note(StrictModel):
    编号: Number
    类别: Literal["明确", "合理推断", "可创作", "未明"]
    强度: Text
    解释: Text
    对应候选: list[Number]
    依据: list[Proof]
    查过段号: list[Number]
    理由: Text
    另一种读法: Text
    缺项: Text
    失效条件: Text
    限制范围: list[Literal["开场", "身份", "结局", "硬要求"]]
    需回读段号: list[Number]


class Short(StrictModel):
    条目编号: Number
    候选号: Number
    段号: Number
    短句: Text
    强度: Text


def restore_quotes(direction, inputs):
    """A code names one exact quotation of the selected, currently approved item."""
    result = direction.model_dump()
    for section, notes in result.items():
        if section == "可见短版":
            continue
        for note in notes:
            if note["类别"] != "明确" or len(note["对应候选"]) != 1:
                continue
            n = note["对应候选"][0]
            item = inputs.active.get(n)
            if item is None:
                continue
            refs = {(p.段号, f"引{n}-{i}"): p.原句 for i, p in enumerate(item.段号与原句, 1)}
            for proof in note["依据"]:
                text = refs.get((proof["段号"], proof["引句"]))
                if text:
                    if note["解释"] == proof["引句"]:
                        note["解释"] = text
                    proof["引句"] = text
    return Direction.model_validate(result)


def indexed_quotes(source, scope):
    return {
        (str(n.编号), e.段号, f"引证{n.编号}-{i}"): e.引句
        for _, n in source.entries()
        if n.编号 in scope["review"]
        for i, e in enumerate(n.依据, 1)
    }


def expand(data, scope, source):
    # Unresolved references and explicit quotes still go through the full review.
    quotes = indexed_quotes(source, scope)
    rows = []
    for row in data.逐项核对:
        ref = row.候选号或漏项, row.来源段号, row.原句
        rows.append(row.model_copy(update={"原句": quotes.get(ref, row.原句)}))
    return data.model_copy(update={"逐项核对": rows})


class Direction(StrictModel):
    整书意图: list[Note]
    叙述与阅读感受: list[Note]
    可变处和待辨处: list[Note]
    可见短版: list[Short]

    def entries(self):
        for name in ("整书意图", "叙述与阅读感受", "可变处和待辨处"):
            for n in getattr(self, name):
                yield name, n


MODELS = {
    "main": Direction,
    "batch": Direction,
    "merge": Direction,
    "independent": Independent,
    "compare": Comparison,
}


@dataclass(frozen=True)
class Permit:
    book_id: str
    candidate: int
    paragraph: int
    text: str
    revision: int = 1
    recipient: str = "P08"


def digest(data):
    return sha256(canonical(data).encode()).hexdigest()


_PUBLIC_NOW = {
    "可公开",
    "立即公开",
    "始终公开",
    "开篇公开",
    "开篇即可公开",
    "开场公开",
    "开场即可公开",
    "全书公开",
}


def automatic(book, verified):
    """Require an approved, unconditional standalone sentence with no private overlap."""
    if not verified.publishable:
        return ()
    eligible = {}
    restricted = {}
    old = verified.superseded
    for i, v in (verified.approved | verified.unresolved).items():
        item = v.item
        if (
            i in verified.approved
            and i not in old
            and item.类别 in ("偏好", "可选办法")
            and item.谁知情与何时能公开.公开时点 in _PUBLIC_NOW
            and item.原称与内容.性质 == "要求"
            and item.原称与内容.否定 == "否"
            and item.原称与内容.条件 == "未说明"
            and not item.关联事项
            and len(item.段号与原句) == len(v.evidence) == 1
            and re.fullmatch(r"[^，,；;：:。！？!?\n]{1,80}[。！？!?]?", item.段号与原句[0].原句)
        ):
            eligible[i] = v
        else:
            for e in v.evidence:
                restricted.setdefault((e.local_id, e.paragraph), []).append(e)
    granted = []
    for n, v in eligible.items():
        e = v.evidence[0]
        if any(
            r.start < e.end and e.start < r.end
            for r in restricted.get((e.local_id, e.paragraph), ())
        ):
            continue
        p = v.item.段号与原句[0]
        granted.append(Permit(book, n, p.段号, p.原句))
    return tuple(granted)


def permissions(book, verified, allow):
    permitted = automatic(book, verified)
    subset = set(allow) if allow is not None else None
    return {
        (p.candidate, p.paragraph, p.text, verified.approved[p.candidate].item.类别): digest(
            asdict(p)
        )
        for p in permitted
        if subset is None or p in subset
    }


def _short(data, notes, permitted):
    # Public messages may only select from a fixed ordered set, never supply text fragments.
    order = list(permitted)
    at = -1
    for row in data.可见短版:
        key = (row.候选号, row.段号, row.短句, row.强度)
        n = notes.get(row.条目编号)
        if (
            key not in permitted
            or order.index(key) <= at
            or not n
            or n.类别 != "明确"
            or n.对应候选 != [row.候选号]
            or n.强度 != row.强度
            or not any(p.段号 == row.段号 and p.引句 == row.短句 for p in n.依据)
        ):
            return False
        at = order.index(key)
    return True


def review(data, scope, source):
    if scope["mode"] == "independent":
        if sorted(p.段号 for p in data.独读) != scope["paragraphs"]:
            return None
        return dict(action="compare")
    if sorted(data.范围) != scope["paragraphs"] or data.待补原句:
        return None
    expected = {
        (str(n.编号), p.段号, p.引句)
        for _, n in source.entries()
        if n.编号 in scope["review"]
        for p in n.依据
    }
    dismissed = set()
    for r in data.逐项核对:
        key = r.候选号或漏项, r.来源段号, r.原句
        if key not in expected or not set(r.被影响事项) <= set(scope["review"]):
            return None
        expected.remove(key)
        if r.判定 != "原文支持":
            dismissed.add(int(r.候选号或漏项))
    if expected or (not dismissed and data.结论 != "可发布"):
        return None
    return dict(action="final", source=scope["source"], dismissed=sorted(dismissed))


def evaluate(data, scope, inputs, history):
    if scope["mode"] in ("independent", "compare"):
        return review(data, scope, history[scope["source"] - 1].value)
    notes = {}
    evidence = {}
    missing, review_ids, read = set(), set(), set()
    supplied = set(scope["paragraphs"])
    for _, note in data.entries():
        if (
            note.编号 in notes
            or note.失效条件 == "未说明"
            or not set(note.查过段号 + note.需回读段号) <= supplied
        ):
            return None
        notes[note.编号] = note
        read.update(note.需回读段号)
        proof = []
        for p in note.依据:
            if p.段号 not in supplied:
                return None
            e = _locate(inputs.rows[p.段号], p.引句)
            if not e or e in proof:
                return None
            proof.append(e)
        evidence[str(note.编号)] = [asdict(e) for e in proof]
        if note.类别 in ("明确", "合理推断") and not proof:
            return None
        if note.类别 == "明确":
            n = note.对应候选[0] if len(note.对应候选) == 1 else None
            item = inputs.active.get(n)
            if item is None or not all(
                any(p.段号 == ref.段号 and p.引句 == ref.原句 for ref in item.段号与原句)
                for p in note.依据
            ):
                missing.update(p.段号 for p in note.依据)
            elif note.强度 != item.类别 or note.解释 not in {p.引句 for p in note.依据}:
                return None
        else:
            if not set(note.对应候选) <= inputs.active.keys():
                return None
            if note.强度 != {"合理推断": "参考", "未明": "未明", "可创作": "可选"}[note.类别]:
                return None
            if note.类别 == "合理推断":
                if "未说明" in (note.理由, note.另一种读法) or note.另一种读法 == note.解释:
                    return None
                if (
                    note.限制范围
                    or re.search("开场|开篇|身份|真名|结局|结尾|终章|必须|禁止", note.解释)
                    or any(inputs.active[i].类别 in ("未来硬要求", "禁令") for i in note.对应候选)
                ):
                    review_ids.add(note.编号)
            if note.类别 == "未明" and (not note.查过段号 or note.缺项 == "未说明"):
                return None
            if note.类别 == "可创作" and not (proof or note.查过段号):
                return None
    if not notes:
        return None
    if scope.get("rewrite") and data.model_dump(exclude={"可见短版"}) != history[
        -1
    ].value.model_dump(exclude={"可见短版"}):
        return None
    if missing:
        return None if scope.get("reopened") else dict(action="reopen", paragraphs=sorted(missing))
    if read:
        return None if scope.get("reread") else dict(action="read", paragraphs=sorted(read))
    if scope["mode"] == "batch":
        if data.可见短版:
            return None
        return dict(action="batch")
    if not _short(data, notes, inputs.permitted):
        return None if scope.get("rewrite") else dict(action="rewrite")
    if review_ids:
        required = {p.段号 for i in review_ids for p in notes[i].依据}
        return dict(
            action="independent",
            review=sorted(review_ids),
            paragraphs=sorted(required),
            source=len(history) + 1,
            evidence=evidence,
        )
    return dict(action="final", source=len(history) + 1, dismissed=[], evidence=evidence)
