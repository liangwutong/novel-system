"""Anonymous, grant-bound reading. Candidate numbers are resolved only inside the learning book."""

import json
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

from novel.core.rights import Action, Selection, Use
from novel.learning.compose import receipts
from novel.library.read import Admission, from_library
from novel.library.reading import Reading, events
from novel.library.selection import Selector
from novel.prompts.compile import Budget
from novel.storage.sqlite import Database
from ops.library import sandbox
from tests import test_gateway_approval as w
from tests.test_library_reading import WHO as STUDY
from tests.test_library_rights import NOW
from tests.test_library_selection import WHO as PICK

from .collection import issue, span
from .replay import script


def area(lines, lo, hi):
    return dict(起段=lo, 起点=0, 止段=hi, 止点=len(lines[hi - 1]))


def proof(n, lines, k):
    return dict(候选号=n, 段号=k, 起点=0, 原句=lines[k - 1])


def plan(tape, books, pages, *, dual, short):
    titles = ("末班车",) if short else ("潮契", "末班车") if dual else ("潮契",)
    candidates = []
    choices = []
    evidence = []
    compared = []
    count = 0
    for order, title in enumerate(titles, 1):
        page = pages[title]
        n = page.ref.number
        lines = books.originals[page.ref.version]
        lo, hi = (min(3, page.target.first), max(3, page.target.last)) if short else (1, 6)
        stop = dual and order == 1
        if not any(bound.covers(span(lines, lo, hi)) for bound in page.opened):
            tape.expect(
                "L05",
                "gather",
                dict(
                    决定="扩读原作",
                    候选号=n,
                    范围=[area(lines, lo, hi)],
                    所缺="补读行动前因与后果之间的原文。",
                ),
                "候选与目录",
            )
            count += 1
        evidence.append(proof(n, lines, 3 if short else 5))
        choices.append(
            dict(
                候选号=n,
                顺序=order,
                连读范围=[area(lines, lo, hi)],
                避用处=["不得借用人物与物件"],
                点读问题="",
                停读位置=[dict(段号=3, 止点=len(lines[2]))] if stop else [],
                停读理由="此处重新判断人物会否当即领取。" if stop else "",
            )
        )
        if dual:
            act, cost, later = (
                ("印泥推回去", "半月后", "两个印，终于对上了")
                if order == 1
                else ("没签结算单", "两盒饺子", "头一回喊了声师父")
            )
            compared.append(
                dict(
                    候选号=n,
                    前提="有人催促",
                    可选行动=[act, "立即办结"],
                    实际选择=act,
                    代价=cost,
                    后续影响=later,
                    选择依据=proof(n, lines, 5),
                    后果依据=proof(n, lines, 6),
                )
            )
        candidates.append((page, lines, stop))
    tape.expect("L05", "gather", dict(决定="结束取材"))
    tape.expect(
        "L05",
        "select",
        dict(
            结论="可用",
            原段依据=evidence,
            取舍理由="让人物以行动表态。",
            缺口=[],
            选段=choices,
            对读=compared,
        ),
        *(p["原句"] for p in evidence),
    )
    if short:
        return count
    for page, lines, stop in candidates:
        if stop:
            tape.expect(
                "L06",
                "stop",
                dict(
                    已证事实=[dict(内容="母亲提醒留存凭证", 依据=[1])],
                    可选去向=[dict(去向="继续查问", 限制=[1], 依据=[1])],
                    原句=[dict(段号=3, 起点=0, 原句=lines[2])],
                    回读位置=[area(lines, 3, 3)],
                ),
                lines[2],
            )
            tape.expect(
                "L06",
                "contrast",
                dict(
                    仍可成立=[],
                    新增依据=[
                        dict(段号=6, 起点=0, 原句=lines[5], 所见变化="印记相合", 关联去向=[1])
                    ],
                    受影响者=[dict(人物="周照", 依据=[1])],
                    连读范围=[area(lines, 1, 6)],
                ),
                lines[5],
            )
        n = page.ref.number
        cut = 4 if sum(map(len, lines[:4])) <= 94 else 3
        assert max(sum(map(len, part)) for part in (lines[:cut], lines[cut:])) <= 94
        for lo, hi in ((1, cut), (cut + 1, 6)):
            window = area(lines, lo, hi)
            tape.expect(
                "L06",
                "batch",
                dict(
                    已读范围=[window],
                    连读原段=[window],
                    仍可成立的解释=[
                        dict(判断="继续核查原件的去向", 依据=[proof(n, lines, hi)], 复查段=[])
                    ],
                    未解或跳过处=[],
                    接续位置="结束" if hi == 6 else f"{cut + 1}:0",
                ),
                lines[hi - 1],
            )
        tape.expect(
            "L06",
            "merge",
            dict(
                重读范围=[area(lines, 1, 6)],
                原句依据=[proof(n, lines, k) for k in (1, 3, 6)],
                反例=[],
                未读处=[],
                处理="可用",
                补读范围=[],
                遗漏影响="",
            ),
            *lines,
        )
    return count


@contextmanager
def study(path, main, books, raw, index):
    cfg = main.cfg
    ident = w.digest(raw)
    incoming = json.loads(raw)
    anon = incoming["匿名请求号"]
    alias = "learning_" + anon
    short = index == 4
    dual = index == 0
    retriever = books.access(ident, anon, incoming["用途凭证"])
    admit = Admission(retriever.access(ident), 2, 3)

    def access(q):
        return admit if q == ident else None

    with (
        Database(path / (alias + ".db"), subject=cfg.subject, book_id=alias) as db,
        sandbox(cfg.subject, alias, lambda: NOW) as stores,
        ExitStack() as stack,
    ):
        driver = script(db, cfg)
        reads = from_library(db, raw, retriever, books.scorer, access=access)
        first = reads.find()

        def name(v):
            return books.versions[v].prepared.edition.catalog.work_id

        pages = {name(p.ref.version): p for p in first.pages}
        assert len(pages) == len(first.pages) == len({p.group for p in first.pages})
        if not short:
            lanes = retriever.recall.lanes
            assert {"keyword", "original", "situation", "overview", "links"} <= lanes.keys()
            head = lanes["keyword"][:3]
            assert len({c.version for c in head}) == 3 and all(
                name(c.version) == "水门" for c in head
            )
            assert set(pages) == {"水门", "潮契", "末班车"}
            page = pages["潮契"]
            assert len({r.volume for r in page.directory}) == 2 and page.intervals

        def display(who, selected):
            use = Use(cfg.subject, alias, "summary", Action.DISPLAY, who)
            grants = {}
            items = []
            for p in selected:
                version = p.ref.version
                source = books.versions[version]
                grant = issue(stack, stores, source, use)
                grants[version] = grant
                items.append(Selection(grant, source.selection.bounds))
            reader = stores[2].reader(use, tuple(items), subranges=True)
            return driver.gateway(
                reader
            ), lambda q, ref: grants[ref.version] if q == ident else None

        gw, allow = display(PICK, first.pages)
        selector = Selector(gw, reads, PICK, allow, contrast=lambda _: dual)
        selected = (
            [pages["末班车"]]
            if short
            else [pages["潮契"], pages["末班车"]]
            if dual
            else [pages["潮契"]]
        )
        gw6, allow6 = (gw, None) if short else display(STUDY, selected)
        reading = Reading(
            gw6, selector, STUDY, allow6, budget=Budget(counter=lambda _, x: len(x)), net=94
        )
        count = plan(driver, books, pages, dual=dual, short=short)
        done = reading.run()
        assert not driver.queue and all(o.complete for o in done)
        assert tuple(o.part.ref for o in done) == tuple(p.ref for p in selected)
        report = reads.current()
        assert (report.queries, report.expansions) == (1, 2 - count)
        if not short:
            assert count >= 1 and any(
                any(x.covers(span(books.originals[p.ref.version], 2)) for x in p.opened)
                for p in report.pages
                if p.ref == pages["潮契"].ref
            )
        if dual:
            assert done[0].comparison
            stop, contrast = [
                msg
                for (role, mode), msg, _ in driver.calls
                if role == "L06" and mode in ("stop", "contrast")
            ]
            lines = books.originals[pages["潮契"].ref.version]
            assert (
                lines[2] in stop and all(x not in stop for x in lines[3:]) and lines[5] in contrast
            )
        audit = events(db)
        assert audit and all(ev.status == "accepted" and ev.sent and ev.received for ev in audit)
        assert any(ev.cited for ev in audit)
        before = len(driver.calls)
        assert reading.run() == done and report == reads.current()
        assert len(driver.calls) == before and events(db) == audit
        assert from_library(db, raw, retriever, books.scorer, access=access).current() == report

        def learned(q):
            assert ident == q and reads.current() == report
            for outcome in done:
                original = outcome.reading
                reader = reading.reader if outcome.part.long else selector.reader
                reader.recheck(original, original.fingerprint, original.use)
            return receipts(done)

        yield SimpleNamespace(
            identity=ident,
            learned=learned,
            links=learned(ident),
            selected=selected,
            outcome=done,
            driver=driver,
            publisher=stores[1],
        )
