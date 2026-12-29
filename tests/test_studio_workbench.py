"""Local workbench: exercise ordinary non-archive books, with no provider session."""

import hashlib
import io

import pytest
from docx import Document

from ops.studio import engine
from ops.studio.service import Service

pytestmark = pytest.mark.offline


def make(service, **kwargs):
    return service.run(
        dict(
            op="new",
            title="南岸",
            outline="找回唯一的渡船。",
            target=20000,
            form="独立故事单元",
            **kwargs,
        )
    )


def test_case_T05_workbench_offline_edit_import_and_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    svc = Service(tmp_path, tmp_path / "studio")
    assert not svc.live
    draft = make(svc, text="第1章 过渡\r\n船不见了。\r\n第2章 出发\n她下了水。")
    assert len(draft["chapters"]) == 2 and draft["chapters"][1]["body"] == "她下了水。"
    key = draft["id"]
    for op in ("budget", "register", "release", "start", "sync"):
        with pytest.raises(ValueError, match="本地模式"):
            svc.run(dict(op=op, id=key))
    edit = dict(
        op="edit",
        id=key,
        index=0,
        name="第一章",
        body="船不在岸边。",
        plan="只查渡口",
        revision=draft["revision"],
    )
    svc.run(edit)
    with pytest.raises(ValueError, match="重新打开"):
        svc.run(edit)
    after = Service(tmp_path, tmp_path / "studio")
    chapter = after.run(dict(op="detail", id=key))["chapters"][0]
    assert chapter["versions"][0]["body"] == "船不见了。"
    export = after.run(dict(op="download", fmt="docx", id=key))
    assert [p.text for p in Document(io.BytesIO(export)).paragraphs] == [
        "南岸",
        "第一章",
        "船不在岸边。",
        "第2章 出发",
        "她下了水。",
    ]
    with pytest.raises(ValueError):
        svc.run(dict(op="detail", id="../local"))


def test_case_T05_workbench_reference_and_notes_are_local(tmp_path):
    svc = Service(tmp_path, tmp_path / "studio")
    d = make(svc, text="泛舟。")
    item = svc.run(dict(op="import", title="南风", text="第一章 关门\n灯塔里空无一人。"))
    hit = svc.run(dict(op="search", keys=[item["id"]], q="灯塔"))["hits"][0]
    ref = svc.run(dict(op="pin", id=d["id"], revision=d["revision"], hit=hit["id"]))
    assert ref["refs"][0]["id"] == hit["id"]
    assert svc.run(dict(op="read", hit=hit["id"], span="passage", sha=ref["refs"][0]["sha256"]))[
        "text"
    ]
    svc.run(
        dict(
            op="memo",
            id=d["id"],
            revision=ref["revision"],
            kind="人物",
            name="舟子",
            content="另有其人",
        )
    )
    txt = svc.run(dict(op="download", id=d["id"], fmt="txt")).decode("utf-8-sig")
    assert "灯塔" not in txt and "舟子" not in txt and "泛舟" in txt


def test_case_T05_workbench_pauses_on_block_and_checks_binding(tmp_path, monkeypatch):
    svc = Service(tmp_path, tmp_path / "studio")
    d = make(svc)
    snap = dict(
        request_id=d["id"],
        book_id="book",
        outline_sha256=hashlib.sha256(d["outline"].encode()).hexdigest(),
        viewpoint="",
        form=d["form"],
        target_chars=d["target"],
        next_stage="E12",
        next_chapter=None,
        stage="E14",
        terminal=True,
        blocked=None,
        published=False,
        receipt_id="17",
        released=True,
    )
    monkeypatch.setattr(engine, "inspect_book", lambda key: snap)
    monkeypatch.setattr(engine, "read_book", lambda key: dict(chapters=[], drafts=[], materials=[]))
    calls = []

    def advance(*args, **kw):
        calls.append(kw["stage"])
        return dict(snap, blocked="read", next_stage=None, receipt_id="18")

    monkeypatch.setattr(engine, "advance", advance)
    registered = svc.update(d["id"], registered=True, snapshot=snap)
    command = dict(id=d["id"], revision=registered["revision"], confirmed=True, op="start", steps=8)
    with pytest.raises(ValueError, match="委托与正式"):
        svc.check_binding(d, dict(snap, request_id="wrong"))
    snap.update(budget=dict(report_due=True))
    with pytest.raises(ValueError, match="报告"):
        svc.dispatch(command)
    snap.update(budget=dict(report_due=False))
    svc.dispatch(command)
    svc.job.join(timeout=4)
    assert calls == ["E12"] and not svc.current
    assert svc.detail(d["id"])["snapshot"]["blocked"] == "read"


def test_case_T05_studio_draft_never_becomes_locked_by_refresh(tmp_path, monkeypatch):
    svc = Service(tmp_path, tmp_path / "studio")
    d = make(svc)
    snap = dict(
        request_id=d["id"],
        outline_sha256=hashlib.sha256(d["outline"].encode()).hexdigest(),
        viewpoint="",
        form=d["form"],
        target_chars=d["target"],
        published=False,
    )
    data = dict(
        chapters=[dict(number=1, title="夜航", text="桨声渐远。", receipt_id="89")],
        drafts=[
            dict(number=1, title="候选一", text="在等潮起。"),
            dict(number=1, title="候选二", text="桨声渐远。"),
            dict(number=2, title="未锁章", text="风急。"),
        ],
        materials=[],
    )
    monkeypatch.setattr(engine, "read_book", lambda book_id: data)
    saved = svc.refresh(d["id"], "test", snap)
    assert len(saved["chapters"]) == 1
    assert saved["chapters"][0]["versions"] == [dict(title="候选一", body="在等潮起。")]
    plain = svc.run(dict(op="download", id=d["id"], fmt="txt")).decode("utf-8-sig")
    assert "桨声渐远" in plain and "风急" not in plain and "等潮" not in plain


def test_case_T05_workbench_shelves_only_show_explicit_imports(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "other.txt").write_text("不属于本书架的文字。", encoding="utf-8")
    left, right = root / "left", root / "right"
    first = Service(root, left)
    assert first.run(dict(op="home"))["books"] == []
    assert first.run(dict(op="catalog"))["books"] == []
    source = first.run(dict(op="import", title="习作", text="第一章 风起\n海风吹散了雾。"))
    work = make(first)
    reopened = Service(root, left)
    assert [b["id"] for b in reopened.run(dict(op="home"))["books"]] == [work["id"]]
    assert reopened.run(dict(op="catalog"))["books"] == [source]
    assert not reopened.run(dict(op="search", q="本书架"))["hits"]
    result = reopened.run(dict(op="search", q="海风"))
    assert result["mode"] == "本机全文检索"
    second = Service(root, right)
    assert second.run(dict(op="home"))["books"] == []
    assert second.run(dict(op="catalog"))["books"] == []
    with pytest.raises(ValueError):
        second.run(dict(op="read", span="passage", hit=result["hits"][0]["id"]))
