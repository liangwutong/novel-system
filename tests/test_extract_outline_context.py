"""D02. The full reading and the disjoint extraction obligations have different bounds."""

import json

import pytest

from novel.book import extract
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch.authority import Authority
from novel.prompts.routes import FLASH, PRO
from novel.workflow.lease import LeaseService
from ops import story_serial
from ops.story_gateway import assemble, standard_roles
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import entry, meter
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline

STORY = [
    "小说从移交的前一天开始。",
    "",
    "兄妹在河谷住了十年。",
    "兄长林舟现在保管师父传下的剑。",
    "第二天林舟亲手将这柄剑送给阿宁。",
    "当晚林舟收到归队的调令。",
    "三年后母亲告诉阿宁，林舟已经战死。",
    "她信了。",
    "可林舟还活着。",
    "他换了名字，潜伏在敌营。",
    "阿宁直到查清那封军报的来历才知道真相。",
    "次日她用了那柄剑将他救回。",
    "兄妹终于在河谷重逢。",
]


def account(cat, rt):
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    return Accounting(
        Ledger(cat, rt), tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    )


def test_case_D02_whole_outline_is_context_not_evidence(commission, tmp_path):
    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_text("\n".join(STORY))
    (tmp_path / "files.json").write_text("[]")
    book = submit()["book_id"]
    calls = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            if envelope["context"]["purpose"] == "probe":
                reply = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                first, last, expected = batches[len(calls)]
                assert fingerprint == expected
                user = json.loads(envelope["body"])["messages"][1]["content"]
                assert "动作主体" in user and "否定" in user and "开篇" in user
                offsets = [user.index(text) for text in STORY if text]
                assert offsets == sorted(offsets) and all(user.count(s) == 1 for s in STORY if s)
                items = []
                coverage = []
                for n in range(first, last + 1):
                    text = STORY[n - 1]
                    action = {
                        4: ("林舟", "持有", "剑", "开场"),
                        5: ("林舟", "送给", "剑交给阿宁", "未来硬要求"),
                        12: ("她", "救回", "他", "未来硬要求"),
                    }.get(n)
                    if action:
                        name, verb, target, kind = action
                        item = entry(len(items) + 1, n, text, kind, verb)
                        item["原称与内容"].update(原称=name, 内容=target, 性质="叙述")
                        items.append(item)
                    coverage.append(dict(段号=n, 条目序号=[len(items)] if action else []))
                reply = dict(条目=items, 段落覆盖=coverage, 待回查=[])
                calls.append(fingerprint)
            frame = event(FLASH, encode(reply).decode(), "stop", stream=False, usage=meter(350, 80))
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    with catalog_database(cfg) as cat:
        meterbook = account(cat, rt)

        def run(**kwargs):
            return story_serial.run(cfg, meterbook, book_id=book, replay=Tape(), **kwargs)

        assert run()["stage"] == "D02_pending" and not calls
        with book_database(cfg, book) as db:
            batches = db.read(
                lambda c: c.execute(
                    "SELECT first_no,last_no,packet FROM extract_batches ORDER BY batch"
                ).fetchall()
            )
            rows = db.read(lambda c: extract.read(c, book, book_store(cfg, book)))
            first, last, _ = batches[0]
            wrong = entry(1, last + 1, STORY[last], "前史", "相遇")
            invalid = extract.Extract.model_validate(dict(条目=[wrong], 段落覆盖=[], 待回查=[]))
            assert extract.assess(invalid, rows, range(first, last + 1))[1] == "citation_scope"
        assert 1 < len(batches) < len(STORY) // 2
        assert run(send=True)["stage"] == "D02_pending" and len(calls) == 1
        assert run(through="I01", send=True)["stage"] == "D02"
        assert run(through="I01", send=True)["stage"] == "D02"
    with book_database(cfg, book) as db:
        saved = db.read(lambda c: extract.results(c, book))
        assert len(calls) == len(saved) == len(batches)
        assert [(r.item.原称与内容.动作, r.state) for b in saved for r in b.candidates] == [
            ("持有", "候选"),
            ("送给", "待办"),
            ("救回", "待办"),
        ]
        assert [r.段号 for batch in saved for r in batch.coverage] == list(range(1, len(STORY) + 1))


@pytest.mark.parametrize("lay", ["original", "limited"])
def test_case_D02_whole_outline_restart_keeps_old_packets(commission, tmp_path, lay, monkeypatch):
    cfg, rt, submit = commission
    (tmp_path / "book.txt").write_text("\n".join(STORY))
    book = submit()["book_id"]

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected_transport")

    forbidden.runtime = rt
    with book_database(cfg, book) as db, catalog_database(cfg) as cat:
        who = story_serial.road.RECEIVER
        roles = tuple(r for r in standard_roles(who) if r.receiver.role == "I01")
        story = assemble(
            cfg,
            LeaseService(db, rt),
            Authority(lambda *_: "c" * 64),
            account(cat, rt),
            roles,
            replay=forbidden,
        )

        def worker(**kwargs):
            return extract.Extraction(
                story.gateway,
                book_store(cfg, book),
                who,
                profile=story.profiles["I01"],
                guided=True,
                **kwargs,
            )

        old = worker(batch_budget=740, story_context=lay == "limited")
        # Simulate a measured service window that fits a local packet only.
        # Restarting with more room must not expand the frozen responsibility.
        if lay == "limited":
            from novel.prompts.compile import CompileError

            prepare = story.gateway.prepare

            def limited(job):
                if any("大纲背景" in b.text for b in job.blocks):
                    raise CompileError("split_required")
                return prepare(job)

            with monkeypatch.context() as m:
                m.setattr(story.gateway, "prepare", limited)
                steps = old.schedule()
        else:
            steps = old.schedule()
        first = old._batch(1)
        current = worker(story_context=True)
        assert current.schedule() == steps
        restored, _, _ = current._restore(first)
        assert story.gateway.prepare(restored).frozen.fingerprint == first["packet"]
        assert STORY[-1] not in {b.text for b in restored.blocks}
        assert ("动作主体" in restored.blocks[0].text) == (lay == "limited")
