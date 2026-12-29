"""D09. Real C05/C06/C08 and local grants. Only the C04 search endpoints are scripted."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.material import Domain, Versions
from novel.library.alignment import Background, Step, Vector
from novel.library.checks import Checks, Source
from novel.library.index import IndexRef
from novel.library.review.rights import withdraw
from novel.planning.actions import Action
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database
from tests.test_library_alignment import VERSION, unit
from tests.test_library_fingerprint import USE
from tests.test_library_fingerprint import fixture as fixture
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline
OLD = "渡口风停之前把青铜铃收好"
BOOK = USE.project


class Encoder:
    version = VERSION

    def __init__(self):
        self.encoded = []

    def encode(self, texts):
        self.encoded.extend(texts)
        return tuple(unit(1) for _ in texts)


def _comparison(fixture, store, book, subject):
    from novel.planning import comparison as bridge

    prepared, reader, sel, ledger = fixture[1](OLD)
    grant = replace(sel.grant, name="受理案", project=book, subject=subject)
    ledger.issue(grant)
    sel = replace(sel, grant=grant)
    reader = replace(reader, project=book, subject=subject)
    active = replace(USE, project=book, subject=subject)
    ref = IndexRef(
        prepared.version,
        grant.fingerprint,
        "b" * 64,
        USE.purpose,
        "compare",
        VERSION,
        "c" * 64,
        sel.bounds,
        1,
    )
    reading = reader.prepare(active, (sel,))
    vec = Vector(VERSION, unit(0))
    source = Source(prepared, sel, ref, (Step(1, 1, reading.citations[0], vec, 1),), (reading,))
    bg = Background("悬疑", ((vec, Vector(VERSION, unit(2))),))

    def resolve(catalog, name, revision, use, bounds):
        assert use == active and (catalog, name, revision) == (
            grant.catalog,
            grant.name,
            grant.revision,
        )
        ledger.require_active((grant,))
        return SimpleNamespace(selection=replace(sel, bounds=bounds), edition=prepared.edition)

    catalog = SimpleNamespace(prepare=reader.prepare, recheck=reader.recheck, resolve=resolve)

    def lookup(*args, **kwargs):
        return (SimpleNamespace(citation=reading.citations[0], number=1),)

    index = SimpleNamespace(
        lexicon=SimpleNamespace(version=ref.lexicon),
        encoder=Encoder(),
        semantic=lookup,
        keyword=lookup,
    )
    svc = bridge.Comparison(store, Checks(catalog, index), (source,), background=bg)
    return svc, ledger, grant, index


@pytest.fixture
def comparison_for(fixture):
    return lambda store, book, subject: _comparison(fixture, store, book, subject)[0]


@pytest.fixture
def setup(tmp_path, fixture):
    from novel.planning import comparison as bridge

    svc, ledger, grant, index = _comparison(
        fixture, LocalMaterialStore(tmp_path / "book", BOOK), BOOK, USE.subject
    )
    snapshot = Versions(BOOK, "s1", 1, 0, 1, 0, 1, 1, 1)
    acts = (
        Action.model_validate(step()),
        Action.model_validate(step("送账", result=("退回副本",))),
    )
    text = "回到渡口清点旧账。\n" + "\n".join(map(bridge.render_action, acts)) + "\n需亲自交付。"
    material = bridge.Material(
        BOOK, snapshot, "全书", 7, "d" * 64, text, acts, ("必须自己送回旧账。",)
    )
    return svc, material, ledger, grant, index


def test_case_D09_plan_frozen_against_receipt_and_revocation(tmp_path, setup):
    svc, m, ledger, grant, index = setup
    result = svc.check(m)
    assert result.passed and result.mode == "plan" and result.candidate == m.candidate
    assert result.checked[0].stamp == grant.fingerprint
    assert len(index.encoder.encoded) == 2
    with Database(tmp_path / "fence.db", subject=grant.subject, book_id=BOOK) as db:

        def allowed():
            return db.read(lambda c: svc.fence(c, m, result))

        assert not allowed()
        assert svc.confirm(m, result) and allowed()
        assert len(index.encoder.encoded) == 2
        for wrong in (
            replace(m, text=m.text + "续"),
            replace(m, version=8),
            replace(m, commission=("别的委托",)),
            replace(m, snapshot=replace(m.snapshot, memory=5)),
        ):
            assert not svc.confirm(wrong, result)
        assert not svc.confirm(m, replace(result, key="e" * 64))
        assert svc.confirm(m, result)
        withdraw(db, BOOK, grant.fingerprint)
        assert not allowed()
        ledger.revoke(grant)
        assert not svc.confirm(m, result)


def test_case_D09_plan_c08_blocks_overlap_and_missing_library(setup):
    from novel.planning.comparison import Comparison

    svc, m, *_ = setup
    copied = replace(m, text=OLD + "\n" + m.text)
    result = svc.check(copied)
    assert result.pending and result.cases and not result.passed
    assert result.cases[0].local[0].source.domain == Domain.CANDIDATE
    assert result.cases[0].local[0].quote == OLD
    assert not svc.confirm(copied, result)
    blank = Comparison(svc.store, svc.checks, (), background=svc.background)
    missing = blank.check(m)
    assert not missing.passed and not blank.confirm(m, missing)


def test_case_D09_plan_missing_extra_or_permuted_actions_are_not_anchored(setup):
    svc, m, *_ = setup
    head = m.text.splitlines()
    for lines in (
        head[1:2],
        [head[2], head[1]],
        head + [head[1]],
        [head[1], head[2].replace("退回副本", "退回原件")],
    ):
        with pytest.raises(ValueError):
            svc.check(replace(m, text="\n".join(lines)))


def test_case_D09_repeated_candidate_revokes_prior_confirmation(setup):
    svc, m, *_ = setup
    original = svc.check(m)
    assert svc.confirm(m, original)
    changed = replace(m, snapshot=replace(m.snapshot, plan=2))
    latest = svc.check(changed)
    assert latest.passed and latest.key != original.key
    assert not svc.confirm(m, original) and svc.confirm(changed, latest)
    assert not svc.confirm(changed, original)


def test_case_D09_full_action_and_single_physical_line():
    from novel.planning.comparison import render_action

    data = step()
    data["行动"]["描述"] = "她回到柜台。\r\n两本同时交付。"
    line = render_action(Action.model_validate(data))
    assert len(line.splitlines()) == 1
    for word in (
        "她回到柜台",
        "两本同时交付",
        "封存旧本已有凭据",
        "取回新账已有凭据",
        "实体1",
        "实体2",
        "渡口",
    ):
        assert word in line


def test_case_D09_plan_missing_local_copy_or_new_required_name_needs_recheck(setup, monkeypatch):
    from novel.core.material import MaterialError

    svc, m, *_ = setup
    result = svc.check(m)
    svc.names = ("北岸闲客",)
    assert not svc.confirm(m, result)
    svc.names = ()

    def gone(_):
        raise MaterialError("object_unavailable")

    monkeypatch.setattr(svc.store, "read", gone)
    assert not svc.confirm(m, result)
