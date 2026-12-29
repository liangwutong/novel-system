"""E04. Compare the actual D14/E01 choice, with a controlled C04 index and authorized originals."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Rule, Selection, Use, Window
from novel.gateway.dispatch.authority import Authority
from novel.library.alignment import Background, Step, Vector
from novel.library.checks import Checks, Source
from novel.library.index import IndexRef
from novel.library.review import Review
from novel.library.review.rights import withdraw
from novel.verify import extract
from tests import test_candidate_extract as ex
from tests.test_draft import approved as approved
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source
from tests.test_draft import write
from tests.test_gateway_approval import GRANT
from tests.test_library_alignment import VERSION, unit
from tests.test_library_fingerprint import USE
from tests.test_library_review import TARGET
from tests.test_library_verify import Replies
from tests.test_plan_comparison import Encoder

pytestmark = pytest.mark.offline
OUTSIDE = (
    "齐山将三枚旧铜钱按生辰封进空酒坛",
    "掌柜只接住了他掷来的第二只纸灯笼",
    "酒坛碎裂，井绳上浮起了门牌。",
)
CHANGED = (
    "沈禾照生日把三个铜板埋在陶罐里。",
    "许川接了他抛过去的第二个灯笼。",
    "陶罐应声落地，井里的绳结浮出了号码牌。",
)


@pytest.fixture
def api():
    from novel.verify import overlap

    return overlap


def verdict(issue, decision):
    def proof(q):
        return dict(材料号=1, 段号=q.spans[0].paragraph, 原句=q.quote, 扩引="")

    change = decision in ("局部重写", "重新构思")
    target = issue.editable[0]
    return dict(
        疑点号=issue.number,
        本书依据=[proof(issue.case.local[0])],
        原作依据=[proof(issue.variant.external[0])],
        相同处="物件顺序",
        差异="改换了人名。",
        本书前因="要还账。",
        未解="待证",
        影响=[target],
        结论=decision,
        最早可改=target if change else "",
        公开保留=["人物动机"] if change else [],
        缺口=[],
    )


@pytest.fixture
def library(approved, fixture):
    cfg, svc, _, _ = approved[1]
    pack, reader, selected, ledger = fixture[1](*OUTSIDE, revision=2)
    reader = replace(reader, subject=cfg.subject, project=svc.book)
    use = replace(USE, subject=cfg.subject, project=svc.book)
    joint = Use(cfg.subject, svc.book, "review", Action.COMPARE, TARGET)
    local = replace(
        selected.grant,
        name="章内核对",
        subject=cfg.subject,
        project=svc.book,
        rules=tuple(Rule(a, selected.bounds, who) for a, who in use.needed()),
    )
    share = replace(
        local,
        name="双侧复核",
        purpose=joint.purpose,
        rules=tuple(Rule(a, selected.bounds, who) for a, who in joint.needed()),
    )
    ledger.issue(local)
    ledger.issue(share)
    sel = Selection(local, selected.bounds)
    ref = IndexRef(
        pack.version,
        local.fingerprint,
        "a" * 64,
        use.purpose,
        "compare",
        VERSION,
        "c" * 64,
        sel.bounds,
        1,
    )
    readings = tuple(
        reader.prepare(use, (Selection(local, Window(i, 0, i, len(s))),))
        for i, s in enumerate(OUTSIDE, 1)
    )
    relevant = Vector(VERSION, unit(1))
    other = Vector(VERSION, unit(0))
    bg = Background("悬疑", ((other, Vector(VERSION, unit(2))),))
    steps = tuple(Step(i, i, r.citations[0], other, 1) for i, r in enumerate(readings, 1))
    src = Source(pack, sel, ref, steps, readings)
    replay = Replies(svc.runtime)
    client = replay_gateway(cfg, svc, Authority(lambda *_: GRANT, reader=reader), replay=replay)
    controls = SimpleNamespace(
        outage=False,
        verdict="未见实质重合",
        calls=[],
        local=local,
        grant=share,
        ledger=ledger,
        replay=replay,
        background=bg,
        source=src,
        relevant=relevant,
        send=True,
    )

    def resolve(catalog, name, revision, actual, bounds):
        if controls.outage:
            raise ConnectionError
        g = local if actual == use else share
        assert (catalog, name, revision) == (g.catalog, g.name, g.revision)
        ledger.require_active((g,))
        return SimpleNamespace(selection=Selection(g, bounds), edition=pack.edition)

    def lookup(*args, **kwargs):
        controls.calls.append(args[2].build)
        return (SimpleNamespace(citation=readings[0].citations[0], number=1),)

    def review(issue, windows):
        if not controls.send:
            raise PermissionError
        if controls.verdict.startswith("补证") and not replay.calls:
            one = verdict(issue, "补证")
            one["缺口"] = [dict(一侧=side, 材料号=1, 首段=2, 末段=2) for side in ("本书", "原作")]
            more = verdict(issue, "局部重写" if "返修" in controls.verdict else "未见实质重合")
            for label, s in (("本书依据", CHANGED[1]), ("原作依据", OUTSIDE[1])):
                more[label].append(dict(材料号=2, 段号=2, 原句=s, 扩引=""))
            if controls.verdict == "补证仅旁证返修":
                more["本书依据"].pop(0)
            replay.frames = [("main", one), ("main", more)]
        elif not replay.calls:
            replay.frames = [("main", verdict(issue, controls.verdict))]
        return Review(client, reader, joint, share)

    index = SimpleNamespace(
        lexicon=SimpleNamespace(version=ref.lexicon),
        encoder=Encoder(),
        semantic=lookup,
        keyword=lookup,
    )
    catalog = SimpleNamespace(prepare=reader.prepare, recheck=reader.recheck, resolve=resolve)
    controls.checks = Checks(catalog, index, review=review)
    return controls


def event(p, text):
    return dict(
        种类="行动",
        时点="本场当时",
        主体="沈禾",
        对象="原账册",
        前态="待证",
        后态=text,
        感知者=[],
        引句=[ex.quote(text, p)],
        附项=dict(动作="移动", 地点="渡口", 结果=text),
    )


def material(approved, lines, items=None):
    chosen = write(approved, "\n".join(lines))
    if items is None:
        items = [event(i, s) for i, s in enumerate(lines, 1)]
    ex.send(extract, approved, 1, ex.answer(*items, coverage=range(1, len(lines) + 1)))
    return chosen, ex.agent(extract, approved).result()


def run(api, approved, library, **options):
    _, svc, store, _ = approved[1]
    return api.Overlap(
        svc,
        store,
        approved[2],
        approved[3].task,
        library.checks,
        (library.source,),
        background=library.background,
        **options,
    )


@pytest.mark.parametrize("kind", ["原话", "换名", "常用", "回忆"])
def test_case_E04_real_candidate_to_joint_review(api, approved, library, kind):
    lines = {
        "原话": (OUTSIDE[0],),
        "换名": CHANGED,
        "常用": CHANGED,
        "回忆": (CHANGED[0], "许川还记得：" + CHANGED[0]),
    }[kind]
    chosen, verified = material(approved, lines)
    if kind in ("换名", "常用"):
        s = library.source
        library.source = replace(
            s,
            steps=tuple(
                replace(v, vector=library.relevant, common=kind == "常用") for v in s.steps
            ),
        )
    if kind in ("原话", "换名"):
        library.verdict = "局部重写" if kind == "原话" else "重新构思"
    worker = run(api, approved, library)
    report = worker.run()
    assert report.candidate == chosen and report.extract == verified.digest
    if kind in ("常用", "回忆"):
        assert report.passed and not report.actions and not library.replay.calls
        if kind == "回忆":
            assert report.internal and not report.questions
        else:
            assert report.external.clues
        assert worker.confirm(report) and worker.db.read(lambda c: worker.fence(c, report))
        withdraw(worker.db, worker.book, library.local.fingerprint)
        assert not worker.db.read(lambda c: worker.fence(c, report))
        assert not worker.confirm(report)
    else:
        status = "rewrite" if kind == "原话" else "replan"
        assert not report.passed and report.actions[0].status == status and report.actions[0].target
        outcome = report.external.outcomes[0]
        assert outcome.local[0].quote == lines[0] and outcome.external[0].quote == OUTSIDE[0]
        assert OUTSIDE[0] not in report.actions[0].public
        assert not worker.confirm(report)
        assert worker.confirm_revision(report) == (kind == "原话")
        assert worker.db.read(lambda c: worker.fence_revision(c, report)) == (kind == "原话")
        assert not worker.db.read(lambda c: worker.fence(c, report))
        assert (
            run(api, approved, library).run().digest == report.digest
            and len(library.replay.calls) == 1
        )
    saved = worker.db.read(
        lambda c: c.execute(
            "SELECT evidence FROM candidate_overlaps ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    )
    assert OUTSIDE[0] not in saved and chosen.version.text.sha256 in saved


def test_case_E04_no_approval_offline_or_revoked_and_no_duplicate_model_call(
    api, approved, library
):
    material(approved, (OUTSIDE[0],))
    worker = run(api, approved, library)

    def unavailable(_):
        raise RuntimeError("encoder_timeout")

    encode = library.checks.index.encoder.encode
    library.checks.index.encoder.encode = unavailable
    assert worker.run().pending and not library.replay.calls
    library.checks.index.encoder.encode = encode
    library.outage = True
    waiting = worker.run()
    assert waiting.pending and not waiting.passed and not worker.confirm(waiting)
    library.outage = False
    library.send = False
    assert worker.run().pending and not library.replay.calls
    library.send = True
    verified = worker.run()
    assert verified.passed and len(library.calls) == 2 and len(library.replay.calls) == 1
    assert worker.confirm(verified)
    library.outage = True
    assert not worker.confirm(verified) and not worker.db.read(lambda c: worker.fence(c, verified))
    library.outage = False
    assert run(api, approved, library).run().passed and len(library.replay.calls) == 1
    library.ledger.revoke(library.grant)
    assert (
        not worker.confirm(verified) and not worker.run().passed and len(library.replay.calls) == 1
    )


def test_case_E04_old_chapter_full_replay_and_same_book_boundaries(api, fixture):
    local = fixture[0]
    line = "".join(chr(0x4E30 + i) for i in range(800))
    prior = local(line, 1)
    current = local(line + "。\n三年后，灯亮了。\n全书完")
    found = api.scan(current, (), history=((prior, ()),))
    assert len(found) == 3 and found[0].citations[0].quote == found[0].citations[1].quote == line
    assert api.scan(current, (), history=((prior, ()),)) == found
    with pytest.raises(ValueError):
        api.scan(current, (), history=((local(line, 1, "他书"), ()),))


def test_case_E04_revelations_are_per_listener_and_layer(api, fixture):
    local = fixture[0]
    prior = local("出航的日子写在账里。", 1)
    current = local("直到现在才知道开船日期。")

    def message(doc, person, stance):
        q = doc.excerpt(1, 0, 1, doc.paragraphs[0].end)
        item = extract.Extract.model_validate(
            ex.answer(
                dict(
                    event(1, q.quote),
                    种类="知情",
                    主体=person,
                    附项=dict(命题="开船日为初三", 途径="读账", 态度=stance),
                )
            )
        ).变化[0]
        return SimpleNamespace(source=q, item=item)

    seen = ((prior, (message(prior, "读者", "认定"),)),)
    assert api.scan(current, (message(current, "读者", "认定"),), history=seen)
    assert not api.scan(current, (message(current, "沈禾", "认定"),), history=seen)
    assert not api.scan(current, (message(current, "读者", "听闻"),), history=seen)


def test_case_E04_internal_replay_requires_bound_v02_not_boolean(api, approved, library):
    material(approved, (CHANGED[0], "许川没有动。", CHANGED[0]))
    worker = run(api, approved, library)
    r = worker.run()
    assert r.status == "verify" and r.questions and not r.passed and not worker.confirm(r)
    assert not library.replay.calls
    assert worker.confirm_revision(r) and worker.db.read(lambda c: worker.fence_revision(c, r))
    assert not worker.db.read(lambda c: worker.fence(c, r))
    with pytest.raises(ValueError):
        worker.resolve(r, True)
    with pytest.raises(ValueError):
        worker.resolve(r, lambda *args: (1, {q.id: "通过" for q in r.questions}))


def test_case_E04_expand_only_the_requested_pair_once_and_resume(api, approved, library):
    material(approved, (OUTSIDE[0], CHANGED[1]))
    library.verdict = "补证"
    worker = run(api, approved, library)
    report = worker.run()
    assert report.passed and worker.confirm(report) and len(library.replay.calls) == 2
    out = report.external.outcomes[0]
    assert (
        out.supplemented
        and out.local[1].quote == CHANGED[1]
        and out.external[1].quote == OUTSIDE[1]
    )
    assert OUTSIDE[-1] not in library.replay.calls[-1][1]
    assert run(api, approved, library).run().digest == report.digest
    assert len(library.replay.calls) == 2


def test_case_E04_effective_review_version_zero_change_and_stale_after_switch(
    api, approved, library
):
    chosen, verified = material(approved, ("半夜下起了雨。",), [])
    replacement = replace(verified, digest="e" * 64)

    def effective(c, store, snapshot, parent):
        assert parent == chosen.parent and snapshot == approved[2]
        return replacement

    worker = run(api, approved, library, effective=effective)
    r = worker.run()
    assert r.extract == "e" * 64 and r.passed and worker.confirm(r)
    replacement = verified
    assert not worker.db.read(lambda c: worker.fence(c, r))
    assert not worker.confirm(r)
    assert worker.run().pending


@pytest.mark.parametrize("only_extra", [False, True])
def test_case_E04_revision_does_not_expand_into_supplement_or_survive_withdrawal(
    api, approved, library, only_extra
):
    material(approved, (OUTSIDE[0], CHANGED[1]))
    library.verdict = "补证仅旁证返修" if only_extra else "补证返修"
    worker = run(api, approved, library)
    report = worker.run()
    assert len(library.replay.calls) == 2 and report.external.outcomes[0].supplemented
    assert not worker.confirm(report)
    assert not worker.db.read(lambda c: worker.fence_revision(c, report))
    if only_extra:
        assert report.status == "pending" and not worker.confirm_revision(report)
        return
    assert report.status == "rewrite"
    assert report.actions[0].local == report.external.outcomes[0].local[0].spans
    assert worker.confirm_revision(report)
    assert worker.db.read(lambda c: worker.fence_revision(c, report))
    assert not worker.db.read(lambda c: worker.fence(c, report))
    assert not worker.confirm_revision(replace(report, digest="e" * 64))
    assert worker.confirm_revision(report)
    library.outage = True
    assert not worker.confirm_revision(report)
    assert not worker.db.read(lambda c: worker.fence_revision(c, report))
    library.outage = False
    assert worker.confirm_revision(report)
    withdraw(worker.db, worker.book, library.grant.fingerprint)
    assert not worker.db.read(lambda c: worker.fence_revision(c, report))
    assert not worker.confirm_revision(report)
    assert not worker.db.read(
        lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='candidate_overlap'").fetchone()
    )


def test_case_E04_recheck_prior_accepted_writers_and_unfinished_materials(approved):
    from novel.verify.overlap.external import provenance

    chosen = write(approved, CHANGED[0])
    svc = approved[1][1]
    (call,) = chosen.manifest["calls"]
    assert call["status"] == "accepted"

    def eligible(prior):
        m = dict(chosen.manifest, calls=[prior, call])
        return svc.db.read(lambda c: provenance(c, svc.book, replace(chosen, manifest=m), ()))

    earlier = dict(call, task=chosen.writer + 2000)
    with pytest.raises(PermissionError):
        eligible(earlier)
    fragment = dict(earlier, status="truncated")
    assert eligible(fragment)
    assert not eligible(dict(fragment, origins=dict(call["origins"], reading="f" * 64)))
