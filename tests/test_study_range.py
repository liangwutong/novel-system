"""G15. One complete file, an interior pilot across a volume boundary and the real local index."""

from dataclasses import asdict, replace

import pytest

from novel.core.rights import Action, Grant, RightsError, Rule, Selection
from ops.study_txt import ingest_txt
from tests import test_library_processes as story
from tests import test_library_publish as publication
from tests.test_active_library import native_tapes as native_tapes

pytestmark = pytest.mark.offline
encoder = publication.encoder


def novel():
    selected = {9: story.TEXT[0], 10: story.TEXT[1], 11: "\n".join(story.TEXT[2:])}
    chunks = []
    for i in range(1, 23):
        if i in (1, 11):
            chunks.append("第一卷 江南" if i == 1 else "第二卷 北岸")
        chunks.extend([f"第{i}章 归程", selected.get(i, f"界外机密第{i}处，落款是陌客。")])
    return "\n".join(chunks).encode()


@pytest.fixture
def interior(tmp_path, monkeypatch):
    from novel.library.scenes import Scenes

    raw = novel()
    seen = []

    def single(doc, files, store, check):
        metadata = asdict(doc)
        del metadata["chapters"]
        # A different complete original must have its own immutable archive key.
        metadata.update(work_id="区间试验二十二章", source_id="长篇受控单文件", total=22)
        full = ingest_txt(raw, store=store, check=check, **metadata)
        seen.append(full)
        return full.for_chapters(9, 11)

    old = Scenes.run

    def process(self):
        self.limit = 30
        answer = old(self)
        assert [c for c, _ in answer.chapters] == [9, 10, 11]
        assert all(b.readable.first >= 9 and b.readable.last <= 12 for b, _ in answer.annotations)
        return answer

    original = story.evidence

    def absolute(*numbers):
        return [dict(m, 段号=m["段号"] + 8) for m in original(*numbers)]

    monkeypatch.setattr("novel.library.ingest.ingest", single)
    monkeypatch.setattr(story, "evidence", absolute)
    monkeypatch.setattr(Scenes, "run", process)
    return seen


def test_case_G15_range_only_annotations_and_recovery(tmp_path, monkeypatch, interior):
    with story.source(tmp_path, monkeypatch) as (service, tape, grant, ledger):
        view = service.review.prepared
        (full,) = interior
        assert len(full.manifest.chapters) == 22 and full.version == view.version
        assert view.chapter_range == (9, 11) and view.sections[0].first == 9
        tape.frames = [
            (("L02", "main"), story.proposal()),
            *story.review((2, 4), kind="因果"),
            *story.review((3,), kind="当场听见"),
        ]
        result = service.run()
        assert result.paths and not tape.frames
        assert all("界外机密" not in text for _, text in tape.calls)
        assert all(key != ("L02", "merge") for key, _ in tape.calls)
        count = len(tape.calls)
        assert service.run() == result and len(tape.calls) == count
        with pytest.raises(RightsError):
            service._read(full.sections)


@pytest.fixture
def book(interior, request, monkeypatch):
    # C01 verifies the full self-authored original locally. All model, search,
    # comparison and embedding permissions are limited to the pilot chapters.
    def source_grant(*args):
        grant = Grant(*args)
        local = tuple(
            Rule(a, interior[0].sections[0]) for a in (Action.READ, Action.RETAIN, Action.PARSE)
        )
        return replace(grant, rules=(*grant.rules, *local))

    monkeypatch.setattr("tests.test_library_scenes.Grant", source_grant)
    return request.getfixturevalue("pilot")


pilot = publication.book


def test_case_G15_range_published_partial_edition(book, interior):
    stage, publisher, public, use, section, prepared, result, recipe, _, index, evidence = book
    assert all(
        rule.bounds == section.bounds
        for rule in section.grant.rules
        if rule.receiver is not None
        or rule.action not in (Action.READ, Action.RETAIN, Action.PARSE)
    )
    release = stage.stage(use, section.grant, prepared=prepared, result=result, recipe=recipe)
    publisher.activate(use, section.grant, release.batch, expected=None)
    assert release.chapter_range == (9, 11)
    assert release == public.current(use, section.grant)
    assert {r.bounds for r in release.indexes} == {section.bounds}
    chosen = next(r for r in release.indexes if r.mode == use.mode.value)
    assert [h.citation.quote for h in index.ordered(use, section, chosen)] == list(story.TEXT)
    assert index.semantic(use, section, chosen, "托付信物")
    assert not index.keyword(use, section, chosen, "界外机密")
    assert evidence.read(use, section, kind="member", event=4)
    with pytest.raises(RightsError):
        index.ordered(use, Selection(section.grant, interior[0].sections[0]), chosen)
    with pytest.raises(RightsError):
        stage.stage(use, section.grant, prepared=interior[0], result=result, recipe=recipe)
