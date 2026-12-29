"""Exercise real G16 storage, recompile the requests and recheck their costs, offline only."""

import json
from types import SimpleNamespace

import pytest

from novel.bootstrap.database import catalog_database
from novel.bootstrap.flash import tariff
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import RightsError
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, FlashWindow, Ledger
from novel.workflow.lease import LeaseService
from ops import annotation_receipts as evidence
from ops.flash_receipts import readonly
from tests.test_g16_gateway import bench as bench
from tests.test_lease import Clock
from tests.test_library_scenes import mark, piece

pytestmark = pytest.mark.offline


def _answers(sample, frames):
    # Use real paragraph coordinates in both layouts, even when the visible alias changes.
    lines = {}
    frames[:] = [frames[0]]
    for batch in sample.batches:
        scenes = []
        for n, w in enumerate(batch.slices, 1):
            i = w.first
            lines[i] = text = sample.reader.package.read(sample.grant.catalog, w).quote
            actor = {2: "赵全", 4: "许川", 5: "许川", 6: "赵全"}.get(i, "")
            action = None
            if i in (4, 5):
                action = dict(
                    号=1,
                    接前号=0,
                    行动者=1,
                    原称="许川",
                    对象="三户",
                    问题="朱圈",
                    所求="",
                    限制="",
                    选择="报人名" if i == 4 else "领人",
                    性质="行动",
                    结果="三户",
                    未完=False,
                    引证=mark(text, n),
                )
            scene = piece(text, n, actor=actor, action=action)
            if i == 6:
                scene["参与者"][0]["号"] = n
            scenes.append(scene)
        frames.append(("L01", dict(场景=scenes, 待辨=[])))
    frames.append(("W01", {"条目": [{"范围": "件1", "决定": "可发送"}]}))

    def review(group=(), person="许川", kind="非身份"):
        marks = [mark(lines[i], i) for i in group]
        frames.append(
            (
                "L03",
                dict(
                    观察=[
                        dict(
                            原称=person,
                            在场者=[],
                            听者=[],
                            当时可知="现场",
                            性质="另解",
                            所指=person,
                            行动="在场",
                            依据=m,
                        )
                        for m in marks
                    ],
                    缺段=[],
                ),
            )
        )
        frames.append(
            (
                "L03",
                dict(
                    候选号=1,
                    结论="可采用" if group else "依据不足",
                    身份=kind,
                    依据=marks,
                    牵连项=[],
                    修订=[],
                    仍缺="" if group else "无证据",
                ),
            )
        )

    review(kind="待辨")
    review((2, 6), "赵全", "异人")
    for i in range(1, 8):
        review((4, 5) if i == 4 else ())
    frames.append(("P07", dict(章号=1, 行动="沈禾亲手将原账册交给许川。")))
    steps = [dict(场号=i, 事件号=i - 3, 原段=[mark(lines[i], i)], 时点="", 结果="") for i in (4, 5)]
    disclosures = (
        [
            dict(成员=n, 说法=claim, 范围="读者", 前号=n - 1, 引证=steps[n - 1]["原段"][0])
            for n, claim in enumerate(("册上有标记", "标记的含义"), 1)
        ]
        if sample.limit == 44
        else []
    )
    edge = dict(从=1, 至=2, 性质="解释", 说明="卷末标记的含义", 依据=[s["原段"][0] for s in steps])
    frames.append(
        (
            "L02",
            dict(
                问题="朱圈",
                状态="开放",
                成员=steps,
                联系=[] if disclosures else [edge],
                获知=[],
                披露=disclosures,
                缺口=[],
                待补段=[],
                未决=[],
            ),
        )
    )
    review((4, 5))
    frames.extend(
        [
            (
                "L02",
                dict(
                    概览="尚待核验", 题材候选=[], 声音特征="旁白", 阶段依据=[], 例外=[], 待补段=[]
                ),
            )
        ]
        * 3
    )


def _inspect(cfg, sample):
    clock = Clock(1000)
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    rt = build_runtime(cfg, replay=ReplayPorts(scope, clock, clock, clock.hit))
    window = FlashWindow(sample.grant.start, sample.grant.until)
    book = sample.book
    with (
        catalog_database(cfg) as db,
        readonly(cfg.book_dir(book) / "book.sqlite3", cfg.subject, book) as src,
    ):
        meter = Accounting(Ledger(db, rt), (tariff(),))
        return evidence._layout(
            cfg,
            window,
            meter,
            LeaseService(src, rt),
            None,
            SimpleNamespace(runtime=rt),
            seam=sample.limit == 44,
        )


@pytest.mark.parametrize("seam", [False, True])
def test_case_G16_rebuild_processing_with_all_three_roles(bench, seam):
    from ops.g16_sample import prepare

    invoke, cfg, sample, seen, frames = bench
    if seam:
        window = FlashWindow(sample.grant.start, sample.grant.until)
        sample = prepare(cfg, window, sample.reader.now, seam=True)
    _answers(sample, frames)
    invoke(send=True, seam=seam)
    invoke(send=True, seam=seam, through="L03")
    report = invoke(send=True, seam=seam, through="L02")
    assert not frames and report["approved"] == 2 and report["paths"] == 1
    state = sample.root.parent

    def snapshot():
        return {f: f.stat().st_mtime_ns for f in state.rglob("*") if f.is_file()}

    before = snapshot()
    rows, result = _inspect(cfg, sample)
    assert snapshot() == before and _inspect(cfg, sample) == (rows, result)
    assert result["batches"] == len(sample.batches) and result["paths"] == 1
    assert result["pending"] and result["pending_paths"]
    assert result["verified_links"] == int(not seam)
    assert result["verified_disclosures"] == (2 if seam else 0)
    assert len(rows) == len(seen) and {r["space"] for r in rows} == {"replay"}
    assert sum(r["charged_nanoyuan"] for r in rows) == sum(c["charged"] for c in report["calls"])
    assert "赵全" not in json.dumps((rows, result), ensure_ascii=False)
    with catalog_database(cfg) as db:
        assert (
            db.write(
                lambda c: (
                    c.execute(
                        "UPDATE model_attempts SET charged=charged+1 WHERE book=? AND call_id=?",
                        (sample.book, report["calls"][-1]["call_id"]),
                    ).rowcount
                )
            )
            == 1
        )
    with pytest.raises(PermissionError, match="wrong_charge"):
        _inspect(cfg, sample)
    sample.reader.authority.revoke(sample.grant)
    with pytest.raises(RightsError, match="permission_inactive"):
        _inspect(cfg, sample)


def test_case_G16_partial_reopen_never_sends_or_signs(bench, monkeypatch):
    invoke, cfg, sample, seen, frames = bench
    invoke(send=True)
    before = seen.copy()
    with pytest.raises(PermissionError, match="incomplete_annotation"):
        _inspect(cfg, sample)
    assert not frames and seen == before
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    with pytest.raises(PermissionError, match="live_disabled"):
        evidence.read_trial()


def test_case_G16_unverified_or_unrelated_information_cannot_prove_a_turn():
    def mention(n, paragraph, prior=None, checked=True):
        return SimpleNamespace(
            number=n,
            data=SimpleNamespace(previous=prior),
            verified=checked,
            quotes=(SimpleNamespace(paragraph=paragraph),),
        )

    first = mention(1, 4)
    for later in (mention(2, 5), mention(2, 5, 1, False), mention(2, 7, 1)):
        assert not evidence._turn(SimpleNamespace(links=(), disclosures=(first, later)))
