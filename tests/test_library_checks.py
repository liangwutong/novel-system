"""C08. Fresh, self-authored editions. Only the remote L07 response is replayed."""

import uuid
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import Domain, Kind, TextVersion
from novel.core.material import Source as Origin
from novel.core.rights import Action, Rule, Selection, Use, Window
from novel.library.alignment import Background, event_step
from novel.library.evidence import Event, Evidence, Name, Quote, Record, Scene
from novel.library.index import Index, Lexicon, event_text
from novel.library.ingest import Chapter, Manifest, ingest
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, ManagedCopies
from tests.test_gateway_approval import setup as setup
from tests.test_library_review import TARGET, answer
from tests.test_library_rights import NOW, sample
from tests.test_library_verify import Replies

pytestmark = pytest.mark.offline

# scene, name, chosen action, result. The first three source editions share a work.
WATER = ((3, "许川", "隔墙报三户人名", "翻到朱圈"), (4, "许川", "领三户到县衙", "得知朱圈记录代偿"))
SCENES = (
    WATER,
    WATER,
    WATER,
    ((1, "周照", "捡到契纸", "藏在手里"), (5, "他", "推开印泥", "等人归来")),
    ((3, "陈师傅", "递出饭盒", "让徒弟排队"), (5, "陈师傅", "交出旧簿", "逐一签名")),
)


def _event(n, actor, choice, result):
    name = Name(scene=n, person=1, original=actor)
    event = Event(scene=n, actor=n, target="在场人", choice=choice, result=result)
    return name, event


def _publish(env, path, batch, i, *, unsectioned=False):
    from novel.library.checks import Source

    edition, grant, _, text = sample(batch, i)
    c = edition.catalog
    lines = text.decode().splitlines()
    files = {str(n): line.encode() for n, line in enumerate(lines, 1)}
    chapters = tuple(
        Chapter(n, str(n), sha256(files[str(n)]).hexdigest(), f"章{n}", line.volume)
        for n, line in enumerate(c.lines, 1)
    )
    if unsectioned:
        files = {"story": text}
        chapters = (Chapter(1, "story", sha256(text).hexdigest(), None),)
    doc = Manifest(
        c.work_id,
        c.source_id,
        c.revision,
        edition.group,
        batch,
        edition.holder,
        edition.withdrawal,
        grant.evidence,
        True,
        len(chapters),
        chapters,
    )
    prepared = ingest(
        doc,
        files,
        lambda key: LocalMaterialStore(path / "pack", key, external=True),
        lambda *_: grant.evidence,
    )
    base = replace(
        grant,
        subject=env.use.subject,
        project=env.book,
        purpose=env.use.purpose,
        catalog=prepared.version,
    )
    prepared.publish(env.builder, env.publisher, base)
    env.ledger.issue(base)
    full = prepared.sections[0]
    selected = Selection(base, full)
    joint = replace(
        base,
        name=base.name + "L07",
        purpose="review",
        rules=tuple(
            Rule(a, full, r)
            for a, r in (*env.joint.needed(), (Action.RETAIN, None), (Action.PARSE, None))
        ),
    )
    prepared.publish(env.builder, env.publisher, joint)
    env.ledger.issue(joint)
    env.grants[prepared.version] = joint
    events = []
    for n, (p, actor, choice, result) in enumerate(SCENES[i], 1):
        name, event = _event(n, actor, choice, result)
        events.append((name, event))
        scene = Scene(narrator=actor, participants=(actor,), occasion="街口")
        rows = tuple(
            Record(n, d, (Quote(prepared.version, p, lines[p - 1]),), True)
            for d in (name, event, scene)
        )
        env.stage.write(
            replace(env.use, mode=Action.PARSE),
            selected,
            rows,
            prepared=prepared,
            responsibility=Window(p, 0, p, len(lines[p - 1])),
        )
    ref = env.builder_index.build(env.use, selected, prepared=prepared, evidence=env.evidence)
    steps = []
    readings = []
    for n, (name, event) in enumerate(events, 1):
        hits = env.index.semantic(
            env.use, selected, ref, event_text(event, {n: name}), kind="event"
        )
        hit = next(h for h in hits if h.number == n)
        steps.append(event_step(env.encoder, event, {n: name}, hit, action=n))
        readings.append(hit.reading)
    return Source(prepared, selected, ref, tuple(steps), tuple(readings))


def _request(env, path, mode, kind="normal", scope="段甲"):
    from novel.library.checks import Request

    normal = kind == "normal"
    entries = ((0, "罗七", "在街角买粥", "付清了钱"),) if normal else WATER
    lines = {
        "normal": ["罗七早起买了一碗粥，付了钱。"],
        "renamed": ["熊安在墙外念了三家的户主。", "熊安又将三家带进县里，红记原为代偿的凭据。"],
        "quoted": [s.evidence.quote for s in env.sources[0].steps],
    }[kind]
    raw = "\n".join(lines).encode()
    locked = mode == "book"
    own = Origin(
        Domain.FINAL if locked else Domain.CANDIDATE,
        env.book,
        1 + int(sha256(raw).hexdigest()[:10], 16),
        1,
        None if locked else mode,
    )
    store = LocalMaterialStore(path / "bookfiles", env.book)
    doc = TextVersion.load(
        store, store.put(own, Kind.ORIGINAL, raw), store.put(own, Kind.TEXT, raw)
    )
    steps = []
    for n, (_, actor, choice, result) in enumerate(entries, 1):
        name, event = _event(n, "熊安" if kind == "renamed" else actor, choice, result)
        q = doc.excerpt(n, 0, n, len(lines[n - 1]))
        steps.append(event_step(env.encoder, event, {n: name}, q, action=n, common=normal))
    return Request(
        mode,
        doc.text.sha256,
        scope,
        doc,
        tuple(steps),
        "市井",
        receipts=env.sources[0].readings,
        query=entries[0][2],
        context="街口的前后变化",
        independent="来自本书已有约定",
        commission="主角亲历",
        editable=() if locked else ("决定甲",),
        locked=("已锁甲",) if locked else (),
    )


@contextmanager
def sample_checks(tmp_path, setup, indices=(0,), *, unsectioned=()):
    from novel.library.checks import Checks
    from novel.library.review import Review
    from ops.encoder import Encoder
    from ops.library import database, sandbox

    gw, *_ = setup("single")
    cfg = load_config(tmp_path / "profile.toml", base=tmp_path / "base.toml", environ={})
    book = gw.service.book
    env = SimpleNamespace(
        book=book,
        db=gw.service.db,
        grants={},
        use=Use(cfg.subject, book, "比对", Action.COMPARE),
        joint=Use(cfg.subject, book, "review", Action.COMPARE, TARGET),
        ledger=LocalLedger(tmp_path / "ledger"),
        owner=ManagedCopies(tmp_path / "copies"),
    )
    with Encoder() as encoder, sandbox(cfg.subject, book, lambda: NOW) as adapters:
        env.builder, env.publisher, env.library = adapters
        env.encoder = encoder
        lexicon = Lexicon(("许川", "报人名"))
        stage = partial(database, "stage")
        query = partial(database, "query")
        env.stage = Evidence(stage, env.library)
        env.evidence = Evidence(query, env.library)
        env.builder_index = Index(stage, env.library, encoder, lexicon)
        env.index = Index(query, env.library, encoder, lexicon)
        batch = uuid.uuid4().hex
        env.sources = tuple(
            _publish(env, tmp_path, batch, i, unsectioned=i in unsectioned) for i in indices
        )
        env.request = partial(_request, env, tmp_path)
        env.background = Background(
            "市井", ((env.request("main").steps[0].vector, env.sources[0].steps[0].vector),)
        )
        replies = Replies(gw.service.runtime)
        env.calls = replies.calls

        def review(issue, windows):
            grant = env.grants[issue.variant.ref.version]
            reader = env.library.reader(env.joint, tuple(Selection(grant, w) for w in windows))
            joint = replay_gateway(
                cfg, gw.service, replace(gw.authority, reader=reader), replay=replies
            )
            verdict = "局部重写" if "wording" in issue.case.kind.split("+") else "重新构思"
            row = answer(issue, verdict)
            for key, q in (
                ("本书依据", issue.case.local[0]),
                ("原作依据", issue.variant.external[0]),
            ):
                row[key][0].update(段号=q.spans[0].paragraph, 原句=q.quote.splitlines()[0])
            replies.frames = [(issue.mode, row)]
            return Review(joint, reader, env.joint, grant, local_reader=env.library)

        env.review = review
        env.checks = Checks(env.library, env.index, review=review)
        yield env


def test_case_C08_three_gates_no_model_without_issue(tmp_path, setup):
    with sample_checks(tmp_path, setup) as env:
        for mode in ("plan", "main", "book"):
            req = env.request(mode)
            result = env.checks.check(req, env.sources, background=env.background)
            assert result.passed and result.checked and not result.gaps and not env.calls
            assert env.checks.confirm(result, req, env.sources)
            assert not env.checks.confirm(result, env.request(mode, "renamed"), env.sources)
        for mode in ("plan", "main", "book"):
            req = env.request(mode, "renamed")
            result = env.checks.check(req, env.sources, background=env.background)
            assert not result.passed and result.cases and not result.gaps
            assert result.outcomes[0].status == ("blocked" if mode == "book" else "replan")
            assert result.outcomes[0].proof
        assert len(env.calls) == 3


def test_case_C08_recovery_timeout_revocation_and_backup(tmp_path, setup, monkeypatch):
    from novel.core.rights import Artifact, RightsError
    from novel.library.checks import revoke
    from ops.library import database

    with sample_checks(tmp_path, setup, (0, 1)) as env:
        req = env.request("plan")
        first, second = env.sources
        g = first.selection.grant

        def check(q=req):
            return env.checks.check(q, env.sources, background=env.background)

        partial_reads = []
        original = env.index.semantic

        def semantic(*args, **kwargs):
            partial_reads.append(args[1].grant.fingerprint)
            return original(*args, **kwargs)

        monkeypatch.setattr(env.index, "semantic", semantic)
        resolve = env.library.resolve

        def offline(catalog, *args):
            if catalog == second.ref.version:
                raise RightsError("library_unavailable")
            return resolve(catalog, *args)

        with monkeypatch.context() as m:
            m.setattr(env.library, "resolve", offline)
            unavailable = check()
            assert not unavailable.passed and unavailable.gaps and len(unavailable.checked) == 1
        normal = check()
        assert normal.passed and len(normal.checked) == 2
        assert partial_reads == [g.fingerprint, second.ref.stamp]
        assert not env.checks.confirm(
            normal, req, env.sources, background=Background(req.genre, env.background.pairs * 2)
        )
        assert not env.checks.confirm(normal, req, (second,))
        assert not env.checks.check(req, (second,), background=env.background).passed
        with monkeypatch.context() as m:
            calls = []

            def timeout(*args, **kwargs):
                calls.append(1)
                raise TimeoutError()

            m.setattr(Replies, "__call__", timeout)
            issue = env.request("main", "renamed", "未决")
            unknown = env.checks.check(issue, (first,), background=env.background)
            assert unknown.pending and not unknown.passed
            assert (
                env.db.read(
                    lambda c: c.execute(
                        "SELECT COUNT(*) FROM task_calls WHERE state='unknown'"
                    ).fetchone()[0]
                )
                == 1
            )
            assert not env.checks.check(issue, (first,), background=env.background).passed
            assert calls == [1]

        # Only a dedicated, ledger-tracked copy may be removed.
        env.owner.root.mkdir(mode=0o700)
        data = b"controlled C08 backup"
        backup = Artifact("backup", sha256(b"copy").hexdigest(), sha256(data).hexdigest())
        path = env.owner.root / ("backup-" + backup.key)
        env.ledger.track(g, backup)

        def write():
            path.write_bytes(data)
            path.chmod(0o600)

        env.ledger.publish(
            first.selection,
            backup,
            use=replace(env.use, mode=Action.RETAIN),
            now=lambda: NOW,
            commit=write,
        )

        def withdraw():
            return revoke(env.publisher, g, env.ledger, env.owner, env.db, env.book)

        with monkeypatch.context() as m:
            m.setattr(env.owner, "remove", lambda _: None)
            with pytest.raises(RightsError, match="cleanup_pending"):
                withdraw()
        assert path.exists() and env.ledger.receipt(g).pending == (backup,)
        assert not env.checks.confirm(normal, req, env.sources)
        with pytest.raises(RightsError):
            env.library.recheck(first.readings[0], first.readings[0].fingerprint, env.use)
        receipt = withdraw()
        assert receipt.tasks and receipt.readings and receipt.copies.confirmed == (backup,)
        assert not path.exists() and not receipt.copies.pending
        with database("stage") as db:
            for table in (
                "index_people",
                "index_parts",
                "index_builds",
                "dependencies",
                "passages",
                "evidence",
            ):
                assert not db.execute(
                    f"SELECT 1 FROM archive.{table} WHERE stamp=%s", (g.fingerprint,)
                ).fetchone()
            assert db.execute(
                "SELECT 1 FROM archive.index_parts WHERE stamp=%s", (second.ref.stamp,)
            ).fetchone()
        with database("publish") as db:
            assert db.execute(
                "SELECT status FROM archive.permits WHERE stamp=%s", (g.fingerprint,)
            ).fetchone() == ("clean",)
            assert db.execute(
                "SELECT 1 FROM archive.receipts WHERE stamp=%s", (g.fingerprint,)
            ).fetchone()
