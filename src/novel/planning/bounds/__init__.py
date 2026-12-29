"""D08. Freeze the exact input to a plan or lock trial. Never approve a coupled model here."""

from dataclasses import asdict, dataclass
from hashlib import sha256

from novel.core.length import count
from novel.core.material import Versions
from novel.core.material.model import check, number
from novel.memory.opening import evidence
from novel.planning.actions import ResultRef, length_rules
from novel.prompts.compile.model import canonical

from .chapters import Edge, Schedule, Span, schedule
from .lengths import Conflict, Interval, Layout, Lengths, apply_lengths, lengths

__all__ = [
    "Span",
    "Edge",
    "Schedule",
    "schedule",
    "Conflict",
    "Interval",
    "Layout",
    "Lengths",
    "lengths",
    "apply_lengths",
    "count",
    "Problem",
    "Trial",
    "prepare",
    "solve",
    "evaluate",
]


@dataclass(frozen=True)
class Problem:
    snapshot: Versions
    version: int
    digest: str
    scope: str
    last_receipt: str
    layout: Layout
    locked: tuple[int, ...]
    counter_version: str
    candidate: int | None
    candidate_sha256: str | None
    spans: tuple[Span, ...]
    placements: tuple[tuple[int, int], ...]
    actual: tuple[tuple[int, int], ...]
    absent: tuple[int, ...]
    coupled: tuple[str, ...]
    missing: tuple[str, ...]
    length_rules: tuple = ()
    length_conflict: Conflict | None = None

    @property
    def fingerprint(self):
        data = asdict(self)
        if not self.length_rules:
            # Preserve previously issued receipts when there are no hard prose limits.
            del data["length_rules"], data["length_conflict"]
        return sha256(canonical(data).encode()).hexdigest()


@dataclass(frozen=True)
class Trial:
    problem: Problem
    status: str
    schedule: Schedule | None = None
    lengths: Lengths | None = None

    def trace(self, c, store):
        ids = {r.owner for r in self.problem.length_rules}
        if self.schedule:
            ids.update(e.basis.record for e in self.schedule.cycle if e.basis.record is not None)
        return {n: evidence(c, store, self.problem.snapshot, n) for n in sorted(ids)}


def _commission(g, resolve, spans, missing, joint, applied):
    # A rule's lhs and rhs are memory IDs. They must be mapped to action positions
    # before they can become chapter variables. Repeated mentions are not landings.
    owners = {r.id: r for r in g.memory.records}
    explicit = set()
    for rule in g.memory.conditions:
        r = owners[rule.owner]
        if r.state in ("参考", "已替代") or rule.owner in applied:
            continue
        tag = f"记录{r.id}关联{rule.position}"
        if rule.pending or r.state == "待证":
            missing.append(tag)
            continue
        if (
            rule.unit not in ("章", "章位", "未说明")
            or rule.anchor not in ("叙述章位", "章位", "全书章位")
            or rule.activation not in ("未说明", "无", "无条件")
            or r.activation not in ("未说明", "无", "无条件")
        ):
            joint.append(tag)
            continue
        lhs = resolve(rule.lhs)
        rhs = resolve(rule.rhs) if rule.rhs is not None else 0
        if lhs is None or rhs is None:
            continue
        low, high = (None, 0) if rule.relation == "先于" else (rule.low, rule.high)
        spans.append(Span(lhs, rhs, low, high, tag, r.id, rule.activation))
        if rule.relation == "取值":
            explicit.add(rule.lhs)
    for i in g.requirements:
        r = owners[i]
        if r.position not in ("未说明", "未定") and r.chapter is None and i not in explicit:
            missing.append(f"章位待核:{i}")
        if r.chapter is not None and r.chapter > 0 and i not in explicit:
            if r.activation not in ("未说明", "无", "无条件"):
                joint.append(f"条件章位:{i}")
                continue
            action = resolve(i)
            if action is not None:
                spans.append(Span(action, 0, r.chapter, r.chapter, "指定章位", i))


def prepare(
    graph,
    layout,
    *,
    spans=(),
    placements=(),
    locked=(),
    last_receipt=None,
    actual=(),
    absent=(),
    candidate=None,
    coupled=(),
    snapshot=None,
    scope="全书",
    counter=count,
    counter_version="正文1",
):
    """Rebuild in the commit transaction to compare fingerprints without running the solver."""
    g = graph
    s = g.snapshot if snapshot is None else snapshot
    check(
        s.book_id == g.snapshot.book_id
        and s.commission == g.snapshot.commission
        and s.last_chapter >= g.snapshot.last_chapter
        and s.memory >= g.snapshot.memory
        and s.plan >= g.snapshot.plan
        and len(locked) == s.last_chapter,
        "wrong_trial_snapshot",
    )
    check(sha256(g.data.model_dump_json().encode()).hexdigest() == g.digest, "candidate_drift")
    if not s.last_chapter:
        check(last_receipt in (None, g.memory.receipt), "wrong_opening_receipt")
        last_receipt = g.memory.receipt
    check(
        last_receipt
        and scope.strip()
        and counter_version.strip()
        and (counter is count or counter_version != "正文1"),
        "missing_trial_basis",
    )
    check(candidate is None or type(candidate) is str, "invalid_body")
    chars = counter(candidate) if candidate is not None else None
    digest = sha256(candidate.encode()).hexdigest() if candidate is not None else None
    positions = dict(actual)
    selected = dict(placements)
    limit = s.last_chapter + int(candidate is not None)
    check(
        len(positions) == len(actual)
        and not positions.keys() & set(absent)
        and (set(absent) | positions.keys()) <= g.actions.keys(),
        "invalid_actual",
    )
    check(
        len(selected) == len(placements)
        and all(i in g.by_record.get(r, ()) for r, i in selected.items()),
        "invalid_placement",
    )
    if candidate is not None:
        number(chars)
    for n in locked:
        number(n)
    for chapter in positions.values():
        number(chapter, 1)
        check(chapter <= limit, "invalid_actual")
    missing = []
    joint = list(coupled)
    if not layout.fixed:
        joint.append("卷界未固定")
    rules = list(spans)
    records = {r.id for r in g.memory.records if r.state not in ("待证", "已替代", "参考")}
    for span in rules:
        check(span.lhs in g.actions and (not span.rhs or span.rhs in g.actions), "unknown_action")
        check(span.record is None or span.record in records, "missing_evidence")
        if span.condition not in ("无", "无条件", "未说明"):
            joint.append("条件边:" + span.source)

    def resolve(n):
        if n in selected:
            return selected[n]
        hits = g.by_record.get(n, ())
        if len(hits) == 1:
            return hits[0]
        missing.append(f"待核落点:{n}")

    limits = length_rules(g.memory)
    layout = apply_lengths(layout, limits)
    _commission(g, resolve, rules, missing, joint, limits)

    unfinished = {r.id for r in g.memory.records if r.state == "待办"}
    for i in g.actions:
        if i in positions:
            n = positions[i]
            rules.append(Span(i, 0, n, n, "实收位置"))
        else:
            if i not in absent and limit > g.snapshot.last_chapter:
                missing.append(f"待核漏提:{i}")
            rules.append(Span(i, 0, limit + 1, len(layout.chapters), "待写范围"))
        if i in g.deadlines:
            rules.append(Span(i, 0, None, g.deadlines[i], "最迟核对处"))
        if i in g.before:
            rules.append(Span(i, g.before[i], None, 0, "须先于"))
        paths = g.routes[i]
        if len(paths) > 1:
            joint.append(f"替代路线:{i}")
        elif paths:
            for dep in paths[0]:
                src = dep.source
                if dep.condition != "无":
                    joint.append(f"使用条件:{i}")
                if isinstance(src, ResultRef):
                    if src.version == g.version:
                        rules.append(
                            Span(i, src.action, 0, None, f"前置结果:{src.action}:{src.item}")
                        )
                    else:
                        joint.append(f"跨版前提:{i}")
                elif src in unfinished:
                    origin = resolve(src)
                    if origin == i:
                        missing.append(f"前提自指:{src}")
                    elif origin is not None:
                        rules.append(Span(i, origin, 0, None, "前置要求", src))
    return Problem(
        s,
        g.version,
        g.digest,
        scope,
        last_receipt,
        layout,
        tuple(locked),
        counter_version,
        chars,
        digest,
        tuple(rules),
        tuple(placements),
        tuple(actual),
        tuple(absent),
        tuple(joint),
        tuple(dict.fromkeys(missing)),
        tuple(limits.values()),
    )


def solve(graph, layout, **inputs):
    p = prepare(graph, layout, **inputs)
    return evaluate(p, len(graph.actions))


def evaluate(p: Problem, size: int):
    """Solve a frozen trial from the planner or a prospective lock."""
    if p.length_conflict and p.layout.fixed:
        return Trial(p, "无解", lengths=Lengths(conflict=p.length_conflict))
    if p.missing or p.coupled:
        return Trial(p, "待算")
    timeline = schedule(size, p.spans)
    sizes = lengths(p.layout, locked=p.locked, candidate=p.candidate)
    return Trial(p, "无解" if timeline.cycle or sizes.conflict else "可行", timeline, sizes)
