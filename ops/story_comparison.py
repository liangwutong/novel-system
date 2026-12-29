"""按书恢复 C08 比对来源。无例对照只核项目自拟控制段。"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import UTC
from hashlib import sha256

from novel.core.rights import Action, Grant, Reader, Rule, Selection, Use
from novel.core.rights.policy import fingerprint, require
from novel.library.alignment import Background, Vector, event_step
from novel.library.checks import Checks, Source
from novel.library.evidence import Event, Name
from novel.library.index import Hit, IndexRef, Lexicon, event_text
from novel.library.ingest import Chapter, Manifest, ingest
from novel.library.rights import Edition, SourceProof
from novel.planning.comparison import Comparison
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage

from .encoder import Encoder

_TEXT = "柏砚把七根短笛排在结冰的井沿上，井底那座倒悬的村庄便亮起了第八盏灯。"
_LEXICON = Lexicon(("柏砚", "井沿", "短笛"))
_ACTIONS = (Action.READ, Action.RETAIN, Action.PARSE, Action.EMBED, Action.COMPARE)


@dataclass(frozen=True, slots=True)
class _Local(Reader):
    edition: Edition
    grant: Grant

    def resolve(self, catalog, name, revision, use, bounds):
        g = self.grant
        require((catalog, name, revision) == (g.catalog, g.name, g.revision), "wrong_control")
        selection = Selection(g, bounds)
        self.prepare(use, (selection,))
        return SourceProof(self.edition, selection)


class _ControlIndex:
    """One event fits in memory. Both C04 queries inspect the full local edition."""

    lexicon = _LEXICON

    def __init__(self, reader, encoder, source, text):
        self.reader, self.encoder, self.source = reader, encoder, source
        self.words = frozenset(self.lexicon.tokens(text))

    def _hit(self, use, selection, ref, kind):
        source = self.source
        require(
            kind == "event" and ref == source.ref and selection == source.selection, "wrong_control"
        )
        (reading,) = source.readings
        self.reader.recheck(reading, reading.fingerprint, use)
        return Hit(ref, kind, 1, 1, 1, selection.bounds, (1,), (1,), 0.0, reading)

    def keyword(self, use, selection, ref, query, *, kind):
        hit = self._hit(use, selection, ref, kind)
        shared = self.words.intersection(self.lexicon.tokens(query))
        return (replace(hit, score=float(len(shared))),) if shared else ()

    def semantic(self, use, selection, ref, query, *, kind):
        hit = self._hit(use, selection, ref, kind)
        (values,) = self.encoder.encode((query,))
        score = self.source.steps[0].vector.cosine(Vector(self.encoder.version, values))
        return (replace(hit, score=score),)


def _local(config, store, window, now):
    book = store.owner_id
    require(not store.external and store.root == config.book_dir(book), "wrong_control_book")
    start, end = window.start.astimezone(UTC), window.end.astimezone(UTC)
    require(start <= now() < end, "expired_control")
    root = config.library.objects / "A-control" / book
    raw = _TEXT.encode()
    ch = Chapter(1, "control", sha256(raw).hexdigest(), None)
    pin = fingerprint(["A-local", ch.sha256])
    manifest = Manifest(
        "井沿", "项目自拟", 1, "C08", "A-local-v1", "本项目", "本机撤回", pin, True, 1, (ch,)
    )

    def scope(doc, action):
        require(doc == manifest and action in _ACTIONS, "wrong_control")
        return pin

    pack = root / "objects"
    prepared = ingest(
        manifest, {ch.key: raw}, lambda key: LocalMaterialStore(pack, key, external=True), scope
    )
    (span,) = prepared.sections
    use = Use(config.subject, book, "A组本地比对", Action.COMPARE)
    grant = Grant(
        "control",
        1,
        prepared.version,
        use.subject,
        book,
        use.purpose,
        start,
        end,
        pin,
        tuple(Rule(a, span) for a in _ACTIONS),
    )
    ledger = LocalLedger(root / "rights")
    ledger.issue(grant)
    reader = _Local(
        LocalPackage(pack, (prepared.pin,)), ledger, use.subject, book, now, prepared.edition, grant
    )
    selected = Selection(grant, span)
    reader.resolve(grant.catalog, grant.name, 1, replace(use, mode=Action.EMBED), span)
    return prepared, selected, reader, reader.prepare(use, (selected,))


@contextmanager
def for_book(cfg, service, store, meter, comparison, *, frames=()):
    """Carry adopted plans, writer disclosures and locked C08 editions across restarts."""
    from novel.bootstrap.flash import require as check

    if comparison is not None:
        check(comparison.store is store and store.owner_id == service.book, "wrong_study_book")
    sources = (
        {(s.ref.version, s.ref.stamp) for s in comparison.sources}
        if comparison is not None
        else set()
    )
    required = service.db.read(
        lambda c: c.execute(
            """SELECT DISTINCT m.version,m.comparison FROM learning_uses u
           JOIN learning_materials m USING(book_id,packet)
           WHERE u.book_id=? AND (u.adoption IS NOT NULL OR
             (json_extract(u.manifest,'$.role.card')='W04' AND EXISTS (
               SELECT 1 FROM task_calls t WHERE t.book_id=u.book_id AND t.task_id=u.task_id
               AND t.attempt=u.attempt AND t.input_sha256=u.packet AND t.state!='rejected')))""",
            (service.book,),
        ).fetchall()
    )
    check(all(tuple(row) in sources for row in required), "missing_study_comparison")
    active = (
        nullcontext(comparison)
        if comparison is not None
        else control(cfg, store, meter.flash_window, service.runtime.clock.utc_now)
    )
    with active as port:
        # As in E11, an index rebuild is allowed. A different edition batch is not.
        editions = {(s.ref.version, s.prepared.edition.batch) for s in port.sources}
        check(
            all(
                (v, batch) in editions
                for f in frames
                for v, batch, _, _ in f.request.payload["sources"]
            ),
            "missing_study_comparison",
        )
        yield port


@contextmanager
def control(config, store, window, now):
    """Bind the same Comparison to planning, candidate review and delivery. Hits stay pending."""
    prepared, selected, reader, reading = _local(config, store, window, now)
    event = Event(
        scene=1, actor=1, target="井沿", choice="沿井口摆七根短笛", result="倒悬村庄亮起第八盏灯"
    )
    names = {1: Name(scene=1, person=1, original="柏砚")}
    text = event_text(event, names)
    with Encoder() as encoder:
        grant = selected.grant
        build = fingerprint(
            [prepared.version, grant.fingerprint, encoder.version, _LEXICON.version, text]
        )
        ref = IndexRef(
            prepared.version,
            grant.fingerprint,
            build,
            grant.purpose,
            "compare",
            encoder.version,
            _LEXICON.version,
            selected.bounds,
            1,
        )
        step = event_step(encoder, event, names, reading.citations[0], action=1)
        source = Source(prepared, selected, ref, (step,), (reading,))
        checks = Checks(reader, _ControlIndex(reader, encoder, source, text))
        # Independent, unrelated event pair for C06. A-group claims extend only to this control.
        background = encoder.encode(
            ("摊主烧水沏茶，等街口的客人入座。", "旅人绕过林地，寻找失散的马匹。")
        )
        pair = tuple(Vector(encoder.version, v) for v in background)
        yield Comparison(store, checks, (source,), background=Background("男频长篇", (pair,)))
