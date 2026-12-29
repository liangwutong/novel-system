"""H16. A change of viewpoint never changes the source of a provisional event."""

from dataclasses import replace

import pytest

from novel.core.length import count
from novel.core.material import Domain, Kind, Source, Span, TextVersion
from novel.core.rights.policy import fingerprint
from novel.storage.material import LocalMaterialStore
from novel.verify import extract
from novel.writing.draft.handoff import Candidate
from tests.test_candidate_extract import answer, quote, statement
from tests.test_transfer import action, item

pytestmark = pytest.mark.offline

FIRST = (
    "沈禾把原账册递给许川，许川当场接过原账册。\n沈禾离开了渡口。\n许川低声对船夫说：“今夜不走。”"
)
SECOND = "沈禾走到桥头，回头问：“今夜开船吗？”"


def reply(first, last=None):
    last = last or first
    rows = []
    lines = 0
    if first == 1:
        a, b, c = FIRST.splitlines()
        held = item(a)
        held["感知者"] = [dict(原称=w, 所见所闻="许川当场接过原账册") for w in ("沈禾", "许川")]
        leave = action(b, "沈禾", "位置", "离场", "已离开", "沈禾离开了渡口")
        leave.update(
            前态="在渡口",
            感知者=[dict(原称=w, 所见所闻="沈禾离开了渡口") for w in ("沈禾", "许川")],
            引句=[quote(b, 2)],
        )
        said = dict(
            statement("言语", c),
            主体="许川",
            对象="船夫",
            前态="待证",
            后态="已说出",
            感知者=[dict(原称="许川", 所见所闻="今夜不走")],
            引句=[quote(c, 3)],
            附项=dict(命题="今夜不走", 听者=["船夫"], 来源="本人发言"),
        )
        rows.extend((held, leave, said))
        lines = 3
    if last == 2:
        lines += 1
        asked = dict(
            statement("言语", SECOND),
            主体="沈禾",
            对象="渡口",
            前态="待证",
            后态="追问",
            感知者=[dict(原称="沈禾", 所见所闻="今夜开船吗")],
            引句=[quote(SECOND, lines)],
            附项=dict(命题="今夜开船吗", 听者=[], 来源="本人发问"),
        )
        rows.append(asked)
    return answer(*rows, coverage=range(1, lines + 1))


def candidate(tmp_path, scene, text, *, book="渡口", branch="主支", last=None, parts=()):
    writer = parts[-1].candidate.writer if parts else 100 + scene
    revision = parts[-1].candidate.revision + 1 if parts else 1
    ref = Source(Domain.CANDIDATE, book, writer, revision, branch)
    store = LocalMaterialStore(tmp_path, book)
    version = TextVersion.load(
        store, *(store.put(ref, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    manifest = dict(
        plan="核准1",
        chapter=1,
        writer=writer,
        branch=branch,
        revision=revision,
        scene=scene,
        last_scene=last or scene,
    )
    if parts:
        manifest["segments"] = [p.digest for p in parts]
    return Candidate(
        1 if parts else 10 + scene,
        writer,
        1,
        branch,
        revision,
        count(text),
        version,
        text,
        writer + 100,
        writer + 200,
        manifest,
    )


def part(tmp_path, scene, text, data, **kw):
    doc = candidate(tmp_path, scene, text, **kw)
    owned = tuple(Span(p.number, 0, p.end - p.start) for p in doc.version.paragraphs)
    a = extract.verify(extract.Extract.model_validate(data), doc, 1, 1, owned)
    return extract.Aggregate(
        doc, owned, a.changes, a.doubts, a.unfinished, fingerprint([doc.manifest, data])
    )


def test_case_H16_ordered_rebase_preserves_receipt_and_empty_transition(tmp_path):
    from novel.writing.scenes.assemble import rebase, text_of

    first = part(tmp_path, 1, FIRST, reply(1))
    empty = part(tmp_path, 2, "舟影模糊。\r\n\r\n风小了。\n", answer(coverage=(1, 2, 3)))
    second = part(tmp_path, 3, SECOND, reply(2))
    parts = first, empty, second
    text = FIRST + "\n舟影模糊。\r\n\r\n风小了。\n" + SECOND
    assert text_of(parts) == text
    doc = candidate(tmp_path, 1, text, parts=parts, last=3)
    merged = rebase(parts, doc)
    assert merged.coverage[4] == Span(5, 0, 0)
    assert merged.changes[-1].key == (3, 1)
    assert merged.changes[-1].item.引句[0].段号 == 7
    assert merged.changes[-1].source.quote == SECOND
    assert merged.changes[-1].mentions[0].quote == "沈禾"
    for event in merged.changes:
        for q in (*event.citations, *event.mentions):
            assert doc.version.verify(q) == q.quote
    assert second.changes[0].item.引句[0].段号 == 1
    assert len(merged.coverage) == 7 and rebase(parts, doc) == merged


def test_case_H16_repeated_verbatim_scene_keeps_distinct_clues_and_ability(tmp_path):
    from novel.writing.scenes.assemble import rebase, text_of

    line = "沈禾借风势扬帆。"
    detail = dict(
        能力原称="扬帆",
        阶段="使用",
        器具="帆",
        环境="风",
        成本="待证",
        持续="待证",
        限制="待证",
        结果="扬帆",
        必要条件依据=[quote("借风势")],
    )
    event = dict(statement("能力", line), 对象="帆", 感知者=[], 附项=detail)
    data = answer(event)
    data["待辨"] = [dict(所疑="风力不明", 可能所指=[], 引句=[quote("风势")])]
    data["未完"] = [dict(事项="靠岸", 在场者=["沈禾"], 已到哪一步="扬帆", 引句=[quote(line)])]
    parts = tuple(part(tmp_path, n, line, data) for n in (1, 2))
    doc = candidate(tmp_path, 1, text_of(parts), parts=parts, last=2)
    merged = rebase(parts, doc)
    for rows in (merged.changes, merged.doubts, merged.unfinished):
        assert [v.item.引句[0].段号 for v in rows] == [1, 2]
        assert [v.key for v in rows] == [(1, 1), (2, 1)]
    event = merged.changes[1]
    assert event.item.附项.必要条件依据[0].段号 == 2
    assert event.requirements[0].spans == (Span(2, 2, 5),)
    assert merged.unfinished[1].mentions[0].spans[0].paragraph == 2
    a, b = parts
    with pytest.raises(ValueError):
        rebase((a, replace(b, changes=a.changes)), doc)
    with pytest.raises(ValueError):
        rebase((a, replace(b, coverage=())), doc)
    with pytest.raises(ValueError):
        rebase((a, replace(b, digest="d" * 64)), doc)
    with pytest.raises(ValueError):
        rebase(parts, replace(doc, text=doc.text + "。"))
    with pytest.raises(ValueError):
        rebase((b, a), doc)
    for args in (dict(book="别书"), dict(branch="弃稿")):
        with pytest.raises(ValueError):
            rebase(parts, candidate(tmp_path, 1, doc.text, parts=parts, last=2, **args))


def test_case_H16_empty_batch_and_split_line_do_not_shift_a_later_receipt(tmp_path):
    from novel.writing.scenes.assemble import rebase, text_of

    still = part(tmp_path, 1, "不见来船。\r", answer())
    still = replace(still, coverage=(Span(1, 0, 2), Span(1, 2, 5)), batches=2)
    data = reply(2)
    data["覆盖范围"] = [1, 2]
    data["变化"][0]["引句"] = [quote(SECOND, 2)]
    next_scene = part(tmp_path, 2, "\n" + SECOND, data)
    parts = (still, next_scene)
    text = text_of(parts)
    assert text == "不见来船。\r\n\n" + SECOND
    chapter = candidate(tmp_path, 1, text, parts=parts, last=2)
    complete = rebase(parts, chapter)
    assert complete.batches == 3
    assert complete.coverage[:3] == (*still.coverage, Span(2, 0, 0))
    assert complete.changes[0].key == (3, 1)
    assert complete.changes[0].source.spans == (Span(3, 0, len(SECOND)),)
    assert complete.changes[0].source.source != next_scene.changes[0].source.source
    modified = next_scene.changes[0]
    changed = modified.item.model_copy(
        update={"引句": [modified.item.引句[0].model_copy(update={"段号": 1})]}
    )
    with pytest.raises(ValueError, match="wrong_scene_quote"):
        rebase((still, replace(next_scene, changes=(replace(modified, item=changed),))), chapter)
