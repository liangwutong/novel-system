"""L07 uses side-local material numbers. Only the application computes exact offsets."""

from dataclasses import dataclass, field
from typing import Literal

from novel.core.material import Citation, Domain
from novel.core.rights import Window
from novel.core.rights.policy import require
from novel.gateway.schema import StrictModel
from novel.library.alignment import Case, Variant
from novel.library.evidence.checks import excerpts
from novel.library.scenes.protocol import Mark, Number, Text


@dataclass(frozen=True, slots=True)
class Issue:
    number: str
    candidate: str
    case: Case
    variant: Variant
    context: str = field(repr=False)
    independent: str = field(repr=False)
    commission: str = field(repr=False)
    editable: tuple[str, ...] = ()
    locked: tuple[str, ...] = ()
    mode: str = "main"


@dataclass(frozen=True, slots=True)
class Supplement:
    local: tuple[Citation, ...] = ()
    external: tuple[Window, ...] = ()


class Quote(Mark):
    材料号: Number


class Missing(StrictModel):
    一侧: Literal["本书", "原作"]
    材料号: Number
    首段: Number
    末段: Number


class Decision(StrictModel):
    疑点号: Text
    本书依据: list[Quote]
    原作依据: list[Quote]
    相同处: Text
    差异: Text
    本书前因: Text
    未解: Text
    影响: list[Text]
    结论: Literal["未见实质重合", "补证", "局部重写", "重新构思"]
    最早可改: str
    公开保留: list[
        Literal["人物动机", "既定事实", "叙述视角", "人物关系", "对白作用", "事件后果", "当前限制"]
    ]
    缺口: list[Missing]


@dataclass(frozen=True, slots=True)
class Outcome:
    number: str
    candidate: str
    group: str
    version: str
    status: str
    decision: Decision = field(repr=False)
    local: tuple[Citation, ...]
    external: tuple[Citation, ...]
    proof: tuple[tuple[str, int, Window], ...]
    supplemented: bool
    target: str
    public: str
    task_id: int


def bounds(cite):
    first, last = cite.spans[0], cite.spans[-1]
    return Window(first.paragraph, first.start, last.paragraph, last.end)


def _position(mark, materials):
    if mark.材料号 > len(materials):
        return None
    parts = excerpts(materials[mark.材料号 - 1])
    if mark.段号 not in parts:
        return None
    offset, line = parts[mark.段号]
    for text in (mark.扩引 or mark.原句, mark.原句):
        i = line.find(text)
        if i < 0 or line.find(text, i + 1) >= 0:
            return None
        offset += i
        line = text
    return Window(mark.段号, offset, mark.段号, offset + len(line))


def _target(issue, d):
    if d.结论 not in ("局部重写", "重新构思") or set(issue.locked).intersection(d.影响):
        return ""
    return next((k for k in issue.editable if k in d.影响), "")


def proof(issue, local, external, d):
    if (
        d.疑点号 != issue.number
        or not d.影响
        or set(d.影响).difference(issue.editable, issue.locked)
    ):
        return ()
    if all(q.source.domain is Domain.FINAL for q in local) and not set(issue.locked).intersection(
        d.影响
    ):
        return ()
    target = _target(issue, d)
    if d.最早可改 != target or bool(d.公开保留) != bool(target):
        return ()
    missing = d.结论 == "补证"
    if bool(d.缺口) != missing:
        return ()
    sides = {"本书": local, "原作": external}
    for m in d.缺口:
        if m.首段 > m.末段 or m.材料号 > len(sides[m.一侧]):
            return ()
    results = []
    for side, marks in (("本书", d.本书依据), ("原作", d.原作依据)):
        if not marks and not any(m.一侧 == side for m in d.缺口):
            return ()
        for mark in marks:
            position = _position(mark, sides[side])
            if not position:
                return ()
            results.append((side, mark.材料号, position))
    return tuple(results)


def outcome(issue, d, local, external, supplemented, task):
    status = {
        "未见实质重合": "clear",
        "补证": "pending",
        "局部重写": "rewrite",
        "重新构思": "replan",
    }[d.结论]
    target = _target(issue, d)
    public = ""
    if status in ("rewrite", "replan"):
        if not target:
            status = "blocked"
        else:
            # Free text from the joint reading is private even when labelled public by a model.
            keep = "、".join(dict.fromkeys(d.公开保留))
            action = (
                "仅在该处另写表达，复查前后衔接"
                if status == "rewrite"
                else "从该决定另拟解决途径和后果，复查受影响的待写计划"
            )
            public = f"本书{target}保留{keep}。{action}。"
    return Outcome(
        issue.number,
        issue.candidate,
        issue.case.group,
        issue.variant.ref.version,
        status,
        d,
        local,
        external,
        proof(issue, local, external, d),
        supplemented,
        target,
        public,
        task,
    )


def check_more(issue, decision, more):
    """Only the unseen, requested paragraphs. Do not widen one request with another."""
    require(decision.结论 == "补证" and (more.local or more.external), "unexpected_supplement")
    local = issue.case.local
    external = issue.variant.external

    def key(q):
        return q.source, q.original_sha256, q.text_sha256

    asked = []
    for gap in decision.缺口:
        origin = key(local[gap.材料号 - 1]) if gap.一侧 == "本书" else None
        asked.append((origin, gap.首段, gap.末段))
    known = [(key(q), bounds(q)) for q in local] + [(None, bounds(q)) for q in external]
    for origin, w in [(key(q), bounds(q)) for q in more.local] + [(None, w) for w in more.external]:
        require((origin, w.first, w.last) in asked, "unrequested_supplement")
        asked.remove((origin, w.first, w.last))
        for other, prior in known:
            if origin == other:
                require(
                    (w.last, w.end) <= (prior.first, prior.start)
                    or (prior.last, prior.end) <= (w.first, w.start),
                    "already_covered",
                )
        known.append((origin, w))
    require(not asked, "missing_supplement")
