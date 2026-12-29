"""D02. Frozen model replies through real D01, U06, T02, T05, T09 and U05."""

import json
from dataclasses import asdict

import pytest

from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Domain, RecordRef, Request, Source, Versions
from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, compile_prompt
from novel.storage.sqlite.sources import load
from novel.workflow.lease import LeaseService
from tests.test_gateway_approval import GRANT, digest, encode
from tests.test_lease import Clock
from tests.transport import Replay

pytestmark = pytest.mark.offline
WHO = Receiver("I01", "deepseek", "cn", 0, False, False)
TASK = "沈禾须交出账簿，并取回签条。"
NEGATIVE = "但第三章前不得取回签条。"
FIRST = TASK + "见附件1第1段。" + "阴。" * 13
SECOND = NEGATIVE + "雨。" * 12
THIRD = "这里没有另行约定。"
INFO = "委托第1版。段号按本次材料清单编号。材料1是大纲，材料2起为附件1起。表头、邻段及关联附件只用于辨义。"


def entry(i, alias, quote, kind, action):
    return dict(
        局部序号=i,
        类别=kind,
        原称与内容=dict(
            原称="沈禾",
            说者="未说明",
            性质="要求",
            动作=action,
            否定="是" if kind == "禁令" else "否",
            条件="未说明",
            内容=action,
        ),
        适用时点或章位=dict(故事时间="未说明", 叙述章位="第三章前" if kind == "禁令" else "未说明"),
        谁知情与何时能公开=dict(知情者="未说明", 公开时点="未说明"),
        关联事项=[],
        段号与原句=[dict(段号=alias, 原句=quote)],
    )


def answer(batch):
    if batch == 1:
        return dict(
            条目=[
                entry(2, 1, TASK, "未来硬要求", "取回签条"),
                entry(1, 1, TASK, "未来硬要求", "交出账簿"),
            ],
            段落覆盖=[dict(段号=1, 条目序号=[2, 1])],
            待回查=[],
        )
    return dict(
        条目=[entry(1, 2, NEGATIVE, "禁令", "取回签条")],
        段落覆盖=[dict(段号=3, 条目序号=[]), dict(段号=2, 条目序号=[1])],
        待回查=[dict(问题="取回条件与前段的关系？", 段号=2, 缺项或并列读法="与前段要求关联")],
    )


@pytest.fixture
def api():
    from novel.book import extract

    return extract


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    base = tmp_path / "base.toml"
    base.write_text('[endpoints]\ndeepseek="https://api.deepseek.com"\n')
    cfg_file = tmp_path / "run.toml"
    cfg_file.write_text('space="replay"\nbudget_fen=100\npurposes=["summary"]')
    cfg = config.load_config(cfg_file, base=base, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    a, b, listing = tmp_path / "outline.txt", tmp_path / "note.txt", tmp_path / "list.json"
    a.write_text(FIRST + "\r\n" + SECOND)
    b.write_text(THIRD)
    listing.write_text('["note.txt"]')
    result = intake.submit(cfg, "申请", a, listing, tmp_path / "out", runtime=rt)
    book = result["book_id"]
    store = book_store(cfg, book)
    with book_database(cfg, book) as db:
        yield cfg, LeaseService(db, rt), store, clock


def test_case_D02_reader_rejects_missing_crossed_or_inexact_evidence(source, api):
    _, service, store, _ = source
    records = service.db.read(lambda c: api.read(c, service.book, store))

    def valid(data):
        return api.verify(api.Extract.model_validate(data), records, (2, 3)) is not None

    assert valid(answer(2))
    for action in ("other", "short", "fabricated", "coverage", "duplicate", "dangling"):
        bad = answer(2)
        item = bad["条目"][0]
        if action == "other":
            item["段号与原句"] = [dict(段号=1, 原句=TASK)]
        elif action == "coverage":
            bad["段落覆盖"].pop(0)
        elif action == "duplicate":
            bad["段落覆盖"].append(bad["段落覆盖"][0])
        elif action == "dangling":
            bad["段落覆盖"][1]["条目序号"].append(7)
        else:
            item["段号与原句"][0]["原句"] = (
                "取回签条。" if action == "short" else "今天可取回签条。"
            )
        assert not valid(bad)


def reference(api, service, store, batch):
    """Predeclare exact submitted spans and roles independently of D02's partitioner."""
    book = service.book
    current = Versions(book, "intake1", 1, 0, 0, 0, 1, 0, 0)
    labels = (
        (("责任段", 1), ("邻段", 2), ("关联附件", 3))
        if batch == 1
        else (("责任段", 2), ("责任段", 3), ("邻段", 1))
    )
    blocks = [Block("委托版", INFO, RecordRef(book, "委托", 1, 1))]
    manifest = []
    for slot, i in labels:
        file, n = ((1, 1), (1, 2), (2, 1))[i - 1]
        expected = (FIRST, SECOND, THIRD)[i - 1]
        version = service.db.read(
            lambda c, file=file: load(c, store, Source(Domain.COMMISSION, book, file, 1))
        )
        cite = version.excerpt(n, 0, n, len(expected))
        manifest.append((slot, i, file, n, digest(expected.encode())))
        blocks.extend(
            (
                Block(slot, f"段号{i} 材料{file} 第{n}段", RecordRef(book, "段标", i, 1)),
                Block(slot, expected, cite),
            )
        )
    req = Request(
        book,
        "intake",
        batch + 1,
        f"I01_{batch + 1}",
        current,
        {"batch": batch, "manifest": digest(encode(manifest))},
        parent=1,
    )
    key = RoundKey("I01")
    schema = ReplySchema(key, api.Extract)
    p = compile_prompt(
        req,
        key,
        tuple(blocks),
        receiver=WHO,
        purpose="summary",
        cutoff=0,
        moment=0,
        output_format=schema.output_format,
    )
    return req, p, schema


def flash_body(messages, limit, *, thinking=True):
    """Independent JSON-mode wire specification, including ordered service fields."""
    first, second = messages
    assert first["role"] == "system" and "json" in first["content"].lower()
    assert second["role"] == "user"
    body = dict(
        model="deepseek-flash",
        messages=[
            dict(role="system", content=first["content"]),
            dict(role="user", content=second["content"]),
        ],
        thinking=dict(type="enabled" if thinking else "disabled"),
    )
    if thinking:
        body["reasoning_effort"] = "high"
    body.update(max_tokens=limit, stream=False, response_format=dict(type="json_object"))
    return encode(body, sort=False)


def verify_flash(request, limit, *, thinking=True):
    assert request["context"]["url"] == "https://api.deepseek.com/chat/completions"
    body = json.loads(request["body"])
    expected = flash_body(body["messages"], limit, thinking=thinking)
    assert request["body"].encode() == expected and request["body_sha256"] == digest(expected)
    return body


def meter(prompt, output):
    return dict(
        prompt_tokens=prompt,
        completion_tokens=output,
        total_tokens=prompt + output,
        prompt_cache_hit_tokens=64,
        prompt_cache_miss_tokens=prompt - 64,
        prompt_tokens_details=dict(cached_tokens=64),
    )


def vector(req, p, batch, text, original=None, mode=""):
    body = flash_body(
        [dict(role="system", content=p.system), dict(role="user", content=p.user)], 8000
    )
    attempt = 2 if original else 1
    loc = dict(
        schema=1,
        card="I01",
        mode="main",
        revision=1,
        parent=1,
        chapter=0,
        scene=0,
        branch="main",
        step=batch + attempt - 1,
        attempt=attempt,
    )
    context = dict(
        scope="replay",
        snapshot=asdict(req.expected),
        materials=[asdict(b) for b in p.manifest],
        permission=[GRANT] * len(p.manifest),
        prerequisites=req.fingerprint,
        budget=100,
        retry=attempt - 1,
        purpose="summary",
        receiver=asdict(WHO),
        reviewer=None,
        viewpoint="委托",
        template=p.template.digest,
        cutoff=0,
        moment=0,
        tools=[],
        contract=digest(p.output_format.encode()),
        url="https://api.deepseek.com/chat/completions",
        compiled=p.fingerprint,
    )
    if original:
        context[mode] = original["sha256"]
    expected = dict(
        locator=loc, context=context, body=body.decode(), body_sha256=digest(body), marks=[]
    )
    frame = encode(
        dict(
            model="deepseek-flash",
            id="q1",
            usage=meter(350, 80),
            choices=[
                dict(index=0, message=dict(role="assistant", content=text), finish_reason="stop")
            ],
        )
    ).decode()
    return dict(
        name=f"{batch}-{attempt}",
        request=expected,
        sha256=digest(encode(expected)),
        frames=[frame],
        bindings={},
        after=[],
        output_marks=[],
        fault=None,
        evidence=False,
    )


def connect(api, source, mode="", *, fail_again=False):
    from novel.gateway.schema import Reply

    cfg, service, store, clock = source
    events = []
    for batch in (1, 2):
        req, prompt, schema = reference(api, service, store, batch)
        text = encode(answer(batch)).decode()
        if mode and batch == 2:
            if mode == "correction_of":
                wrong = chr(96) * 3 + "json\n" + text + "\n" + chr(96) * 3
                second = schema.receive(prompt, Reply(wrong, "stop"), check=lambda _: True).prompt
            else:
                wrong = text.replace(NEGATIVE, "可以取回签条。")
                second = prompt
            events.append(vector(req, prompt, batch, wrong))
            events.append(
                vector(req, second, batch, wrong if fail_again else text, events[-1], mode)
            )
        else:
            events.append(vector(req, prompt, batch, text))
    deps = dict(
        rules="D02",
        models="deepseek-flash",
        materials=digest(encode([FIRST, SECOND, THIRD])),
        protocol=digest(schema.output_format.encode()),
        prompts=prompt.template.digest,
    )
    raw = encode(
        dict(
            schema=1,
            case="D02",
            reviewed=True,
            dependencies=deps,
            initial="intake1",
            assertions=["scope", "coverage"],
            events=events,
        )
    )
    replay = Replay(service.runtime, raw, digest(raw), dependencies=deps)
    return replay, replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=replay)


@pytest.mark.parametrize("mode", ["", "correction_of", "reread_of"])
def test_case_D02_schedule_resume_original_receipt(source, api, mode):
    _, service, store, _ = source
    replay, gw = connect(api, source, mode)
    reader = api.Extraction(gw, store, WHO)
    assert reader.schedule() == (1, 2)
    first = reader.execute(1)
    with pytest.raises(ValueError, match="incomplete_extraction"):
        service.db.read(lambda c: api.results(c, service.book))
    resumed = api.Extraction(gw, store, WHO)
    assert resumed.schedule() == (2,)
    assert resumed.execute(1) == first
    second = resumed.execute(2)
    assert second != first and not resumed.pending()
    a, b = service.db.read(lambda c: api.results(c, service.book))
    assert a.model == b.model == "deepseek-flash"
    assert a.attempt == 1 and b.attempt == (2 if mode else 1)
    assert [x.local_no for x in a.candidates] == [1, 2]
    assert [x.state for x in a.candidates] == ["待办", "待办"]
    assert b.coverage[0].段号 == 3 and b.coverage[0].条目序号 == []
    assert b.questions[0].段号 == 2
    (candidate,) = b.candidates
    assert candidate.item.类别 == "禁令" and candidate.item.原称与内容.否定 == "是"
    (ev,) = candidate.evidence
    assert (ev.local_id, ev.paragraph, ev.start, ev.end) == (1, 2, 0, len(NEGATIVE))
    assert (
        service.db.read(
            lambda c: c.execute("SELECT state FROM tasks WHERE task_id=1").fetchone()[0]
        )
        == "ready"
    )
    assert gw.committer.current().snapshot_id == "intake1"
    replay.finish()


@pytest.mark.parametrize("mode", ["correction_of", "reread_of"])
@pytest.mark.parametrize("stop", [1, 2])
def test_case_D02_interrupted_attempt_recovers_without_reposting(source, api, mode, stop):
    from novel.core.runtime import Phase

    _, service, store, clock = source
    replay, gw = connect(api, source, mode)
    reader = api.Extraction(gw, store, WHO)
    reader.schedule()

    def interrupt(event):
        if event.phase == Phase.AFTER_RECEIVE and len(replay.receipts()) == stop:
            raise InterruptedError

    clock.pause = interrupt
    with pytest.raises(InterruptedError):
        reader.execute(2)
    clock.pause = lambda e: None
    clock.seconds = 100
    fresh = api.Extraction(gw, store, WHO, worker="接管")
    assert fresh.pending() == (1, 2)
    assert fresh.execute(2)
    fresh.execute(1)
    assert len(replay.receipts()) == 3
    replay.finish()


@pytest.mark.parametrize("mode", ["correction_of", "reread_of"])
def test_case_D02_exhaustion_preserves_block_and_other_results(source, api, mode):
    from novel.gateway.dispatch import DispatchError

    _, service, store, _ = source
    replay, gw = connect(api, source, mode, fail_again=True)
    reader = api.Extraction(gw, store, WHO)
    reader.schedule()
    reader.execute(1)
    for _ in range(2):
        with pytest.raises(DispatchError, match="schema_error|extraction_rejected"):
            reader.execute(2)
        assert (
            service.db.read(
                lambda c: c.execute("SELECT state FROM tasks WHERE task_id=3").fetchone()[0]
            )
            == "blocked"
        )
        assert reader.pending() == (2,)
    assert len(replay.receipts()) == 3
    replay.finish()


def test_case_D02_no_partial_enrollment_on_oversize_input(source, api):
    from novel.prompts.compile import Budget, CompileError

    _, service, store, _ = source
    replay, gw = connect(api, source)
    reader = api.Extraction(gw, store, WHO, budget=Budget(effective_limit=8010))
    with pytest.raises(CompileError, match="split_required"):
        reader.schedule()
    assert not replay.receipts()
    assert service.db.read(lambda c: [r[0] for r in c.execute("SELECT state FROM tasks")]) == [
        "ready"
    ]


def test_case_D02_whole_short_document_and_table_headers(source, api, tmp_path):
    from novel.book.extract.materials import boundaries, pack
    from tests.test_book_intake import word

    cfg, service, _, _ = source
    doc = tmp_path / "设定.docx"
    word(doc)
    listed = tmp_path / "empty.json"
    listed.write_text("[]")
    book = intake.submit(cfg, "申请2", doc, listed, tmp_path / "out2", runtime=service.runtime)[
        "book_id"
    ]
    with book_database(cfg, book) as db:
        rows = db.read(lambda c: api.read(c, book, book_store(cfg, book)))
        ends = boundaries(rows, 1, 8000)
        assert ends[0] == 9 and 6 not in ends
        whole, _ = pack(rows, range(1, 10), book)
        assert [x[1] for x in json.loads(whole) if x[0] == "责任段"] == list(range(1, 10))
        _, blocks = pack(rows, (8,), book)
        assert {"渡口", "限制", "沈禾"} <= {b.text for b in blocks if b.slot == "表头"}
        assert "可询问。" in {b.text for b in blocks if b.slot == "责任段"}


def test_case_D02_table_links_follow_the_cell_across_batches(source, api, tmp_path):
    from novel.book.extract.materials import pack
    from tests.test_book_intake import word

    cfg, service, _, _ = source
    doc = tmp_path / "人物.docx"
    word(doc)
    outline, listing = tmp_path / "intro.txt", tmp_path / "table.json"
    outline.write_text("一个渡口。\n见附件1第8段。")
    listing.write_text('["人物.docx"]')
    book = intake.submit(
        cfg, "表格", outline, listing, tmp_path / "table", runtime=service.runtime
    )["book_id"]
    with book_database(cfg, book) as db:
        rows = db.read(lambda c: api.read(c, book, book_store(cfg, book)))
        # Paragraphs 6 and 7 are the global numbers of file 2's header 4 and subject 5.
        for owned, slot in ((range(1, 12), "责任段"), ((10,), "责任段"), ((2,), "关联附件")):
            _, blocks = pack(rows, owned, book)
            label = next(b for b in blocks if b.text.startswith("段号10 "))
            assert (
                label.slot == slot and "表头段号6" in label.text and "同行主体段号7" in label.text
            )
            for original in ("限制", "沈禾", "可询问。"):
                assert sum(b.text == original for b in blocks) == 1
            if 8 in owned:
                for i in (8, 9):
                    assert any(
                        b.text.startswith(f"段号{i} ") and "同行主体段号7" in b.text for b in blocks
                    )


@pytest.mark.parametrize("whole", [False, True])
def test_case_D02_unresolved_links_must_be_named_by_the_owner(source, api, tmp_path, whole):
    from novel.book.extract.materials import pack

    cfg, service, _, _ = source
    outline, listing = tmp_path / "links.txt", tmp_path / "links.json"
    outline.write_text("时点见附件2第1段、材料2第9段和附件3。另见附件1第1段。\n另列一段。")
    listing.write_text('["note.txt"]')
    book = intake.submit(
        cfg, "缺引", outline, listing, tmp_path / "links", runtime=service.runtime
    )["book_id"]
    with book_database(cfg, book) as db:
        rows = db.read(lambda c: api.read(c, book, book_store(cfg, book)))
        owned = (1, 2, 3) if whole else (1,)
        _, blocks = pack(rows, owned, book)
        label = next(b.text for b in blocks if b.text.startswith("段号1 "))
        assert "待回查" in label and "附件1第1段" not in label
        assert all(name in label for name in ("附件2第1段", "材料2第9段", "附件3"))
        assert sum(b.text == THIRD for b in blocks) == 1

        def check(questions, responsibility=owned):
            data = dict(
                条目=[],
                段落覆盖=[dict(段号=i, 条目序号=[]) for i in responsibility],
                待回查=questions,
            )
            return api.verify(api.Extract.model_validate(data), rows, responsibility)

        q = dict(问题="未见附件 2 第 1 段", 段号=1, 缺项或并列读法="缺材料2第9段、附件3")
        assert check([]) is None
        assert check([q | {"段号": 2}]) is None
        assert check([q | {"缺项或并列读法": "材料2第9段、附件30"}]) is None
        assert check([q]) == {}
        # A missing reference repeated as context belongs solely to the original owner.
        _, adjacent = pack(rows, (2,), book)
        assert all("待回查" not in block.text for block in adjacent)
        assert check([], (2,)) == {}
