"""Evidence in an initial observation must survive the second, independent check."""

from collections import defaultdict
from dataclasses import replace

from novel.core.rights import RightsError
from novel.library.evidence.records import dependencies
from novel.library.scenes.evidence import _unique

from .protocol import Audit


def exact(mark, parts):
    if mark.段号 not in parts:
        return False
    text = mark.扩引 or mark.原句
    try:
        _unique(parts[mark.段号][1], text)
        _unique(text, mark.原句)
    except RightsError:
        return False
    return True


def touches(mark, quote):
    return mark.段号 == quote.paragraph and (mark.原句 in quote.text or quote.text in mark.原句)


def supported(kind, left, right, initial, answer):
    if answer.结论 != "可采用" or answer.修订 or answer.仍缺.strip():
        return False
    if kind != "身份" and answer.身份 != "非身份":
        return False
    for record in (left, right):
        if not any(touches(m, q) for q in record.quotes for m in answer.依据):
            return False
    observations = [
        o
        for o in initial.观察
        if o.原称 in o.依据.原句
        and o.当时可知 == "现场"
        and any(
            o.依据.段号 == m.段号 and (o.依据.原句 in m.原句 or m.原句 in o.依据.原句)
            for m in answer.依据
        )
    ]
    if kind == "身份":
        a, b = left.data.original, right.data.original
        if not all(
            any(
                o.原称 == record.data.original and touches(o.依据, record.quotes[0])
                for o in observations
            )
            for record in (left, right)
        ):
            return False
        if answer.身份 == "异人":
            return True
        return answer.身份 == "同人" and any(
            o.性质 in ("明确指认", "连续行动")
            and (o.原称, o.所指) in ((a, b), (b, a))
            and o.所指 in o.依据.原句
            and (a != b or o.性质 == "连续行动")
            for o in observations
        )
    if kind == "获知":
        name = right.data.original
        return any(
            o.性质 == "当场听见"
            and name in o.听者
            and name in o.在场者
            and name in o.依据.原句
            and any(touches(o.依据, q) for q in left.quotes)
            for o in observations
        )
    if kind in ("因果", "解释"):
        nature = "因果" if kind == "因果" else "另解"
        return any(o.性质 == nature and o.所指 and o.所指 in o.依据.原句 for o in observations)
    return all(
        any(touches(o.依据, q) for q in record.quotes for o in observations)
        for record in (left, right)
    )


def project(findings, names, affected):
    people = {n: n for n in names}

    def root(n):
        while people[n] != n:
            people[n] = people[people[n]]
            n = people[n]
        return n

    approved = []
    pending = []
    for f in findings:
        item = f.item
        if f.reason != "accepted":
            pending.append(f)
            continue
        if item.left in affected or item.right in affected:
            pending.append(replace(f, reason="withdrawn"))
            continue
        if item.kind == "身份" and f.verdict.身份 == "同人":
            a, b = root(item.left[1]), root(item.right[1])
            people[max(a, b)] = min(a, b)
        approved.append(f)
    # A negative link inside one component contradicts the positive chain.
    # Keep that component split until its conflicting evidence is resolved.
    conflicts = {
        root(f.item.left[1])
        for f in approved
        if f.item.kind == "身份"
        and f.verdict.身份 == "异人"
        and root(f.item.left[1]) == root(f.item.right[1])
    }
    if conflicts:
        keep = []
        for f in approved:
            if f.item.kind == "身份" and root(f.item.left[1]) in conflicts:
                pending.append(replace(f, reason="conflict"))
            else:
                keep.append(f)
        approved = keep
    return Audit(
        {n: n if root(n) in conflicts else root(n) for n in people},
        tuple(approved),
        tuple(pending),
        tuple(sorted(affected)),
    )


def impact(records, mention):
    """Follow references toward derived objects only. A process never invalidates its siblings."""
    downstream = defaultdict(set)
    for key, r in records.items():
        kind, n = key
        for role, k, num in dependencies(n, r.data):
            if kind == "member" and role == "process":
                downstream[key].add((k, num))
            else:
                downstream[k, num].add(key)
        if kind == "description":
            downstream[key].add(("vector", n))
        if kind == "event":
            downstream[key].add(("event_vector", n))
    todo = [("name", mention)]
    touched = set()
    while todo:
        node = todo.pop()
        if node not in touched:
            touched.add(node)
            todo.extend(downstream[node])
    return tuple(sorted(touched))
