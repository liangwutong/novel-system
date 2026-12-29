"""An identity proposal can reuse one actual occurrence, never its spelling alone."""

from dataclasses import replace
from hashlib import sha256

import pytest

from novel.book.extract.protocol import Evidence, Relation
from novel.book.resolve import Proposal, verify
from tests.test_commission_resolve import group, person, proposal, sample

pytestmark = pytest.mark.offline


def cited(rows):
    result = sample(rows)
    for n, (_, para, text) in enumerate(rows, 1):
        ev = Evidence(1, para, 0, len(text), sha256(text.encode()).hexdigest())
        result[n] = replace(result[n], evidence=(ev,))
    return result


@pytest.mark.parametrize(
    "conflict",
    ["none", "file", "position", "missing", "role", "term", "exclusion", "repeat", "plural"],
)
def test_case_D03_shared_mention_requires_unique_compatible_evidence(conflict):
    word = "他们" if conflict == "plural" else "周原"
    text = word + "从医馆出来，又折回去给" + ("周原" if conflict == "repeat" else "孩子") + "取药。"
    a, b = person(1, word), person(2, word)
    rows = [(a, 1, text), (b, 1, text)]
    claims = cited(rows)
    e = claims[2].evidence[0]
    if conflict == "file":
        claims[2] = replace(claims[2], evidence=(replace(e, local_id=2),))
    if conflict == "position":
        claims[2] = replace(claims[2], evidence=(replace(e, start=1, end=e.end + 1),))
    if conflict == "missing":
        claims[2] = replace(claims[2], evidence=())
    if conflict == "role":
        a["身份"], b["身份"] = "前任", "继任"
    if conflict == "term":
        a["任期"], b["任期"] = "元年", "次年"
    if conflict == "exclusion":
        a["互斥候选"] = [2]
    answer = Proposal.model_validate(proposal(group(rows, "归为同一对象")))
    assert verify(answer, claims) == (() if conflict == "none" else None)


def test_case_D03_shared_mention_directory_preserves_batch_local_endpoints():
    from novel.book.resolve.materials import directory_entry

    rows = [
        (person(1, "姚山"), 1, "姚山先应允，后启程。"),
        (person(2, "姚山"), 1, "姚山先应允，后启程。"),
        (person(3, "冯霜"), 2, "冯霜候船。"),
    ]
    a, b, c = cited(rows).values()
    edge = Relation(
        首项="1",
        次项="2",
        关系="先于",
        下界="未说明",
        上界="未说明",
        单位="未说明",
        启用条件="未说明",
    )
    a = replace(a, item=a.item.model_copy(update={"关联事项": [edge]}))
    batch = {11: a, 23: b, 31: replace(c, batch=2, item=c.item.model_copy(update={"局部序号": 1}))}
    assert directory_entry(11, 1, edge, batch) == dict(
        来源候选号=11, 事项序号=1, 来源事项=edge.model_dump(), 首项可选=[11], 次项可选=[23]
    )
    ambiguous = edge.model_copy(update={"首项": "姚山", "次项": "未说明"})
    d = directory_entry(11, 2, ambiguous, batch)
    assert d["首项可选"] == [11, 23] and not d["次项可选"]
