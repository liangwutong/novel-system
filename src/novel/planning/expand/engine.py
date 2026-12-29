"""Every branch starts from the same read-only chapter proposal."""

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.planning.chapter.protocol import Proposal

from .protocol import Blocked, Branch, Existing, Full, New, Pair, Same
from .tables import Table, check_fixed, lineage, patch, rebuilt
from .verify import inspect, reconnect


def _branch(c, base, old, spec, pin, revision):
    full = spec if isinstance(spec, Full) else None
    p = rebuilt(base, full) if full else patch(base, spec, historical=revision == 1)
    t = Table(p, full)
    groups, forward, reverse = lineage(old, t, full.来源映射 if full else None, c.editable)
    refs = inspect(t, c, old, reverse)
    links = reconnect(c, old, t, forward, reverse, full.引用表 if full else None, refs)
    normalized = t.proposal(p)
    check_fixed(old, t, forward, c.editable, normalized)
    data = dict(
        name=spec.分支标记, proposal=normalized, origins=groups, references=links, keys=t.keys
    )
    digest = fingerprint(
        [
            revision,
            c.scope,
            pin,
            spec.分支标记,
            normalized.model_dump(),
            [g.model_dump() for g in groups],
            [r.model_dump() for r in links],
            t.keys,
        ]
    )
    return Branch(**data, digest=digest)


def _expand(c, reply, revision):
    if type(reply) is dict:
        model = Blocked if "试写受阻" in reply else Existing if c.base else New
        reply = model.model_validate(reply)
    if isinstance(reply, Blocked):
        check(revision == 2 and reply.依据, "missing_evidence")
        for cite in reply.依据:
            lines = dict(c.material).get(cite.材料别号, "").splitlines()
            check(
                cite.引句.strip()
                and cite.段号 <= len(lines)
                and lines[cite.段号 - 1].count(cite.引句) == 1,
                "unverified_evidence",
            )
        return reply
    if c.base:
        check(
            isinstance(reply, Existing)
            and reply.基案指纹 == c.base_digest == fingerprint(c.base.model_dump()),
            "changed_base",
        )
        base = c.base
    else:
        check(isinstance(reply, New), "missing_proposal")
        base = Proposal.model_validate(reply.model_dump(exclude={"共同停点", "两案可变处"}))
    check(
        tuple((x.材料号, x.原句) for x in base.起点原句) == c.start and reply.共同停点 == c.stop,
        "changed_boundaries",
    )
    old = Table(base)
    inspect(old, c, old)
    pin = fingerprint(base.model_dump())
    by_name = {x.分支标记: x for x in reply.两案可变处}
    check(len(reply.两案可变处) == 2 and by_name.keys() == set(c.branch_names), "wrong_pair")
    check(revision == 2 or all(isinstance(x, Same) for x in by_name.values()), "historical_rebuild")
    branches = [_branch(c, base, old, by_name[name], pin, revision) for name in c.branch_names]
    return Pair(revision=revision, scope=c.scope, base=base, base_digest=pin, branches=branches)


def expand(common, reply):
    return _expand(common, reply, 2)


def legacy(common, raw):
    """Read-only v1 projection. Never used to answer a v2 task."""
    if isinstance(raw, dict) and isinstance(raw.get("两案可变处"), list):
        prior = raw["两案可变处"]
        check(all(isinstance(x, dict) for x in prior), "invalid_historical_pair")
        raw = dict(raw, 两案可变处=[{"模式": "同位替换", **branch} for branch in prior])
    return _expand(common, raw, 1)
