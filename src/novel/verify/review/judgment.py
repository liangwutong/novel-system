"""V02 verifies evidence against the current packet. The caller owns approval and rescheduling."""

from dataclasses import replace

from novel.core.material.model import check
from novel.verify import extract
from novel.verify.extract.evidence import unique
from novel.verify.extract.roles import compatible, named, roles

from .protocol import (
    Change,
    Comparison,
    Correction,
    Introduction,
    Locked,
    Lookup,
    Pass,
    Reading,
    Reference,
    Rewrite,
    Source,
    introductions,
)


def _ordered(values, allowed):
    members = set(values)
    return bool(values) and values == [n for n in allowed if n in members]


def _inside(part, spans):
    cursor = part.start
    for area in spans:
        if area.paragraph == part.paragraph and area.start <= cursor < area.end:
            cursor = area.end
    return cursor >= part.end


def _quotes(packet, quotes, scope):
    """A verbatim hit must also lie in the responsibility windows claimed by this item."""
    candidate = packet.aggregate.candidate
    areas = [packet.coverage[n] for n in scope]
    found = []
    for q in quotes:
        check(q.材料别号 == "本稿" and q.引句.strip(), "wrong_candidate_quote")
        hits = candidate.version.locate(q.段号, q.引句).candidates
        check(len(hits) == 1, "unresolved_quote")
        cite = hits[0]
        for part in cite.spans:
            paragraph = candidate.version.paragraphs[part.paragraph - 1]
            check(
                _inside(part, areas)
                and packet.sources.get("本稿", {}).get(part.paragraph)
                == candidate.text[paragraph.start : paragraph.end],
                "outside_responsibility",
            )
        found.append(cite)
    return tuple(found)


def _supports(quotes, point):
    return any(
        s.paragraph == point.paragraph and s.start < point.end <= s.end
        for q in quotes
        for s in q.spans
    )


def _introduced(row, proof, quotes):
    name = proof.原称
    check(named(name), "unnamed_introduction")
    check(
        compatible(row.item, proof.角色, proof.类别)
        and sum(role == proof.角色 and label == name for role, label, *_ in roles(row.item)) == 1
        and sum(q.quote == name for q in row.mentions) == 1,
        "ambiguous_introduction",
    )
    spans = sorted((s for q in quotes for s in q.spans), key=lambda s: (s.paragraph, s.start))
    check(
        all(_inside(s, spans) for q in row.citations + row.requirements for s in q.spans),
        "unsupported_introduction",
    )


def _basis(packet, item, issue, quotes):
    check(item.依据 and len(set(item.依据)) == len(item.依据), "missing_basis")
    references = set()
    changes = set()
    for proof in item.依据:
        if isinstance(proof, Source):
            text = packet.sources.get(proof.材料别号, {}).get(proof.段号, "")
            first = text.find(proof.引句)
            check(
                proof.材料别号 != "本稿"
                and proof.引句.strip()
                and first >= 0
                and first == text.rfind(proof.引句),
                "unknown_source",
            )
        elif isinstance(proof, Reference):
            check(proof.编号 in packet.basis, "unknown_basis")
            references.add(proof.编号)
        elif isinstance(proof, Change):
            row = packet.changes.get(proof.编号)
            check(row and _supports(quotes, row.source.spans[-1]), "unsupported_change")
            changes.add(proof.编号)
        elif isinstance(proof, Introduction):
            check(
                isinstance(item, Pass)
                and issue
                and issue.kind == "变化"
                and issue.changes == (proof.编号,)
                and proof.编号 in packet.changes,
                "wrong_introduction",
            )
            _introduced(packet.changes[proof.编号], proof, quotes)
    if issue:
        check(references == set(issue.basis), "wrong_issue_basis")
        if issue.changes:
            check(changes == set(issue.changes), "wrong_change")
    return changes


def _correction(packet, item, changes, key):
    span = packet.coverage.get(item.责任段)
    check(item.责任段 in item.范围 and span is not None, "wrong_responsibility")
    check((item.操作 == "增补") == (item.变化序号 == 0), "wrong_operation")
    old = packet.changes.get(item.变化序号)
    if item.操作 != "增补":
        check(old and item.变化序号 in changes, "unknown_correction")
        point = old.source.spans[-1]
        check(
            span.paragraph == point.paragraph and span.start < point.end <= span.end, "wrong_result"
        )
    if item.操作 == "撤销":
        check(not item.更正后, "unexpected_change")
        return None
    check(len(item.更正后) == 1, "missing_change")
    new = item.更正后[0]
    check(not old or old.item != new, "unchanged_correction")
    # Re-run the actual V01 locator and uncertainty screen. A parked claim cannot be promoted.
    _quotes(packet, new.引句, item.范围)
    value = extract.Extract(覆盖范围=list(packet.coverage), 变化=[new], 待辨=[], 未完=[])
    checked = extract.verify(
        value, packet.aggregate.candidate, key[0], 1, packet.aggregate.coverage
    )
    check(len(checked.changes) == 1, "unverified_correction")
    row = checked.changes[0]
    tail = row.source.spans[-1]
    check(span.paragraph == tail.paragraph and span.start < tail.end <= span.end, "wrong_result")
    for quote in row.requirements:
        check(
            all(_inside(p, [packet.coverage[n] for n in item.范围]) for p in quote.spans),
            "outside_responsibility",
        )
    return replace(row, key=key)


def _judge(packet, item, issue):
    scope = item.范围
    check(
        _ordered(scope, packet.coverage) and (not issue or tuple(scope) == issue.coverage),
        "wrong_responsibility",
    )
    permitted = issue.premises if issue else packet.premises
    check(
        len(set(item.失效前提)) == len(item.失效前提)
        and set(item.失效前提) <= set(permitted)
        and set(item.失效前提) <= packet.premises.keys(),
        "unknown_premise",
    )
    if isinstance(item, Locked):
        # A first chapter has no locked position or receipt beyond a user deadline.
        raise ValueError("no_locked_deadline")
    check(bool(item.待查处) == isinstance(item, Lookup), "wrong_lookup")
    quote_scope = scope
    omission = False
    if isinstance(item, Rewrite):
        check(item.已查范围 == scope, "unchecked_range")
        minimum = item.最小范围
        check(
            _ordered(minimum, scope) and minimum[-1] - minimum[0] + 1 == len(minimum),
            "wrong_repair_range",
        )
        quote_scope = minimum
        omission = issue is not None and issue.missing and not issue.changes
    check(item.原句 or omission, "missing_quote")
    quotes = _quotes(packet, item.原句, quote_scope)
    if issue and issue.missing:
        check(item.判定 != "通过", "unmet_result")
    return _basis(packet, item, issue, quotes)


def corrected(packet, comparison):
    """Validate every judgment and return a new ordered V01 projection without writing it."""
    check(packet.mode == "compare" and type(comparison) is Comparison, "wrong_mode")
    check(comparison.覆盖 == list(packet.coverage), "incomplete_coverage")
    items = comparison.逐项裁定
    required = packet.issues
    check(required and len(items) >= len(required), "missing_issue")
    amended = {}
    added = []
    high = max((r.key for r in packet.changes.values()), default=(1, 0))
    for i, item in enumerate(items):
        issue = required[i] if i < len(required) else None
        expected = issue.id if issue else required[-1].id + i + 1 - len(required)
        check(item.项号 == expected, "wrong_issue")
        refs = _judge(packet, item, issue)
        if isinstance(item, Correction):
            n = item.变化序号
            if n:
                check(n in packet.changes and n not in amended, "duplicate_correction")
                amended[n] = _correction(packet, item, refs, packet.changes[n].key)
            else:
                high = (high[0], high[1] + 1)
                added.append(_correction(packet, item, refs, high))
    # Link only to a passed, self-declared first occurrence of the same identity.
    # Roles may differ across scenes. A shared spelling alone never creates a link.
    entries = tuple(introductions(comparison))
    first = {(p.编号, p.原称, p.类别) for p in entries if p.编号 == p.首次变化号}
    for p in entries:
        check(
            p.首次变化号 <= p.编号 and (p.首次变化号, p.原称, p.类别) in first,
            "wrong_first_introduction",
        )
    if not amended and not added:
        return tuple(packet.changes.values())
    # Reject a copy even if a sibling decision removed the same event under its old number.
    candidates = [*packet.changes.values(), *added, *(r for r in amended.values() if r)]
    check(len(list(unique(candidates))) == len(candidates), "duplicate_change")
    rows = [r for k, row in packet.changes.items() if (r := amended.get(k, row)) is not None]
    rows.extend(added)

    def order(row):
        point = row.source.spans[-1]
        return point.paragraph, point.end, row.key

    return tuple(sorted(rows, key=order))


def assess(packet, value):
    if packet.mode == "independent":
        check(type(value) is Reading, "wrong_mode")
        check(value.覆盖 == list(packet.coverage), "incomplete_coverage")
        _quotes(packet, value.原句, value.覆盖)
        for doubt in value.疑点:
            _quotes(packet, doubt.引句, value.覆盖)
    else:
        corrected(packet, value)


RECHECK_RESULT = (
    "本项初判与所引变化不能相互印证。回读动作前后各句，独立判断原句实际证明了什么。"
    "语序、含蓄写法或后果能证明同一结果时，可在对应变化项更正结构化记录，结果字段用完成标准表达同一命题，"
    "保留实际主体、对象、所见所闻和全部逐字引句，再在结果项明确引用变化号。不要修改原文来对齐措辞。"
    "核对现场与见证，公开完成须有现场明证或在场人群的反应，指定亲见须核实所指和见到的行为。更正时感知者的所见所闻逐字取自本项引句。"
    "涉及首次取得时，核对人物实际取得的过程和后果，分清看见、探查、转手与取得，核对原句中的数量、原持有人和来源。"
    "不可照搬未发生的预期，事实不同则退回正文，证据不足则按具体疑点补查。"
)


def result_sources(doc, changes, verdict):
    """Only observations whose complete evidence is present in this verdict."""
    references = {x.编号 for x in verdict.依据 if isinstance(x, Change)}
    spans = sorted(
        (s for q in verdict.原句 for s in doc.version.locate(q.段号, q.引句).unique().spans),
        key=lambda s: (s.paragraph, s.start),
    )
    support = {
        n
        for n, row in enumerate(changes, 1)
        if (not references or n in references)
        and all(_inside(s, spans) for q in row.citations for s in q.spans)
    }
    return references, support


def recheck_results(packet, comparison):
    """A passed comparison can still cite a change with a different meaning."""
    from novel.memory.transfer.view import disputed_origin
    from novel.planning.actions.evidence import supports

    revisit = set()
    for issue in packet.issues:
        if issue.kind == "变化" and any(disputed_origin(packet.changes[n]) for n in issue.changes):
            revisit.add(issue.id)
        expected = issue.outcome
        if expected is None:
            continue
        d = comparison.逐项裁定[issue.id - 1]
        refs, found = result_sources(packet.aggregate.candidate, packet.aggregate.changes, d)
        if refs and refs != found:
            revisit.add(issue.id)
        elif refs or len(found) == 1:
            if not any(
                supports(packet.changes[n], expected, getattr(issue, "boundary", "")) for n in found
            ):
                revisit.add(issue.id)
    return revisit
