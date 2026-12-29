"""Exercise C01 with a complete staged original and expiry over the same publication."""

import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from novel.core.rights import Action, Grant, RightsError, Rule, Use, Window
from novel.library.ingest import Chapter, Manifest, ingest
from novel.storage.material import LocalMaterialStore
from ops.library import sandbox

pytestmark = pytest.mark.offline


def test_case_C01_real_staging_directory_revoked(tmp_path):
    batch = uuid.uuid4().hex
    parts = {
        "一": "门上刻着第Ａ号。\r\n他朝里喊了一声。".encode(),
        "二": "里面无人。".encode("gb18030"),
    }
    evidence = sha256(batch.encode()).hexdigest()
    chapters = tuple(
        Chapter(n, k, sha256(v).hexdigest(), k, volume=n, encoding="utf-8" if n == 1 else "gb18030")
        for n, (k, v) in enumerate(parts.items(), 1)
    )
    source = Manifest(
        "空门", batch, 1, "组", batch, "自拟", "撤权登记", evidence, True, 2, chapters
    )
    item = ingest(
        source,
        parts,
        lambda k: LocalMaterialStore(tmp_path / "pack", k, external=True),
        lambda m, act: m.evidence,
    )
    now = datetime(2026, 12, 15, tzinfo=UTC)
    grant = Grant(
        batch,
        1,
        item.version,
        "资料员",
        "本地",
        "索引",
        now,
        now + timedelta(days=1),
        evidence,
        tuple(
            Rule(a, item.sections[0])
            for a in (Action.READ, Action.PARSE, Action.RETAIN, Action.SEARCH)
        ),
    )
    use = Use(grant.subject, grant.project, grant.purpose, Action.SEARCH)
    with sandbox(grant.subject, grant.project, lambda: now) as (builder, publisher, library):
        assert item.publish(builder, publisher, grant) == grant.fingerprint
        assert item.publish(builder, publisher, grant) == grant.fingerprint
        selection = library.resolve(item.version, batch, 1, use, item.sections[0]).selection
        reader = library.reader(use, (selection,))
        (chunk,) = item.search(reader, use, selection)
        assert chunk.text == "门上刻着第A号他朝里喊了一声里面无人"
        assert chunk.window(12, 16) == Window(2, 5, 3, 2)
        publisher.revoke(grant)
        with pytest.raises(RightsError):
            item.search(reader, use, selection)
