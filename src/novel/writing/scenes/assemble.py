"""H16. Rebase scene evidence by verified coordinates, never by searching for the same words."""

from novel.core.material import Domain, Span
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.verify.extract import Aggregate, Located
from novel.verify.extract.materials import remaining
from novel.writing.draft.handoff import Candidate


def _scope(draft):
    src = draft.version.text.source
    check(
        src.domain is Domain.CANDIDATE
        and (src.local_id, src.revision, src.branch)
        == (draft.writer, draft.revision, draft.branch),
        "wrong_scene_source",
    )
    draft.version.text.verify(draft.text.encode())
    return src.owner_id, draft.branch, draft.chapter, draft.manifest["plan"]


def text_of(parts: tuple[Aggregate, ...]) -> str:
    check(parts, "empty_scenes")
    scope = _scope(parts[0].candidate)
    end = 0
    chunks = []
    writers = set()
    for part in parts:
        draft = part.candidate
        manifest = draft.manifest
        last = manifest.get("last_scene")
        number(last, end + 1)
        check(
            _scope(draft) == scope
            and draft.writer not in writers
            and manifest["scene"] == end + 1
            and draft.text.strip()
            and not remaining(draft, part.coverage),
            "wrong_scene_sequence",
        )
        end = last
        writers.add(draft.writer)
        if chunks:
            # CR at one end and LF at the other must not fuse two paragraphs.
            prev = chunks[-1][-1]
            if prev not in "\r\n" or prev == "\r" and draft.text.startswith("\n"):
                chunks.append("\n")
        chunks.append(draft.text)
    return "".join(chunks)


def _move(row, part, version, paragraphs, batches):
    def cite(q):
        old = part.candidate.version.verify(q)
        moved = version.cite(tuple(Span(s.paragraph + paragraphs, s.start, s.end) for s in q.spans))
        check(moved.quote == old, "changed_scene_quote")
        return moved

    def update(entries, proof):
        shifted = []
        for entry, q in zip(entries, proof, strict=True):
            check(
                entry.材料别号 == "本稿"
                and entry.段号 == q.spans[0].paragraph
                and entry.引句 == q.quote,
                "wrong_scene_quote",
            )
            shifted.append(entry.model_copy(update={"段号": entry.段号 + paragraphs}))
        return shifted

    batch, n = row.key
    check(0 < batch <= part.batches and n > 0, "unknown_batch")
    item = row.item
    edits = {"引句": update(item.引句, row.citations)}
    extra = getattr(getattr(item, "附项", None), "必要条件依据", ())
    if extra or row.requirements:
        refs = update(extra, row.requirements)
        edits["附项"] = item.附项.model_copy(update={"必要条件依据": refs})
    return Located(
        (batches + batch, n),
        item.model_copy(update=edits),
        tuple(map(cite, row.citations)),
        tuple(map(cite, row.requirements)),
        tuple(map(cite, row.mentions)),
    )


def rebase(parts: tuple[Aggregate, ...], candidate: Candidate) -> Aggregate:
    check(
        text_of(parts) == candidate.text
        and _scope(candidate) == _scope(parts[0].candidate)
        and candidate.manifest.get("segments") == [p.digest for p in parts]
        and candidate.writer == parts[-1].candidate.writer
        and candidate.revision == parts[-1].candidate.revision + 1
        and candidate.manifest["scene"] == 1
        and candidate.manifest["last_scene"] == parts[-1].candidate.manifest["last_scene"],
        "changed_assembly",
    )
    paragraphs = batches = 0
    coverage = []
    changes, doubts, unfinished = [], [], []
    for part in parts:
        number(part.batches, 1)
        coverage.extend(Span(s.paragraph + paragraphs, s.start, s.end) for s in part.coverage)
        # Leave even identical unfinished matters separate for N01 to reconcile.
        for dest, rows in (
            (changes, part.changes),
            (doubts, part.doubts),
            (unfinished, part.unfinished),
        ):
            for row in rows:
                dest.append(_move(row, part, candidate.version, paragraphs, batches))
        paragraphs += len(part.candidate.version.paragraphs)
        batches += part.batches
    check(not remaining(candidate, tuple(coverage)), "incomplete_assembly")
    digest = fingerprint([candidate.manifest, candidate.version.text.sha256])
    return Aggregate(
        candidate,
        tuple(coverage),
        tuple(changes),
        tuple(doubts),
        tuple(unfinished),
        digest,
        batches,
    )
