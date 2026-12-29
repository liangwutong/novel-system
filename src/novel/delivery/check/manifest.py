"""Rebuild the proposed edition from authoritative versions, never from the search index."""

import json
from dataclasses import asdict, dataclass, replace
from hashlib import sha256

from novel.book.intake import documents
from novel.core.length import count
from novel.core.material import Versions
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import opening, replay
from novel.planning import book, bounds, scale
from novel.planning.actions import length_rules
from novel.planning.book.protocol import coverage
from novel.prompts.compile.model import canonical
from novel.verify import titles
from novel.verify.extract import Located
from novel.workflow import graph


@dataclass(frozen=True, repr=False)
class Requirement:
    number: int
    kind: str
    quotes: tuple[str, ...]
    start: int
    stop: int
    preparation: tuple[int, ...]
    disclosure: str
    # Locations come from final events. They are leads for a separate reading.
    evidence: tuple[tuple[int, int, int, str], ...]


@dataclass(frozen=True, repr=False)
class Candidate:
    snapshot: Versions
    frames: tuple[replay.Frame, ...]
    manifest: str
    digest: str
    requirements: tuple[Requirement, ...]
    pages: dict[tuple[int, int], str]
    missing: tuple[int, ...]
    flags: tuple
    basis: str
    root: int
    changes: tuple[tuple[Located, ...], ...]
    guidance: str

    @property
    def presentation(self):
        return documents.presentation(json.loads(self.manifest))


def _changes(frames, events):
    """Give C08 the effective episodes, preserving the order and citations of the text."""
    rows = [[] for _ in frames]
    fields = {"主体": "主体", "知情者": "主体", "对象": "对象"}
    for e in sorted(events.values(), key=lambda x: (x.position, x.row.key)):
        row = e.row
        if e.memory > frames[e.chapter - 1].memory:
            # C08 assigns roles by spelling. A detached occurrence gets a local role
            # only for this comparison, without changing the cited text or the record.
            detached = {
                fields[p.role]: f"{p.name}（仅本处{len(rows[e.chapter - 1]) + 1}）"
                for p in e.parties
                if p.role in fields and p.entity is None
            }
            if detached:
                row = replace(row, item=row.item.model_copy(update=detached))
        rows[e.chapter - 1].append(row)
    return tuple(tuple(chapter) for chapter in rows)


def _commission(c, store, s, plan, frames):
    memory = opening.planning(c, s)
    records = {r.id: r for r in memory.records if r.state not in ("已替代", "待证")}
    rules = length_rules(memory)
    numbers = [n for n, r in records.items() if r.kind in ("要求", "禁令") and n not in rules]
    sources = {}
    proof = {n: opening.evidence(c, store, s, n, versions=sources) for n in (*numbers, *rules)}
    rows = coverage(plan.proposal, numbers, records, proof)
    from novel.memory.replay.projection import project

    projection = project(c, s, frames)
    check(not projection.disputes, "unresolved_final_conflict")
    events = {
        (e.chapter, e.event): e
        for e in (*projection.events, *projection.unresolved)
        if hasattr(e.row.item, "种类")
    }
    links = {}
    for n, ch, k in c.execute(
        """SELECT requirement,chapter,event_id FROM chapter_duty_events
        WHERE book_id=? ORDER BY requirement,chapter,event_id""",
        (s.book_id,),
    ):
        check((ch, k) in events and n in rows, "unknown_final_evidence")
        event = events[ch, k]
        if event.memory > frames[ch - 1].memory and any(
            p.entity is None and p.role in ("主体", "知情者", "交出方", "接收方")
            for p in event.parties
        ):
            continue  # Re-read the original text independently of an obsolete identity link.
        for q in event.row.citations:
            links.setdefault(n, []).append((ch, k, q.spans[0].paragraph, q.quote))
    requirements = []
    for n in numbers:
        land = rows[n]
        check(land.止章 <= len(frames), "unfinished_window")
        requirements.append(
            Requirement(
                n,
                records[n].kind,
                tuple(q.quote for q in proof[n]),
                land.起章,
                land.止章,
                tuple(land.准备章位),
                land.公开范围,
                tuple(links.get(n, ())),
            )
        )
    return requirements, rules, _changes(frames, events)


def read(c, store, snapshot):
    s, b = snapshot, snapshot.book_id
    check(s.last_chapter and s == graph.head(c, b), "not_current_book")
    frames = replay.frames(c, store, s)
    last = frames[-1]
    from novel.memory.correction.ledger import successor

    root = successor(c, s, last)
    task = graph.current(c, b, root)
    check(
        last.terminal and task["snapshot_id"] == s.snapshot_id and task["acceptance"] == "F05",
        "missing_terminal_lock",
    )
    origin = c.execute(
        """SELECT m.input_sha256,r.receipt_id,m.manifest FROM submissions m JOIN receipts r
        USING(book_id,operation,request_id) WHERE book_id=?""",
        (b,),
    ).fetchone()
    check(origin, "missing_origin")
    check(sha256(origin[2]).hexdigest() == origin[0], "changed_submission")
    submitted = json.loads(origin[2])
    display = documents.presentation(submitted)
    adopted = book.results(c, s)
    check(len(adopted.layout.volumes) == 1, "cross_volume_review_required")
    requirements, rules, changes = _commission(c, store, s, adopted, frames)
    layout = bounds.apply_lengths(adopted.layout, rules)
    check(len(layout.chapters) == len(frames) and layout.ends[-1] == len(frames), "incomplete_book")
    pages, headings, volumes, chapters, words = {}, [], [], [], []
    for f in frames:
        n = f.chapter
        if not volumes or n > volumes[-1]["end"]:
            i = len(volumes) + 1
            volumes.append(
                dict(number=i, start=n, end=layout.ends[i - 1], title=f.volume_title, words=0)
            )
            headings.append(f.request.payload["volume"])
        v = volumes[-1]
        check(f.volume == len(volumes) and v["title"] == f.volume_title, "wrong_volume")
        headings.append(f.request.payload["title"])
        raw = store.read(f.version.text)
        f.version.text.verify(raw)
        content = raw.decode("utf-8")
        for p in f.version.paragraphs:
            if p.start < p.end:
                pages[n, p.number] = content[p.start : p.end]
        size = count(content)
        words.append(size)
        v["words"] += size
        proof = f.request.payload["proof"]
        check(
            proof["counter"] == "正文1" and tuple(words) == proof["words"][:n],
            "wrong_chapter_count",
        )
        chapters.append(
            dict(
                number=n,
                volume=f.volume,
                title=f.title,
                words=size,
                sha256=f.version.text.sha256,
                bytes=len(raw),
                revision=f.version.text.source.revision,
                receipt=f.receipt,
                memory=f.memory,
            )
        )
    check([h.digest for h in titles.directory(c, b)] == headings, "wrong_directory")
    check(bounds.lengths(layout, locked=words).witness == tuple(words), "wrong_length")
    manifest = canonical(
        dict(
            book=b,
            snapshot=s.snapshot_id,
            commission=s.commission,
            origin=origin[0],
            intake=str(origin[1]),
            memory=s.memory,
            plan=adopted.digest,
            words=sum(words),
            counter="正文1",
            chapters=chapters,
            volumes=volumes,
            encoding="UTF-8",
            linebreak="LF",
            **({"presentation": display} if "presentation" in submitted else {}),
        )
    )
    digest = sha256(manifest.encode()).hexdigest()
    missing = tuple(r.number for r in requirements if r.kind != "禁令" and not r.evidence)
    flags = tuple(
        tuple(r)
        for r in c.execute(
            """SELECT chapter,source,item_no,receipt_id
       FROM chapter_review_items WHERE book_id=? ORDER BY chapter,source,item_no""",
            (b,),
        )
    )
    basis = fingerprint([digest, [asdict(r) for r in requirements], flags])
    return Candidate(
        s,
        frames,
        manifest,
        digest,
        tuple(requirements),
        pages,
        missing,
        flags,
        basis,
        root,
        changes,
        scale.guidance(
            scale.from_memory(submitted, adopted.graph.memory), stage="终局核验", layout=layout
        ),
    )
