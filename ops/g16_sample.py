"""G16. One fixed synthetic edition, no transport or access to a paid account."""

import json
from dataclasses import dataclass
from datetime import UTC
from hashlib import sha256
from pathlib import Path

from novel.core.rights import Action, Grant, Reader, Receiver, Rule, Selection, Use
from novel.core.rights.policy import G16_WORKBOOKS, fingerprint, require
from novel.library.ingest import Chapter, Manifest, Prepared, ingest
from novel.library.scenes import Scenes
from novel.library.scenes.windows import Batch, partition, source
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage

RECEIVERS = {
    role: Receiver(role, "deepseek", "cn", None, True, True) for role in ("L01", "L02", "L03")
}
_BASE = "ed7379a647435a3705309006575f1f5c3f28c90c1e08941636f76eed03940f9f"


def workbook(seam, edition="water"):
    if edition == "night-pilot":
        require(seam is False, "unknown_layout")
        return "annotation_" + fingerprint(["C02-night-ferry", "180+16", 1])[:32]
    require(type(seam) is bool and edition in ("night", "water"), "unknown_layout")
    if edition == "night":
        return "annotation_" + fingerprint(["C02-night-ferry", 2, seam])[:32]
    return G16_WORKBOOKS[int(seam)]


def _edition():
    # Reuse C01 without editing that fixture or exposing a user-file argument.
    path = Path(__file__).resolve().parents[1] / "tests/fixtures/C01/books.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["水门"]
    require(sha256("\n".join(rows).encode()).hexdigest() == _BASE, "changed_fixture")
    rows[0] += "\n守桥的赵全在门外喊了一声，见无人答应，撑着伞回家了。"
    rows[3] += "\n堂上答话的赵全是县衙的账房。跟他同名的那个守桥人还在家里睡觉。"
    files = {str(i): row.encode() for i, row in enumerate(rows, 1)}
    chapters = tuple(
        Chapter(i, key, sha256(raw).hexdigest(), f"第{i}章", 1 if i <= 3 else 2)
        for i, (key, raw) in enumerate(files.items(), 1)
    )
    evidence = fingerprint(["G16", "synthetic", [c.sha256 for c in chapters]])
    return Manifest(
        "水门",
        "C01-G16",
        2,
        "水门",
        "G16-v2",
        "本项目自拟",
        "本机撤回",
        evidence,
        True,
        len(chapters),
        chapters,
    ), files


@dataclass(frozen=True, slots=True)
class Sample:
    book: str
    root: Path
    prepared: Prepared
    grant: Grant
    reader: Reader
    limit: int
    neighbor: int
    batches: tuple[Batch, ...]

    def scenes(self, gateway, profile=None):
        return Scenes(
            gateway,
            self.prepared,
            self.grant,
            RECEIVERS["L01"],
            limit=self.limit,
            neighbor=self.neighbor,
            profile=profile,
        )


def prepare(config, window, now, *, seam=False, edition="water"):
    """Stage the same local package for both layouts. The gateway verifies live authority separately."""
    return _prepare(config, window, now, seam, LocalMaterialStore, LocalLedger, edition=edition)


def _prepare(config, window, now, seam, store, permissions, *, edition="water"):
    book = workbook(seam, edition)
    start, end = window.start.astimezone(UTC), window.end.astimezone(UTC)
    require(start <= now() < end, "not_current")
    if edition in ("night", "night-pilot"):
        from .study_txt import synthetic_edition

        manifest, files = synthetic_edition()
    else:
        manifest, files = _edition()
    root = config.book_dir(book) / "g16"
    pack = root / "originals"
    local = (Action.READ, Action.RETAIN, Action.PARSE)

    def check(doc, action):
        require(doc == manifest and action in local, "wrong_edition")
        return manifest.evidence

    prepared = ingest(manifest, files, lambda owner: store(pack, owner, external=True), check)
    require(not prepared.gaps and len(prepared.sections) == 1, "incomplete_sample")
    (bounds,) = prepared.sections
    rules = tuple(Rule(a, bounds) for a in local) + tuple(
        Rule(a, bounds, receiver)
        for receiver in RECEIVERS.values()
        for a in (Action.ANNOTATE, Action.SEND, Action.RETAIN)
    )
    if edition in ("night", "night-pilot"):
        rules += tuple(Rule(action, bounds) for action in (Action.SEARCH, Action.EMBED))
        rules += tuple(Rule(Action.PROVIDER_RETENTION, bounds, r) for r in RECEIVERS.values())
    grant = Grant(
        book,
        1,
        prepared.version,
        config.subject,
        book,
        "summary",
        start,
        end,
        manifest.evidence,
        rules,
    )
    ledger = permissions(root / "rights")
    ledger.issue(grant)
    reader = Reader(LocalPackage(pack, (prepared.pin,)), ledger, config.subject, book, now)
    reading = reader.prepare(
        Use(config.subject, book, "summary", Action.PARSE), (Selection(grant, bounds),)
    )
    lines, _ = source(reading, prepared)
    limit, neighbor = (44, 0) if seam else (1200, 16)
    if edition == "night" and seam:
        limit, neighbor = 480, 32
    if edition == "night-pilot":
        limit = 180
    batches = tuple(partition(prepared, lines, limit=limit, neighbor=neighbor))
    return Sample(book, root, prepared, grant, reader, limit, neighbor, batches)
