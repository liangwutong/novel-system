"""Build keys contain no raw prose. Re-read and verify every staged citation against C01."""

from collections import defaultdict
from dataclasses import asdict, dataclass, replace

from novel.core.rights import Action, Grant, Selection, Use, Window
from novel.core.rights.policy import fingerprint, label, require
from novel.library.evidence import Located
from novel.library.evidence import Result as Evidence
from novel.library.evidence.checks import excerpts, locate, validate
from novel.library.index import IndexRef
from novel.library.index.documents import documents, parts
from novel.library.ingest import Prepared
from novel.library.processes import Result

MODES = (Action.SEARCH, Action.COMPARE)


@dataclass(frozen=True, slots=True)
class Recipe:
    parser: str
    splitter: str
    models: tuple[str, ...]
    instructions: str

    def __post_init__(self):
        require(type(self.models) is tuple and self.models, "missing_models")
        label(self.parser, self.splitter, self.instructions, *self.models)


@dataclass(frozen=True, slots=True)
class Gap:
    paragraph: int
    question_sha256: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Release:
    version: str
    stamp: str
    batch: str
    indexes: tuple[IndexRef, ...]
    gaps: tuple[Gap, ...]
    chapter_range: tuple[int, int] | None = None

    @property
    def key(self):
        return self.version, self.stamp, self.batch


def modes(use, grant):
    require(
        type(grant) is Grant
        and type(use) is Use
        and use.receiver is None
        and use.mode in MODES
        and use.purpose == grant.purpose,
        "local_query_required",
    )
    present = tuple(
        a for a in MODES if any(r.action == a and r.receiver is None for r in grant.rules)
    )
    require(use.mode in present, "unsupported_mode")
    return present


def release(meta, grant, batch):
    require(
        fingerprint(meta) == batch
        and (meta["version"], meta["stamp"]) == (grant.catalog, grant.fingerprint),
        "wrong_batch",
    )
    refs = tuple(
        IndexRef(
            grant.catalog,
            grant.fingerprint,
            fingerprint([batch, i, mode]),
            grant.purpose,
            mode,
            meta["encoder"],
            meta["lexicon"],
            Window(*section["bounds"]),
            section["total"],
        )
        for mode in meta["modes"]
        for i, section in enumerate(meta["sections"])
    )
    return Release(
        grant.catalog,
        grant.fingerprint,
        batch,
        refs,
        tuple(Gap(n, key, tuple(reasons)) for n, key, reasons in meta["gaps"]),
        tuple(meta["chapter_range"]) if "chapter_range" in meta else None,
    )


def _gaps(result, rows, prepared):
    """Deduplicate by source location and question, not by surface error text."""
    issues = defaultdict(set)

    def add(n, question, why):
        issues[n, fingerprint(question)].add(why)

    members = defaultdict(list)
    used = set()
    names = defaultdict(set)
    for (kind, _), entry in rows.items():
        d = entry.data
        if kind == "member":
            members[d.process].append(entry)
            if d.event:
                used.add(d.event)
        if kind == "name":
            names[d.original].add(d.person)
    volume_ends = {}
    for n, line in enumerate(prepared.edition.catalog.lines, 1):
        if line.length and prepared.locations[n - 1].kind == "body":
            volume_ends[line.volume] = n
    ends = set(volume_ends.values())
    for (kind, i), entry in rows.items():
        d = entry.data
        p = entry.first[0]
        if kind == "event" and i not in used:
            add(p, d.target, "事件未进入过程")
        if kind == "name" and len(names[d.original]) > 1:
            add(p, d.original, "同称待查")
        if kind == "scene" and not entry.verified:
            add(p, [kind, i], "场景未核")
        if kind == "description" and not entry.verified:
            add(p, [kind, i], "描述未核")
        if kind == "link" and not entry.verified:
            process = rows["member", d.left].data.process
            add(p, rows["process", process].data.question, "联系未核")
        if kind == "process":
            seq = sorted(members[i], key=lambda m: m.data.position)
            if not seq:
                add(p, d.question, "未找到前因")
            for m in reversed(seq):
                if m.last[0] in ends and m.data.result and m.data.position == 1:
                    add(m.first[0], d.question, "卷末结果缺前因")
                if m.data.skipped:
                    add(m.data.skipped.first, d.question, "补查跳读段")
        if kind == "disclosure" and d.previous and not entry.verified:
            add(p, d.claim, "后证待查")
    for path in result.paths:
        if path.missing:
            add(path.last, path.question, "补查中间行动")
    for gap in prepared.gaps:
        add(gap.before or 1, ["gap", gap.first, gap.last], "正文缺章")
    return [(n, key, sorted(tags)) for (n, key), tags in sorted(issues.items())]


def assemble(index, use, grant, prepared, result, recipe):
    scope = modes(use, grant)
    require(
        type(prepared) is Prepared
        and type(result) is Result
        and type(recipe) is Recipe
        and prepared.version == grant.catalog == result.version
        and result.stamp == grant.fingerprint
        and prepared.manifest.evidence == grant.evidence,
        "wrong_edition",
    )
    catalog = prepared.edition.catalog
    encoder = index.encoder.version
    lexicon = index.lexicon.version
    meta = dict(
        schema=1,
        version=prepared.version,
        stamp=grant.fingerprint,
        source=catalog.original.sha256,
        recipe=asdict(recipe),
        modes=scope,
        encoder=encoder,
        lexicon=lexicon,
        sections=[],
    )
    if prepared.chapter_range:
        meta["chapter_range"] = list(prepared.chapter_range)
    rows = {}
    built = []
    covered = set()
    expected = {
        i
        for i, (loc, line) in enumerate(zip(prepared.locations, catalog.lines, strict=True), 1)
        if loc.kind == "body" and line.length and prepared.includes(i)
    }
    for section in prepared.sections:
        selection = Selection(grant, section)
        for mode in scope:
            require(
                index._resolve(replace(use, mode=mode), selection, building=True)
                == prepared.edition,
                "wrong_permit",
            )
        reading = index.library.prepare(replace(use, mode=Action.EMBED), (selection,))
        original = excerpts(reading.citations[0])
        verified = []
        for group in result.groups:
            w = group.responsibility
            if not section.covers(w):
                continue
            numbers = set(range(w.first, w.last + 1))
            require(
                not numbers & covered
                and w.start == 0
                and w.end == catalog.lines[w.last - 1].length
                and all(prepared.locations[n - 1].kind == "body" for n in numbers),
                "invalid_coverage",
            )
            covered.update(numbers)
            found = locate(group.records, selection, original, catalog, w, prepared)
            require(not rows.keys() & found.keys(), "duplicate_number")
            validate({}, found)
            rows.update(found)
            for (kind, i), entry in found.items():
                if entry.verified:
                    located = tuple(
                        Located(result.version, n, original[n][1][a:b], a, b)
                        for n, a, b, _ in entry.anchors
                    )
                    verified.append(Evidence(kind, i, entry.data, True, located, result.stamp))
        docs = documents(reading, prepared, verified)
        pieces = list(parts(index.encoder, index.lexicon, docs, catalog.lines))
        require(pieces, "empty_index")
        built.append((pieces, verified))
        meta["sections"].append(
            dict(
                bounds=[section.first, section.start, section.last, section.end],
                total=len(pieces),
                index_sha256=fingerprint([k for k, _ in pieces]),
            )
        )
    require(
        expected
        and expected <= covered
        and all(any(s.covers(g.responsibility) for s in prepared.sections) for g in result.groups),
        "missing_coverage",
    )
    revisions = {
        k: fingerprint([k, entry.verified, entry.data.model_dump(mode="json"), entry.anchors])
        for k, entry in rows.items()
    }
    meta["gaps"] = _gaps(result, rows, prepared)
    meta["records"] = fingerprint(sorted(revisions.items()))
    require(
        index.encoder.version == encoder and index.lexicon.version == lexicon, "generation_changed"
    )
    return release(meta, grant, fingerprint(meta)), meta, rows, revisions, built
