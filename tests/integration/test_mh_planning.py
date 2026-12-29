"""MH. Same commission, distinct example extents. Reading is not by itself adoption."""

import json
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256

import pytest

from novel.core.rights import Action, Rule, Selection, Window
from novel.learning.compose import Composer, Offer, receipts
from novel.learning.receipts import Ledger, Provenance
from novel.library import ingest
from novel.planning.alternatives import Examples
from novel.planning.alternatives.protocol import mapping
from novel.writing.examples import Access
from ops.plan_study import PlanStudy
from tests import test_alternatives_chain as wiring
from tests import test_library_prefix as prefix
from tests import test_library_reading as long
from tests import test_library_selection as select
from tests import test_planning_book as book
from tests.test_alternatives import ballot
from tests.test_alternatives_chain import ready as ready
from tests.test_alternatives_chain import source as source
from tests.test_release_projection import released as released

pytestmark = pytest.mark.offline
VOLUMES = (prefix.EARLY + prefix.AFTER, prefix.RIGHT + "守门人回来时，他还站在台阶下。")


@contextmanager
def process(tmp_path, raw, plan):
    """Keep the real signed directory, pages and permits. Only retrieval rank is predetermined."""
    topic = json.loads(raw)["匿名请求号"]
    workspace = select.workspace
    chapter = ingest.Chapter

    @contextmanager
    def books(*args, **kwargs):
        nonlocal edition
        with workspace(*args, **kwargs) as pack:
            edition = pack[0][1]
            yield pack

    edition = None
    folder = tmp_path / "volumes"
    folder.mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(select, "ID", topic)
        patch.setattr(select, "BOOK", "learning_" + topic)
        patch.setattr(select, "render", lambda *_: raw)
        patch.setattr(select, "workspace", books)
        patch.setattr(ingest, "Chapter", lambda n, *args, **kw: chapter(n, *args, volume=n, **kw))
        with long.session(folder, lines=VOLUMES) as d:
            assert [r.volume for r in edition.edition.catalog.lines] == [1, 2]
            d.tape.frames = [
                *prefix.approval(),
                (prefix.STOP, prefix.first()),
                (prefix.CONTRAST, prefix.later(prefix.RIGHT)),
                *prefix.ordinary(),
            ]
            (outcome,) = d.reading.run(focus="秘密与重释")
            assert outcome.complete and outcome.comparison and not d.tape.frames
            assert d.reading.run(focus="秘密与重释") == (outcome,)
            calls = dict(d.tape.calls)
            before = calls[prefix.STOP]
            assert (
                prefix.EARLY in before and prefix.AFTER not in before and prefix.RIGHT not in before
            )
            assert prefix.RIGHT in calls[prefix.CONTRAST]
            assert all(
                all(t not in msg for t in (plan.book, "沈禾", "许川", "原账册"))
                for _, msg in d.tape.calls
            )

            (link,) = receipts((outcome,))
            assert link.ref.request == sha256(raw).hexdigest()
            assert not link.short and link.windows == (Window(1, 0, 2, len(VOLUMES[1])),)
            reader = replace(d.selector.reader, project=plan.book)
            full = link.windows[0]
            grant = replace(
                d.grant,
                project=plan.book,
                purpose=wiring.USE.purpose,
                name="核验",
                rules=tuple(Rule(a, full) for a in (Action.READ, Action.SEARCH, Action.COMPARE)),
            )
            provider = (None, lambda *_: (edition, reader, Selection(grant, full), d.ledger))
            port, _, compare, _ = wiring.screening._comparison(
                provider, plan.store, plan.book, reader.subject
            )
            host = replace(plan.receivers["P01"], provider="deepseek")
            offer = replace(
                grant,
                name="全书对案",
                purpose="planning",
                rules=(
                    Rule(Action.READ, full),
                    Rule(Action.DISPLAY, full, host),
                    Rule(Action.SEND, full, host),
                    Rule(Action.JOINT, full, wiring.REVIEWER),
                    Rule(Action.SEND, full, wiring.REVIEWER),
                ),
            )
            d.ledger.issue(offer)
            early = (outcome.comparison.prefix, sha256(before.encode()).hexdigest())
            origin = Provenance(
                link.ref,
                next(p.group for p in d.reads.current().pages if p.ref == link.ref),
                "4" * 64,
                d.reads.permit.sources[0].selection.grant.fingerprint,
                compare,
                early,
            )
            # Replay the real handoff from a two-volume L06 outcome, including the
            # exact message seen before later evidence was disclosed.
            service = PlanStudy(
                reader,
                port,
                lambda _: wiring.PERMIT,
                lambda _: d.reading,
                lambda ref: Access(offer, compare) if ref == link.ref else None,
                focus="秘密与重释",
            )
            calls = len(d.tape.calls)
            restored = service._examples(plan, raw)
            assert restored == Examples((link,), (Offer(link.ref, offer),), (origin,))
            assert len(d.tape.calls) == calls
            with pytest.raises(PermissionError, match="wrong_selection"):
                service._examples(plan, raw + b" ")
            yield reader, port, restored


@pytest.mark.parametrize("cross_volume", [False, True], ids=["scene", "process"])
def test_case_MH_independent_proposal_reaches_one_book_plan(
    released, ready, tmp_path, cross_volume
):
    module, case, _, before = ready
    plan = book.send(ready, "P01", "main", book.plan())
    reading = dict(wiring.q.SAMPLE)
    if cross_volume:
        reading.update(需读范围=dict(起="初次等待", 止="相见", 粒度="跨卷过程"))
    tape = wiring.Tape()
    tape.frames = [(("L04", "main"), reading), wiring.APPROVE]
    raw = wiring.controller(plan, tape, case).request()
    assert raw and not tape.frames
    data = json.loads(raw)
    assert data["需读范围"] == reading["需读范围"]
    assert set(data) == {
        "眼前写法",
        "需读范围",
        "回避条件",
        "关系与处境",
        "匿名请求号",
        "用途凭证",
        "预算",
    }
    assert all(x not in raw.decode() for x in (plan.book, "许川", "原账册", "沈禾", "渡口候人"))
    example = process if cross_volume else wiring.learn
    with example(tmp_path, raw, plan) as (reader, port, examples):
        flow = wiring.controller(plan, tape, case, reader=reader, port=port)
        changed = book.plan()
        volume = changed["分卷草案"][0]
        volume["经历"] = "停航查账"
        volume["关键行动"][0]["行动"]["描述"] = wiring.LINE
        second = book.review()
        second["核对项"][1]["原句"] = wiring.LINE
        order = mapping(flow.next_task() + 4)
        pair = (wiring.LINE, book.ACT) if order else (book.ACT, wiring.LINE)
        choice = "甲乙"[order ^ cross_volume]
        tape.frames = [
            (("P02", "book"), book.review()),
            wiring.APPROVE,
            (("P01", "alternate"), changed),
            (("P02", "book"), second),
            (("P09", "main"), ballot(*pair, choice)),
        ]

        def supply(payload):
            assert payload == raw
            return examples

        adopted = flow.adopt(supply)
        assert not tape.frames and adopted.actual.memory == before.memory
        assert (
            wiring.controller(plan, tape, case, reader=reader, port=port).adopt(
                lambda _: pytest.fail()
            )
            == adopted
        )
        calls = dict(tape.calls)
        alternate = calls["P01", "alternate"]
        comparison = calls["P09", "main"]
        excerpts = VOLUMES if cross_volume else select.TEXT[:1]
        for text in excerpts:
            assert text in alternate and text not in comparison
        assert all(
            x not in alternate
            for x in ("渡口候人", "动作先于请求", "请人开门", "全程摘要", "点读问题")
        )
        assert [r for r, m in tape.calls if r[0] == "P02"] == [("P02", "book")] * 2

        # Reopen G13 from the actual book, without allowing a new read or generation.
        gateway = flow.plan.gateway
        log = Ledger(
            gateway,
            Composer(gateway.authority, resolve=pytest.fail, learned=pytest.fail),
            context=pytest.fail,
        )
        (link,) = examples.links
        (packet,) = log.find(version=link.ref.version)
        trace = log.trace(packet)
        assert trace.transport == "complete" and trace.anonymous == data["匿名请求号"]
        assert trace.state == ("已选" if cross_volume else "已发送") and not trace.chapters
        (row,) = trace.sources
        assert row["evidence"]["windows"] == [asdict(w) for w in link.windows]
        assert row["evidence"]["link"]["receipt"] == link.receipt
        assert bool(row["evidence"]["prefix"]) == cross_volume
        assert bool(trace.adoption) == cross_volume and not trace.quarantine
        final = plan.db.read(lambda c: module.results(c, adopted.actual))
        assert final.proposal.model_dump() == (changed if cross_volume else book.plan())
        assert final.graph.actions[1].行动.描述 == (wiring.LINE if cross_volume else book.ACT)
