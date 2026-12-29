"""A02 has no authority to adopt either proposal. All references are local to one swap."""

import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material import Domain, MaterialError, RecordRef
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.planning.actions.terms import bound_result
from novel.planning.book.materials import digest
from novel.planning.chapter.protocol import _resolve
from novel.planning.proposals.protocol import verify
from novel.planning.volume.constraints import _honor
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


class Side(StrictModel):
    行动序号: Number
    依据: list[Text] = Field(min_length=1, description="只取这条行动的本书依据栏中列出的共用编号。")


class Difference(StrictModel):
    甲: Side
    乙: Side
    取舍: Text


class Vote(StrictModel):
    关键差别: Difference
    要保住的地方: list[Text]
    放弃的东西: list[Text]


class TakeA(Vote):
    决定: Literal["取甲"]


class TakeB(Vote):
    决定: Literal["取乙"]


class Tie(Vote):
    决定: Literal["难分"]


class Trial(Vote):
    决定: Literal["交章内试写"]
    共同停点: Text


SCHEMA = (TakeA, TakeB, Tie, Trial)


@dataclass(frozen=True, repr=False)
class Result:
    status: str = "review"
    keep: tuple[str, ...] = ()
    stop: str | None = None


def _same_view(inputs, common):
    facts = common.facts
    check(
        common.fingerprint
        == digest(
            [inputs.basis, common.action, facts, [(k, asdict(q)) for k, q in common.citations]]
        )
        and inputs.upstream.get(common.focus) == common.action
        and facts["选择范围"]["章位"] == inputs.position.chapter
        and facts["选择范围"]["行动"] == common.focus
        and facts["起止"]["起点"] == inputs.start
        and facts["视角"] == common.boundary.views
        and facts["起止"]["停止范围"] == common.boundary.stops
        and common.aliases == (*inputs.upstream, *(k for k, _ in common.citations)),
        "changed_common",
    )
    for k, q in common.citations:
        src = q.source
        check(
            src.owner_id == inputs.snapshot.book_id
            and (
                (
                    src.domain == Domain.COMMISSION
                    and q == inputs.aliases.get(k)
                    and src.revision == inputs.snapshot.commission
                )
                or (
                    src.domain == Domain.FINAL
                    and src.local_id <= inputs.snapshot.last_chapter
                    and (k.startswith("H") or k == "Z1" and inputs.cue and q == inputs.cue.pin)
                )
            ),
            "wrong_common_source",
        )


def _covered(route, constraints, seq):
    # Compare inherited action aliases with this direction's one-based previous results.
    links = set()
    for d in route:
        if d.引用.startswith("结果:"):
            _, index, item = d.引用.split(":")
            links.update((f"结果:{key}:{item}", d.条件) for key in seq[int(index) - 1].本书依据)
        else:
            links.add((d.引用, d.条件))
    return all(
        not rows or any(all((p["引用"], p["条件"]) in links for p in path) for path in rows)
        for rows in constraints
    )


def _possible(inputs, common, direction, qualify):
    known = {k for k, n in inputs.records.items() if n in inputs.valid_facts}
    verify(direction, set(common.aliases), common.focus, facts=known)
    check(
        direction.视角 in common.boundary.views and direction.停点 in common.boundary.stops,
        "outside_boundary",
    )
    check(
        not re.search(
            r"A0[12]|P07|原案|初拟方案|另提一案|优先级|(?:GPT|Qwen|Kimi|DeepSeek|Claude|Gemini)[\w.-]*",
            canonical(direction.model_dump()),
            re.I,
        ),
        "source_in_proposal",
    )
    graph = inputs.position.volume.graph
    rules = common.facts["硬条件"]["已核安排尚未发生"]
    covered = set()
    for n, step in enumerate(direction.行动序列, 1):
        keys = [a for a in step.本书依据 if a in rules]
        check(len(keys) <= 1, "ambiguous_action")
        target = keys[0] if keys else common.focus
        action = inputs.upstream[target]
        baseline = graph.actions[action]
        if inputs.entrance:
            inherited = {d["引用"] for route in rules[target]["前提"] for d in route}
            check(
                all(
                    d.引用 in inherited
                    for route in step.成立条件
                    for d in route
                    if inputs.records.get(d.引用) in inputs.entrance
                ),
                "unproved_premise",
            )
        change = baseline.可改范围
        check(target not in covered or not step.直接结果, "repeated_result")
        changed = step.执行者 != baseline.执行者 or step.对象 != baseline.对象
        check(
            action not in graph.deadlines or graph.deadlines[action] >= inputs.position.chapter,
            "past_due",
        )
        for group in (step.执行者, step.对象, *(r.对象 for r in step.直接结果)):
            check(
                len(group) == len(set(group))
                and all(
                    person in graph.entities
                    or re.fullmatch(r"拟议(人物|势力|物件|地点|规则):[^:：]+", person)
                    for person in group
                ),
                "unknown_party",
            )
        if step.直接结果:
            check(keys, "missing_result")
            # Reuse the actual chapter/volume contract for the same result and obligations.
            local = baseline.model_copy(
                update=dict(
                    行动=baseline.行动.model_copy(update=dict(描述=step.行动)),
                    执行者=step.执行者,
                    对象=step.对象,
                    预期结果=step.直接结果,
                    前提=[],
                    依据=[k for k in step.本书依据 if k in inputs.records or k in inputs.upstream],
                )
            )
            required = tuple(r for r in inputs.rows if r.要求号 in inputs.position.requirements)
            _honor(graph, action, _resolve(local, inputs), required, inputs.archive.records)
            for expected, actual in zip(baseline.预期结果, step.直接结果, strict=True):
                changed |= bound_result(local, actual).对象 != bound_result(baseline, expected).对象
            covered.add(target)
        else:
            check(
                (change.执行者 or step.执行者 == baseline.执行者)
                and (change.对象 or step.对象 == baseline.对象)
                and (change.办法 or step.行动 == baseline.行动.描述),
                "fixed_choice",
            )
        pending = False
        for route in step.成立条件 or [()]:
            if not _covered(route, [rules[k]["前提"] for k in keys], direction.行动序列):
                continue
            if qualify:
                ok = qualify(inputs, common, direction, n, tuple(route))
            elif changed or any(d.条件 not in ("无", "无条件") for d in route):
                ok = None
            else:
                ok = True
            if ok is True:
                break
            pending |= ok is None
        else:
            check(not pending, "qualification_pending")
            check(False, "no_eligible_route")
    check(common.focus in covered, "missing_result")


def prepare(inputs, common, pair, *, qualify=None):
    _same_view(inputs, common)
    _possible(inputs, common, pair.original, qualify)
    if pair.status != "compare" or pair.alternative is None:
        return "review"
    try:
        _possible(inputs, common, pair.alternative, qualify)
    except MaterialError as error:
        if str(error) == "qualification_pending":
            raise
        return "review"

    # Whitespace and duplicated citation order are not substantive. Keep method and effects.
    def identity(d):
        obj = d.model_dump()
        for a in obj["行动序列"]:
            a["本书依据"] = sorted(set(a["本书依据"]))
        return re.sub(r"\s+", "", canonical(obj))

    return "review" if identity(pair.original) == identity(pair.alternative) else "compare"


def _order(pair, first):
    check(
        type(first) is int
        and first in (0, 1)
        and pair.status == "compare"
        and pair.alternative is not None,
        "no_comparison",
    )
    return (pair.alternative, pair.original) if first else (pair.original, pair.alternative)


def _aliases(common):
    width = max(2, len(str(len(common.aliases))))
    return {k: f"共{i:0{width}d}" for i, k in enumerate(common.aliases, 1)}


def blocks(inputs, common, pair, first):
    _same_view(inputs, common)
    left, right = _order(pair, first)
    names = _aliases(common)
    source = RecordRef(
        inputs.snapshot.book_id, "本章选择", inputs.parent, inputs.position.volume.graph.version
    )
    out = []

    def show(slot, data):
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        text = re.sub(
            r"(?<![A-Za-z0-9])(?:A|M|R|Z|H)[1-9][0-9]*(?![A-Za-z0-9])",
            lambda m: names.get(m[0], m[0]),
            raw,
        )
        out.append(Block(slot, text, source, audience=("A02",)))

    def cited(d):
        return (
            {k for a in d.行动序列 for k in a.本书依据}
            | {link.引用 for a in d.行动序列 for group in a.成立条件 for link in group}
            | {k for e in d.后续影响 for k in e.依据}
        )

    facts = common.facts
    opening = [k for k, _ in inputs.start]
    used = cited(left) | cited(right) | set(opening)
    used.update(k for k in common.aliases if k.startswith("R"))
    used.update(
        d["引用"]
        for action in facts["硬条件"]["已核安排尚未发生"].values()
        for path in action["前提"]
        for d in path
    )
    show(
        "许可范围",
        dict(**facts["选择范围"], 视角=facts["视角"], 起点=opening, 停止范围=common.boundary.stops),
    )
    show("硬条件", facts["硬条件"])
    situation = facts["处境"]
    show(
        "共同处境", dict(situation, 证据={k: v for k, v in situation["证据"].items() if k in used})
    )
    grouped = {}
    history = []
    for k, q in common.citations:
        if k in used:
            grouped.setdefault(q, []).append(k)
        elif k.startswith("H"):
            history.append(q)
    for q, group in grouped.items():
        show("共用原段", dict(依据=group, 起段=q.spans[0].paragraph))
        out.append(Block("共用原段", q.quote, q, audience=("A02",)))
    if "拟议" in opening:
        show("共用原段", dict(起点=inputs.start))
    show("匿名两案", dict(甲=left.model_dump(), 乙=right.model_dump()))
    for q in history[:3]:
        if q not in grouped:
            out.append(Block("可比经历", q.quote, q, audience=("A02",), trim="old"))
    return tuple(out)


def decide(pair, common, first, value):
    sides = _order(pair, first)
    names = _aliases(common)
    detail = value.关键差别
    for d, ref in zip(sides, (detail.甲, detail.乙), strict=True):
        check(1 <= ref.行动序号 <= len(d.行动序列), "wrong_step")
        step = d.行动序列[ref.行动序号 - 1]
        check(ref.依据 and set(ref.依据) <= {names[k] for k in step.本书依据}, "wrong_side")
    keep = tuple(value.要保住的地方)
    if value.决定 == "难分":
        return Result("review")
    if value.决定 == "交章内试写":

        def results(d):
            return [r for step in d.行动序列 for r in step.直接结果]

        a, b = sides
        if not (
            a.视角 == b.视角
            and a.停点 == b.停点 == value.共同停点
            and value.共同停点 in common.boundary.stops
            and results(a) == results(b)
        ):
            return Result("review")
        return Result("trial", keep, value.共同停点)
    return Result("alternative" if first ^ int(value.决定 == "取乙") else "original", keep)
