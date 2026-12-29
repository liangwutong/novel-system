"""Short story gateway assembly, isolated replay. No bill or live authorization."""

import json
from dataclasses import replace

import pytest

from novel.book.extract import Extraction
from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.flash import tariff
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request
from novel.core.runtime import LogicalKey, Scope
from novel.gateway.budget import Accounting, Ledger
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.test_commission_extract import TASK, WHO, answer
from tests.test_flash_wire import METER
from tests.test_gateway_approval import GRANT, digest
from tests.test_lease import Clock

pytestmark = pytest.mark.offline


@pytest.fixture
def bench(tmp_path, monkeypatch):
    from ops.story_gateway import assemble, standard_roles

    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "run.toml"
    path.write_text(
        'space="replay"\nbudget_fen=1000\npurposes=["review","writer","probe","planning","summary"]\n'
        '[endpoints]\ndeepseek="https://api.deepseek.com"'
    )
    cfg = config.load_config(path, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    outline, attachments = tmp_path / "story.txt", tmp_path / "attachments.json"
    outline.write_text(TASK)
    attachments.write_text("[]")
    b = intake.submit(cfg, "短篇", outline, attachments, tmp_path / "out", runtime=rt)["book_id"]
    store = book_store(cfg, b)
    sent = []
    frames = {
        "W01": {"条目": [{"范围": "件1", "决定": "可发送"}]},
        "P07": {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"},
        "W04": "春雨",
        "I01": answer(1),
    }

    frames.update(
        P01=frames["P07"],
        P02=frames["P07"],
        P03=frames["P07"],
        P04={"决定": "复用", "理由": "已查明", "成果号": "R1"},
        W03={"决定": "可以执笔"},
        V05="春雨",
        B03={"决定": "继续"},
    )

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            decoded = json.loads(raw)
            card = decoded["locator"]["card"]
            body = json.loads(decoded["body"])
            assert body["model"] == "deepseek-flash"
            if card != "I01":
                assert TASK not in body["messages"][-1]["content"]
            sent.append(card)
            payload = dict(id=f"synthetic{len(sent)}", model=body["model"], usage=METER)
            if card == "V05":
                payload.update(
                    choices=[dict(message=dict(content=frames[card]), finish_reason="stop")]
                )
                return (json.dumps(payload).encode(),)
            if card == "W04":
                assert body["stream"]
                payload.update(
                    choices=[dict(index=0, delta=dict(content=frames[card]), finish_reason="stop")]
                )
                return (b"data: " + json.dumps(payload).encode() + b"\n\n", b"data: [DONE]\n\n")
            payload.update(
                choices=[dict(message=dict(content=json.dumps(frames[card])), finish_reason="stop")]
            )
            return (json.dumps(payload).encode(),)

    with book_database(cfg, b) as db, catalog_database(cfg) as cat:
        service = LeaseService(db, rt)
        meter = Accounting(Ledger(cat, rt), (tariff(),))

        def create(*, allowed=True, **kwargs):
            def lookup(req, block, receiver, purpose):
                if allowed and req.book_id == b and purpose != "probe":
                    return GRANT

            return assemble(
                cfg, service, Authority(lookup), meter, standard_roles(WHO), replay=Tape(), **kwargs
            )

        yield create, store, sent, frames


def test_case_T10_story_probes_are_book_local_and_cannot_authorize_material(bench):
    create, store, sent, frames = bench
    story = create()
    assert story.receivers["I01"] == WHO
    assert story.profiles["B03"] == story.profiles["B03", "I03"]
    assert story.for_host("I04")["B03"] == story.profiles[RoundKey("B03", "I04")]
    assert story.profiles[RoundKey("F03")].purpose == "planning"
    assert story.profiles["P02", "closing"].purpose == "planning"
    assert story.profiles["P08"].purpose == "planning"
    assert story.profiles["V01"].purpose == "summary"
    assert story.profiles["V02"]["compare"].purpose == "review"
    with pytest.raises(PermissionError, match="probe_required"):
        story.probe("I01")
    assert not sent
    story.probe("I01", send=True)
    story.probe("V01", send=True)
    assert sent == ["W01"]
    wrong = create(allowed=False)
    with pytest.raises(PermissionError, match="permission_denied"):
        Extraction(wrong.gateway, store, WHO, profile=wrong.profiles["I01"]).schedule()
    extractor = Extraction(story.gateway, store, WHO, profile=story.profiles["I01"])
    assert extractor.schedule() == (1,)
    assert extractor.execute(1) == extractor.execute(1)
    assert sent == ["W01", "I01"]
    assert create().probe("I01")
    assert sent == ["W01", "I01"]


def test_case_T10_plan_writer_and_comparison_are_separate_bindings(bench):
    create, _, sent, frames = bench
    story = create()
    story.probe("P07", send=True)
    story.probe("F03", send=True)
    story.probe("W04", send=True)
    assert sent == ["P07", "W04"]
    head = story.gateway.committer.current()
    book = head.book_id
    req = Request(book, "planning", 19, "写稿", head, {})
    blocks = tuple(
        Block(k, v, RecordRef(book, "材料", n, 1))
        for n, (k, v) in enumerate(
            [
                ("任务", "回到桥边。"),
                ("叙述", "只写所见。"),
                ("现场", "清晨。"),
                ("接缝", "河水涨了。"),
            ],
            1,
        )
    )
    job = Job(
        req,
        ReplySchema(RoundKey("W04")),
        blocks,
        story.receivers["W04"],
        "writer",
        "小禾",
        0,
        1,
        reviewer=story.receivers["W01"],
        stream=True,
        chapter=1,
        scene=1,
    )
    gateway = story.gateway

    def register(c):
        graph.create(c, book, req.run_id, head.snapshot_id)
        graph.add(
            c,
            book,
            req.run_id,
            tuple(graph.Task(n, "check", head.snapshot_id, "自拟", "核对") for n in (18, 19)),
        )

    gateway.service.db.write(register)
    target = story.bind(job)
    review = story.gateway.approval.prepare(
        story.gateway,
        replace(req, task_id=18, request_id="核验"),
        (target,),
        limits=Block("限制", "限当下。", RecordRef(book, "限制", 1, 1)),
        basis=Block("私有依据", "仅知河水涨。", RecordRef(book, "依据", 1, 1), "private"),
        profile=story.profiles["W01"],
    )
    assert review.job.review_items[0][1] == story.gateway.prepare(target)
    assert not story.gateway.service.latest(19)
    with pytest.raises(PermissionError):
        story.bind(replace(job, stream=False))
    with pytest.raises(PermissionError):
        story.gateway.prepare(replace(target, profile=story.profiles["V04"]))
    assert sent == ["P07", "W04"]
    story.probe("W01", send=True)

    def claim(n):
        return gateway.service.claim(
            n, "执行", LogicalKey(f"{book}.task", req.run_id, "root", "turn", "main", n)
        )

    lease = claim(19)

    def write():
        return gateway.dispatch(
            target,
            lease,
            expected=review.job.review_items[0][1].frozen.fingerprint,
            check=lambda text: text == "河水涨到了桥头。",
            write=lambda c, h, value, ref: Change(h, (RecordRef(book, "候选", 19, 1),)),
        )

    with pytest.raises(PermissionError):
        write()
    assert sent == ["P07", "W04", "W01"]
    review.submit(gateway, claim(18))
    frames["W04"] = "河水涨到了桥头。"
    write()
    assert sent == ["P07", "W04", "W01", "W01", "W04"]


def test_case_T10_missing_modes_and_failed_probe_never_substitute(bench):
    create, _, sent, frames = bench
    with pytest.raises(PermissionError):
        create(permit=object())
    story = create()
    with pytest.raises(PermissionError, match="probe_required"):
        story.probe("P01")
    assert not sent
    frames["W01"]["条目"][0]["范围"] = "件2"
    with pytest.raises(PermissionError):
        story.probe("I01", send=True)
    with pytest.raises(PermissionError):
        story.probe("I01", send=True)
    assert sent == ["W01"]


def test_case_T10_exact_story_modes_and_tool_scopes(bench):
    create, _, sent, frames = bench
    story = create()
    choices = ["P01", ("P02", "book"), "P03", "P04", "W03", ("V05", "chapter")]
    for choice in choices:
        proof = story.probe(choice, send=True)
        assert proof.mode == story.profiles[choice].mode
    for host in ("I03", "I04", "V03", "V06"):
        for p in story.profiles["B03", host]:
            assert story.probe(p, send=True).mode == p.mode
    assert sent == ["P01", "P02", "P03", "P04", "W03", "V05", "B03", "B03", "B03"]
    assert create().probe("P03")
    assert create().probe(("V05", "volume"))
    assert len(sent) == 9


def test_case_T10_probe_only_matches_immutable_story_blocks(bench, monkeypatch):
    from novel.gateway.dispatch import Gateway
    from novel.gateway.profiles.probes import synthetic

    create, _, sent, _ = bench
    story = create()
    observed = []
    base = Gateway.prepare

    def checked(gateway, job):
        if job.purpose == "probe" and job.schema.key.card == "P01":
            observed.append(job)
        return base(gateway, job)

    monkeypatch.setattr(Gateway, "prepare", checked)
    story.probe("P01", send=True)
    job = observed[0]
    assert synthetic(job) and sent == ["P01"]
    for bad in [
        replace(job, blocks=(replace(job.blocks[0], text="未授权内容"), *job.blocks[1:])),
        replace(job, profile=None),
        replace(job, purpose="planning"),
        replace(job, stream=True),
        replace(job, tools=("回读原段",)),
        replace(job, request=replace(job.request, payload={})),
    ]:
        assert not synthetic(bad)
    assert sent == ["P01"]


def test_case_T10_probe_wrong_plan_answer_does_not_certify(bench):
    create, _, sent, frames = bench
    story = create()
    frames["P03"] = {"章号": 99, "行动": "沈禾亲手将原账册交给许川。"}
    with pytest.raises(PermissionError):
        story.probe("P03", send=True)
    with pytest.raises(PermissionError, match="probe_required"):
        story.probe("P03")
    assert sent == ["P03"]
