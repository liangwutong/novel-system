"""G15. One synthetic TXT through L01–L03, the local index and L05–L06."""

from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.core.rights import Action, RightsError, Selection, Use
from novel.library.read import Admission
from novel.library.reading import Reading, events
from novel.library.retrieve import Access, Source
from novel.library.selection import Selector
from novel.prompts.compile import Budget
from novel.storage.sqlite import Database
from ops.learning_path import local_reads
from ops.library import sandbox
from ops.study_txt import ingest_txt
from tests import test_library_publish as publication
from tests.integration.learning.collection import Observed, issue
from tests.integration.learning.reading import area, proof
from tests.integration.learning.replay import config, script
from tests.test_lease import NOW
from tests.test_library_processes import TEXT
from tests.test_library_reading import WHO as STUDY
from tests.test_library_retrieve import ID, TOKEN, interval, query
from tests.test_library_selection import WHO as PICK

pytestmark = pytest.mark.offline
book, encoder = publication.book, publication.encoder


@pytest.fixture
def txt(monkeypatch):
    # Replace just the G01 fixture's input. The split, archive and C02 ingest are real.
    raw = (
        f"第一卷 寄物\r\n第一章 寄信\r\n{TEXT[0]}\r\n第二章 守门\r\n{TEXT[1]}\r\n"
        f"第二卷 会合\r\n第一章 报信\r\n{TEXT[2]}\r\n第二章 过河\r\n{TEXT[3]}"
    ).encode("utf-8-sig")

    def single(doc, files, store, check):
        metadata = asdict(doc)
        del metadata["chapters"]
        metadata["source_id"] = "自拟渡牌单文件版"
        return ingest_txt(raw, store=store, check=check, **metadata)

    monkeypatch.setattr("novel.library.ingest.ingest", single)
    return raw


def test_case_G15_txt_to_verified_cross_volume_reading(tmp_path, txt, book):
    stage, publisher, public, use, section, prepared, result, recipe, approve, index, evidence = (
        book
    )
    assert all(
        c.key.startswith(f"txt:{sha256(txt).hexdigest()}:") for c in prepared.manifest.chapters
    )
    assert result.version == prepared.version and not prepared.gaps
    release = stage.stage(use, section.grant, prepared=prepared, result=result, recipe=recipe)
    publisher.activate(use, section.grant, release.batch, expected=None)
    raw = query()
    key = sha256(raw).hexdigest()
    permit = Access(ID, TOKEN, use, (Source(section, ("行旅",)),))
    retriever = Observed(index, evidence, public, lambda q: permit if q == key else None)
    cfg = config(tmp_path)
    alias = "learning_" + ID
    with (
        Database(tmp_path / "read.db", subject=cfg.subject, book_id=alias) as db,
        sandbox(cfg.subject, alias, lambda: NOW) as stores,
        ExitStack() as stack,
        local_reads(
            db, raw, retriever, access=lambda q: Admission(permit, 1, 1) if q == key else None
        ) as reads,
    ):
        tape = script(db, cfg)
        (page,) = reads.find().pages
        assert [(r.volume, r.chapter) for r in page.directory] == [(1, 1), (1, 2), (2, 3), (2, 4)]
        assert page.ref.version == prepared.version
        lanes = retriever.recall.lanes
        assert {"keyword", "original", "links"} <= lanes.keys()
        (hit,) = lanes["keyword"]
        assert hit.batch == release.batch and hit.events == (1, 2, 3, 4)
        assert tuple(step.quote for step in hit.steps) == TEXT
        assert any("cause:2>4:reverse" in c.paths for c in lanes["links"])

        def display(who):
            use = Use(cfg.subject, alias, "summary", Action.DISPLAY, who)
            source = SimpleNamespace(prepared=prepared, selection=section)
            grant = issue(stack, stores, source, use)
            reader = stores[2].reader(use, (Selection(grant, section.bounds),), subranges=True)
            return tape.gateway(reader), lambda q, r: grant if q == key and r == page.ref else None

        gw5, allow5 = display(PICK)
        gw6, allow6 = display(STUDY)
        selector = Selector(gw5, reads, PICK, allow5, contrast=lambda _: False)
        reading = Reading(
            gw6, selector, STUDY, allow6, budget=Budget(counter=lambda _, x: len(x)), net=46
        )
        n = page.ref.number
        full = area(TEXT, 1, 4)
        tape.expect("L05", "gather", dict(决定="结束取材"))
        tape.expect(
            "L05",
            "select",
            dict(
                结论="可用",
                原段依据=[proof(n, TEXT, 4)],
                取舍理由="托付后到会合的经过。",
                缺口=[],
                选段=[
                    dict(
                        候选号=n,
                        顺序=1,
                        连读范围=[full],
                        避用处=["不得借用人物与渡牌"],
                        点读问题="",
                        停读位置=[],
                        停读理由="",
                    )
                ],
                对读=[],
            ),
            TEXT[3],
        )
        for lo, hi in ((1, 2), (3, 4)):
            window = area(TEXT, lo, hi)
            tape.expect(
                "L06",
                "batch",
                dict(
                    已读范围=[window],
                    连读原段=[window],
                    仍可成立的解释=[
                        dict(判断="渡牌留在南门", 依据=[proof(n, TEXT, hi)], 复查段=[])
                    ],
                    未解或跳过处=[],
                    接续位置="3:0" if hi == 2 else "结束",
                ),
                *TEXT[lo - 1 : hi],
            )
        tape.expect(
            "L06",
            "merge",
            dict(
                重读范围=[full],
                原句依据=[proof(n, TEXT, i) for i in (1, 2, 4)],
                反例=[],
                未读处=[],
                处理="可用",
                补读范围=[],
                遗漏影响="",
            ),
            *TEXT,
        )
        (done,) = reading.run()
        assert not tape.queue and done.complete and done.covered == (interval(1, 4),)
        assert done.reading.use.receiver == STUDY
        assert [e.received for e in events(db) if e.mode == "batch"] == [
            (interval(1, 2),),
            (interval(3, 4),),
        ]
        approve.revoke(section.grant)
        with pytest.raises(RightsError):
            reads.current()
