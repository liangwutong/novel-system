"""N01 → E08. Bind the disclosure timeline to the actual writers in the signed assembly."""

from dataclasses import replace

import pytest

from novel.commit.preflight.writing import verify
from novel.verify.coverage import groups
from tests import test_release as public
from tests.test_coverage_review import merged
from tests.test_ending_grouped import approved as approved
from tests.test_ending_grouped import base as base
from tests.test_ending_grouped import closing as closing
from tests.test_ending_grouped import comparison_for as comparison_for
from tests.test_ending_grouped import end as end
from tests.test_ending_grouped import fixture as fixture
from tests.test_ending_grouped import grouped_passed as grouped_passed
from tests.test_ending_grouped import library as library
from tests.test_ending_grouped import opened as opened
from tests.test_ending_grouped import ready as ready
from tests.test_ending_grouped import released as released
from tests.test_ending_grouped import source as source
from tests.test_ending_grouped import two as two
from tests.test_preflight import gate
from tests.test_scene_chain import one, run

pytestmark = pytest.mark.offline


def test_case_N01_grouped_exposures_rebuild_hidden_history_and_live_writer_scope(two):
    options = dict(moments=(1, 2), contexts={2: {"speaker": "沈禾"}})
    stages = run(two, **options)
    _, old = one(two, 1, **options)
    stages.reopen(1)
    _, first = one(two, 1, **options)
    _, last = one(two, 2, **options)
    base = stages.assemble()
    release = public.prepare(two, contexts=options["contexts"])

    def verify_live(c):
        return verify(c, release, base.candidate)

    with pytest.raises(ValueError, match="uncommitted_extract"):
        stages.db.read(verify_live)
    assert merged(stages) == base
    obsolete, a, b = (p.candidate.manifest["calls"][0]["packet"] for p in (old, first, last))
    assert stages.db.read(verify_live) == (a, b)

    def preloaded(c):
        doc = base.candidate
        loaded = groups(c, release.store, release.snapshot, doc)
        with pytest.raises(ValueError, match="changed_scene_history"):
            verify(c, release, doc, groups=loaded[::-1])
        return verify(c, release, doc, groups=loaded)

    assert stages.db.read(preloaded) == (a, b)
    # The retiring W04 belongs to the previous disclosure chain only.
    assert release.gateway.approval.revoke(obsolete) == 1
    assert stages.db.read(verify_live) == (a, b)
    assert stages.db.read(lambda c: verify(c, stages.release_root, base.candidate)) == (a, b)
    missing_context = public.prepare(two)
    with pytest.raises(ValueError, match="changed_scene"):
        stages.db.read(lambda c: verify(c, missing_context, base.candidate))
    draft = base.candidate
    bad = replace(draft, manifest=dict(draft.manifest, calls=draft.manifest["calls"][1:]))
    with pytest.raises(ValueError):
        stages.db.read(lambda c: verify(c, release, bad))

    def damage(c, statement, task):
        assert c.execute(statement, (task,)).rowcount == 1
        return verify_live(c)

    for sql, task in (
        (
            "UPDATE task_calls SET input_sha256=lower(hex(zeroblob(32))) WHERE task_id=?",
            old.candidate.writer,
        ),
        ("UPDATE dispatch_replies SET content='错稿' WHERE task_id=?", first.candidate.writer),
        (
            "UPDATE release_steps SET context=lower(hex(zeroblob(32))) WHERE writer=?",
            last.candidate.writer,
        ),
        ("UPDATE send_reviews SET revoked=1 WHERE target_task=?", first.candidate.writer),
    ):
        with pytest.raises((ValueError, PermissionError)):
            stages.db.write(lambda c, sql=sql, task=task: damage(c, sql, task))
    assert stages.db.read(verify_live) == (a, b)
    assert release.gateway.approval.revoke(b) == 1
    with pytest.raises((ValueError, PermissionError)):
        stages.db.read(verify_live)


@pytest.fixture
def grouped_gate(approved, grouped_passed):
    return gate(approved, grouped_passed)


def test_case_N01_whole_chapter_proof_loses_authority_if_first_scene_is_revoked(
    grouped_gate, grouped_passed
):
    candidate = grouped_passed[0].aggregate.candidate
    first, last = (row["packet"] for row in candidate.manifest["calls"])
    prepared = grouped_gate.prepare("两场")
    request = prepared.request
    assert prepared.status == "可行"
    assert request.payload["writers"] == (first, last)
    assert request.payload["changes"] == grouped_passed[0].aggregate.digest
    assert grouped_gate.confirm(request).candidate == candidate
    assert grouped_gate.release.gateway.approval.revoke(first) == 1
    with pytest.raises((ValueError, PermissionError)):
        grouped_gate.db.read(lambda c: grouped_gate.fence(c, request))
    assert not grouped_gate.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
