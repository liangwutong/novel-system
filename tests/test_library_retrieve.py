"""G05. G08 packet → approved G04 generation → G06 local candidates."""

import hashlib
from dataclasses import replace

import pytest

from novel.core.rights import Action, RightsError, Window
from novel.learning.question.protocol import Example, Permit, Span, render
from tests import test_library_publish
from tests.test_library_processes import TEXT

book, encoder = test_library_publish.book, test_library_publish.encoder

pytestmark = pytest.mark.offline
ID, TOKEN = "4" * 32, "3" * 64


def query(text="过河", kind="跨卷过程", avoid="无"):
    return render(
        Example(
            决定="请求范例",
            眼前写法=text,
            关系与处境="早先他人留下的信物让双方最终会合",
            需读范围=Span(起="作出选择", 止="最终会合", 粒度=kind),
            回避条件=avoid,
        ),
        Permit(TOKEN, 1, 1),
        ID,
    )


def test_case_G05_missing_approval_or_injected_question_never_opens_library():
    from novel.core.rights import Use
    from novel.library.retrieve import Access, Retriever

    valid = query()
    ok = Access(ID, TOKEN, Use("测试", "例", "目的", Action.SEARCH), ())
    for incoming, permit in [
        (valid, None),
        (valid, replace(ok, token="5" * 64)),
        (valid, replace(ok, anonymous="a" * 32)),
        (valid, replace(ok, use=replace(ok.use, mode=Action.COMPARE))),
        (valid[:-1] + ',"标题":"不应出现"}'.encode(), ok),
        (valid + b"\n", ok),
        (valid.replace(b":1,", b":0,"), ok),
    ]:
        service = Retriever(None, None, None, lambda _, p=permit: p)
        with pytest.raises(RightsError):
            service.search(incoming)

    sequence = iter((ok, None))
    with pytest.raises(RightsError, match="stale_approval"):
        Retriever(None, None, None, lambda _: next(sequence)).search(valid)


def test_case_G05_avoidance_or_analogy_cannot_assign_a_genre():
    from novel.library.retrieve.model import decode, directions

    for text in ("不要模仿题材〔商战〕", "怎样避免官场黑话", "题材〔未完"):
        q, _, _ = decode(query(text, avoid="题材〔仙侠〕"))
        assert not directions(q)


def interval(n, last=None):
    last = last or n
    return Window(n, 0, last, len(TEXT[last - 1]))


def sparse(result):
    """Retain scene three but remove its event and process dependencies."""
    from novel.library.evidence import Awareness, Description, Event, Member, Quote, Record

    (group,) = result.groups
    rows = []
    for row in group.records:
        item = row.data
        if isinstance(item, (Event, Member)) and item.scene == 3 or isinstance(item, Awareness):
            continue
        if isinstance(item, Member) and item.scene == 4:
            row = replace(row, data=item.model_copy(update=dict(position=3, skipped=interval(3))))
        rows.append(row)
    rows.append(
        Record(
            950,
            Description(target="volume", object_id=2, search="重逢", voice="动作", revision="1"),
            (Quote(result.version, 4, TEXT[3]),),
            True,
        )
    )
    return replace(result, groups=(replace(group, records=tuple(rows)),))


def test_case_G05_real_keyword_reverse_edge_daily_neighbor_and_scope(book, monkeypatch):
    from novel.library.retrieve import Access, Retriever, Source

    stage, publisher, public, use, section, prepared, result, recipe, approve, index, evidence = (
        book
    )
    release = stage.stage(
        use, section.grant, prepared=prepared, result=sparse(result), recipe=recipe
    )
    publisher.activate(use, section.grant, release.batch, expected=None)
    source = Source(section, ("行旅",))
    assert Source.from_prepared(section, prepared).genres == prepared.manifest.genres
    with pytest.raises(RightsError, match="wrong_edition"):
        Source.from_prepared(
            replace(section, grant=replace(section.grant, catalog="1" * 64)), prepared
        )
    permit = Access(ID, TOKEN, use, (source,), genres=("商战",))
    raw = query()
    key = hashlib.sha256(raw).hexdigest()
    service = Retriever(
        index, evidence, public, lambda fingerprint: permit if fingerprint == key else None
    )
    with pytest.raises(RightsError):
        service.search(query("南门"))
    result = service.search(raw)
    assert result.identity == key and result.genres == ("商战",)
    lanes = result.lanes
    (found,) = lanes["keyword"]
    assert found.rank == 1 and found.version == prepared.version and found.batch == release.batch
    assert found.group == prepared.edition.group and found.genres == ("行旅",)
    scoped = query("长篇局部。题材〔市井、悬疑、市井〕怎样在过河时让承诺落空？")
    picked = Retriever(
        index,
        evidence,
        public,
        lambda k: replace(permit, genres=()) if k == hashlib.sha256(scoped).hexdigest() else None,
    ).search(scoped)
    assert picked.genres == ("市井", "悬疑")
    assert picked.question.关系与处境 == result.question.关系与处境
    assert any(c.genres == ("行旅",) for lane in picked.lanes.values() for c in lane)
    assert found.hit == interval(4) and found.target == interval(1, 4) and found.process == 1
    assert found.complete and found.steps[-1].skipped_people == (3,)
    assert found.quote == TEXT[3] and found.events == (1, 2, 4) and found.has_event
    assert [s.quote for s in found.steps] == [TEXT[0], TEXT[1], TEXT[3]]
    assert found.steps[-1].skipped == interval(3) and [s.chapter for s in found.steps] == [1, 2, 4]
    assert any("cause:2>4:reverse" in c.paths and c.hit == interval(2) for c in lanes["links"])
    assert any("cause:2>4:forward" in c.paths and c.hit == interval(4) for c in lanes["links"])
    assert any("volume:2" in c.paths and c.target == interval(1, 4) for c in lanes["overview"])
    assert all(
        0 < len(v) <= 20 and [c.rank for c in v] == list(range(1, len(v) + 1))
        for v in lanes.values()
    )

    def ask(message, access):
        return Retriever(index, evidence, public, lambda _: access).search(message)

    seen = []
    original = index.encoder.encode

    def observe(texts):
        seen.extend(texts)
        return original(texts)

    monkeypatch.setattr(index.encoder, "encode", observe)
    daily = ask(query("当面告诉", "场景", "过河"), permit)
    (line,) = daily.lanes["keyword"]
    assert line.quote == TEXT[2] and not line.has_event and interval(2) in line.neighbors
    assert any(x.hit == interval(3) for x in daily.lanes["original"])
    assert "过河" not in "".join(seen)
    assert all("过河" not in c.quote for v in daily.lanes.values() for c in v)
    assert daily.excluded

    subset = replace(section, bounds=interval(4))
    limited = ask(raw, replace(permit, sources=(Source(subset),)))
    assert "links" not in limited.lanes
    for lane in limited.lanes.values():
        for c in lane:
            assert c.gaps and not c.complete and c.target == interval(4)
            assert not c.neighbors and all(s.window == interval(4) for s in c.steps)
    assert limited.lanes["keyword"]
    approve.revoke(section.grant)
    with pytest.raises(RightsError):
        service.search(raw)
