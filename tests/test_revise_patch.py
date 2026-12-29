"""E05. Same-branch replacement boundaries and the actual visible writer prompt."""

from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, MaterialError, Source, Span, TextVersion
from novel.prompts import RoundKey
from novel.storage.material import LocalMaterialStore
from novel.verify import extract, overlap, review
from novel.verify.review.protocol import Comparison, Rewrite
from novel.writing.draft.handoff import Candidate
from novel.writing.receive import Scene, count
from tests import test_compile as compiler

pytestmark = pytest.mark.offline

LEFT = "小船撞上了石阶。"
OLD = "许川抬起手，正要接账册。"
RIGHT = "水面荡开一圈细纹。"
NEW = "许川当面从沈禾手中接过原账册。"
TASK = "沈禾须亲手交付原账册，许川当面接到。"
SECRET = "不得外显的核验侧答案"


def _case(tmp_path, lines=(LEFT, OLD, RIGHT), *, areas=(2,)):
    text = "\r\n".join(lines)
    store = LocalMaterialStore(tmp_path, "书一")
    src = Source(Domain.CANDIDATE, "书一", 7, 2, "甲")
    version = TextVersion.load(
        store, *(store.put(src, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    manifest = dict(
        writer=7,
        chapter=1,
        scene=1,
        branch="甲",
        revision=2,
        text_sha256=version.text.sha256,
        assignment=SECRET,
        calls=[dict(viewpoint="沈禾", moment=2)],
    )
    doc = Candidate(2, 7, 1, "甲", 2, count(text), version, text, 8, 9, manifest)
    full = tuple(Span(i, 0, len(line)) for i, line in enumerate(lines, 1))
    agg = extract.Aggregate(doc, full, (), (), (), "a" * 64)
    scope = list(range(1, len(full) + 1))
    decisions = [
        Rewrite(
            项号=i,
            范围=scope,
            原句=[],
            依据=[dict(类型="依据", 编号=i)],
            理由=SECRET,
            待查处=[],
            失效前提=[],
            判定="返修正文",
            已查范围=scope,
            欠缺条件=SECRET,
            最小范围=[n],
            通过条件=SECRET,
        )
        for i, n in enumerate(areas, 1)
    ]
    value = Comparison(覆盖=scope, 逐项裁定=decisions, 重大首次披露=False)
    report = review.Report(
        13,
        "b" * 64,
        "revision" if areas else "passed",
        agg,
        value,
        (),
        (),
        ((1, "委托4"),) if areas else (),
    )
    compare = overlap.Report(doc, agg.digest, (), None, (), "passed", "c" * 64, SECRET)
    scene = Scene(1, 1, 1, 10, 72, "船头", "账册交到手中", TASK, SECRET)
    return report, compare, scene


def _user(patch):
    blocks = patch.blocks()
    assert [b.slot for b in blocks] == [
        "视角",
        "修改范围",
        "问题",
        "通过条件",
        "接缝",
        "待换原文或原意",
        "接缝",
    ]
    compiled = compiler.build(
        blocks, RoundKey("V04"), request=replace(compiler.REQUEST, branch="甲"), purpose="writer"
    )
    assert compiled.template.parts == ("B02", "V04")
    assert not compiled.tools and not compiled.reading
    assert SECRET not in compiled.user and TASK in compiled.user
    return compiled.user


def test_case_E05_bound_parent_and_visible_seams(tmp_path):
    from novel.verify.revise.patch import prepare, splice

    report, comp, scene = _case(tmp_path)
    doc = comp.candidate
    p = prepare(report, comp, scene, turn=1)
    assert p.hard_targets == ("委托4",) and p.original.quote == OLD
    assert doc.text[p.start : p.end] == OLD
    message = _user(p)
    assert message.index(LEFT) < message.index(OLD) < message.index(RIGHT)
    assert "沈禾" in p.blocks()[0].text and "第2段" in p.blocks()[1].text
    assert splice(p, doc, NEW) == "\r\n".join((LEFT, NEW, RIGHT))
    assert prepare(report, comp, scene, turn=1).digest == p.digest
    assert prepare(report, comp, scene, turn=2).digest != p.digest
    assert prepare(replace(report, digest="d" * 64), comp, scene, turn=1).digest != p.digest
    for changed in (
        replace(doc, writer=5),
        replace(doc, branch="乙"),
        replace(doc, revision=3),
        replace(doc, manifest=dict(doc.manifest, assignment="已换")),
        replace(doc, text=doc.text.replace("石阶", "河岸")),
    ):
        with pytest.raises(MaterialError):
            splice(p, changed, NEW)
    with pytest.raises(MaterialError, match="unchanged"):
        splice(p, doc, OLD)
    for bad in (
        "",
        "第一章\n" + NEW,
        "说明：" + NEW,
        "修改说明：" + NEW,
        LEFT + NEW,
        NEW + RIGHT,
        NEW + "\n" + LEFT + "\n",
        NEW + RIGHT[:-1] + "！",
        LEFT[-6:] + NEW,
        NEW + "\n",
        "  ",
    ):
        with pytest.raises(MaterialError):
            splice(p, doc, bad)


def test_case_E05_only_one_contiguous_target_and_no_private_comparison(tmp_path):
    from novel.verify.revise.patch import prepare, splice

    report, comp, scene = _case(tmp_path, areas=())
    spans = report.aggregate.coverage
    action = overlap.Action(
        "rewrite",
        "正文",
        (spans[0], spans[2]),
        "本书正文保留既定事实。仅在该处另写表达，复查前后衔接。",
    )
    comp = replace(comp, status="rewrite", actions=(action,))
    p = prepare(report, comp, scene, turn=1)
    assert p.original.quote == LEFT and p.hard_targets == ()
    user = _user(p)
    assert LEFT not in user and RIGHT not in user and OLD in user and "章首" in user
    assert splice(p, comp.candidate, "船贴岸了。") == "\r\n".join(("船贴岸了。", OLD, RIGHT))
    # Even when the second flagged phrase is the immediate seam, the writer cannot see it.
    close = replace(action, local=(spans[0], Span(2, 0, 4)))
    both = replace(comp, actions=(action, replace(close, local=close.local[1:])))
    message = _user(prepare(report, both, scene, turn=1))
    assert OLD[:4] not in message and LEFT not in message
    with pytest.raises(MaterialError):
        prepare(report, comp, replace(scene, required=LEFT), turn=1)


def test_case_E05_graphemes_are_not_reencoded_or_expanded_to_whole_paragraphs(tmp_path):
    from novel.verify.revise.patch import prepare, splice

    prefix = "𠮷叔偏了偏头。"
    first = prefix + OLD
    report, comp, scene = _case(tmp_path, (first, RIGHT), areas=())
    action = overlap.Action(
        "rewrite",
        "正文",
        (Span(1, len(prefix), len(first)),),
        "本书正文保留既定事实。仅在该处另写表达，复查前后衔接。",
    )
    p = prepare(report, replace(comp, status="rewrite", actions=(action,)), scene, turn=1)
    assert OLD not in _user(p)
    assert splice(p, comp.candidate, NEW) == prefix + NEW + "\r\n" + RIGHT
    with pytest.raises(MaterialError):
        splice(p, comp.candidate, prefix + NEW)
    report, comp, scene = _case(tmp_path, (LEFT, "", OLD, RIGHT), areas=(1, 4))
    report.repairs[0].最小范围[:] = [1, 2, 3]
    p = prepare(report, comp, scene, turn=1)
    assert p.original.quote == LEFT + "\r\n\r\n" + OLD
    assert RIGHT not in _user(p)
    assert splice(p, comp.candidate, NEW) == NEW + "\r\n" + RIGHT


def test_case_E05_no_discretionary_or_stale_rewrite(tmp_path):
    from novel.verify.revise.patch import prepare

    report, comp, scene = _case(tmp_path)
    for different in ("disputed", "evidence", "blocked", "passed"):
        with pytest.raises(MaterialError):
            prepare(replace(report, status=different), comp, scene, turn=1)
    for diff in (
        dict(status="pending"),
        dict(status="replan"),
        dict(status="blocked"),
        dict(status="rewrite"),
        dict(extract="e" * 64),
    ):
        with pytest.raises(MaterialError):
            prepare(report, replace(comp, **diff), scene, turn=1)
    for turn in (0, True, 3):
        with pytest.raises(MaterialError):
            prepare(report, comp, scene, turn=turn)
    with pytest.raises(MaterialError):
        prepare(report, comp, replace(scene, trial=True), turn=1)
    report.repairs[0].最小范围[:] = [1, 3]
    with pytest.raises(MaterialError):
        prepare(report, comp, scene, turn=1)


@pytest.mark.parametrize(("lo", "hi"), [(1, 2), (3600, 3600)])
def test_case_E05_elastic_replacement_keeps_boundaries_without_filling_a_quota(tmp_path, lo, hi):
    from novel.verify.revise.patch import prepare, splice

    report, comp, scene = _case(tmp_path)
    scene = replace(scene, minimum=lo, maximum=hi)
    p = prepare(report, comp, scene, turn=1)
    assert "仅交替换文字" in _user(p) and "凑字" in _user(p)
    replacement = "许川的手在半空顿了顿。“这回可别再认错了。”他把原账册接了过去。"
    assert splice(p, comp.candidate, replacement) == "\r\n".join((LEFT, replacement, RIGHT))
    with pytest.raises(MaterialError, match="repeated_seam"):
        splice(p, comp.candidate, LEFT + replacement)
