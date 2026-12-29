"""Local TXT handoff to C02. Only read files cleared for local processing."""

import argparse
import codecs
import json
import os
import re
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from novel.core.rights import RightsError
from novel.core.rights.policy import encode, fingerprint, require
from novel.library.ingest import Chapter, Manifest, ingest

_HEADER = re.compile(
    r"第\s*([0-9０-９〇零一二两三四五六七八九十百千]+)\s*([卷章]|回(?=$|[\s：:、.．—-])).*"
)
_SUSPECT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd\ufeff\ue000-\uf8ff]")
_REVIEW = re.compile(
    r"https?://|www\.|请记住本站|本章未完|未完待续请|最新网址"
    r"|^(?:完本感言|完结感言|后记|序章|楔子|番外[零〇一二三四五六七八九十\d]*)(?:$|[\s：:、.．—-])",
    re.I,
)
_DIGITS = "零一二三四五六七八九"


def _number(raw):
    if raw.isdecimal():
        require(len(raw) <= 12, "review_number")
        return int(raw)
    raw = raw.replace("〇", "零").replace("两", "二")
    if not any(x in raw for x in "十百千"):
        require(len(raw) <= 12 and all(c in _DIGITS for c in raw), "review_number")
        return int("".join(str(_DIGITS.index(c)) for c in raw))
    match = re.fullmatch(
        r"(?:([一二三四五六七八九])千)?(?:零?([一二三四五六七八九])百)?(?:零?([一二三四五六七八九]?)十)?零?([一二三四五六七八九])?",
        raw,
    )
    require(match, "review_number")
    thousands, hundreds, tens, ones = match.groups()
    return sum(
        unit * _DIGITS.index(digit or "零")
        for unit, digit in zip(
            (1000, 100, 10, 1),
            (thousands, hundreds, "一" if tens == "" else tens, ones),
            strict=True,
        )
    )


def _pieces(raw, encoding, expected):
    require(encoding in ("utf-8", "gb18030"), "unsupported_encoding")
    signature = sha256(raw).hexdigest()
    volume = count = local = start = 0
    title = numbering = None
    pending = False
    marks = []
    seen = set()
    body = sha256()
    nonempty = False
    first_line = 1

    def finish(end):
        require(nonempty, f"empty_chapter:{count or 1}")
        require(body.digest() not in seen, f"duplicate_body:{count}")
        seen.add(body.digest())
        part = raw[start:end]
        chapter = Chapter(
            count or 1,
            f"txt:{signature}:{start}",
            sha256(part).hexdigest(),
            title,
            volume or None,
            encoding,
            tuple(marks),
        )
        return chapter, part

    for n, line in enumerate(re.finditer(rb"([^\r\n]*)(?:\r\n?|\n|$)", raw), 1):
        if line.start() == len(raw):
            break
        data = line[1]
        if encoding == "utf-8" and n == 1:
            data = data.removeprefix(codecs.BOM_UTF8)
        try:
            text = data.decode(encoding)
        except UnicodeError:
            raise RightsError(f"invalid_encoding:{n}") from None
        require(text.encode(encoding) == data, f"lossy_encoding:{n}")
        require(not _SUSPECT.search(text), f"suspect_text:{n}")
        text = text.strip()
        if not text:
            continue
        require(not _REVIEW.search(text), f"review_line:{n}")
        match = _HEADER.fullmatch(text)
        if not match:
            require(not pending, f"unassigned_prefix:{n}")
            nonempty = True
            body.update(text.encode())
            continue
        require(len(text) <= 150 and not _HEADER.search(text, match.end(2)), f"review_line:{n}")
        number = _number(match[1])
        if not pending:
            if count:
                yield finish(line.start())
                start, first_line = line.start(), n
                body, marks, nonempty = sha256(), [], False
            else:
                require(not nonempty, f"unassigned_prefix:{n}")
        marks = [(i, "heading") for i in range(1, n - first_line + 2)]
        if match[2] == "卷":
            require(
                not pending and (not count or volume) and number == volume + 1, f"volume_order:{n}"
            )
            volume, local, pending = number, 0, True
            continue
        if pending and count and not numbering:
            numbering = "local" if number == 1 else "global"
        count, local = count + 1, local + 1
        require(number == (local if numbering == "local" else count), f"chapter_order:{n}")
        title = " ".join(text.split())
        pending = False
    require(not pending, "empty_volume")
    require((count or 1) == expected or expected is None, "chapter_count")
    yield finish(len(raw))


def split_txt(raw, *, encoding="utf-8", expected=None):
    """Return a proposed directory, not a completeness assertion or a read grant."""
    return tuple(c for c, _ in _pieces(raw, encoding, expected))


def _edition(raw, total, encoding, source):
    chapters, files = zip(*_pieces(raw, encoding, total), strict=True)
    manifest = Manifest(total=total, chapters=chapters, **source)
    return manifest, {c.key: b for c, b in zip(chapters, files, strict=True)}


def ingest_txt(raw, *, total, store, check, encoding="utf-8", **source):
    """The custodian clears the whole supplied original before passing its bytes here."""
    manifest, files = _edition(raw, total, encoding, source)
    return ingest(manifest, files, store, check)


def synthetic_edition():
    """One fixed project-authored TXT. Never accept a user path or a substitute book."""
    path = Path(__file__).resolve().parents[1] / "tests/fixtures/C02/night_ferry.txt"
    raw = path.read_bytes()
    expected = "39306bc780eb3845cc3c49778951d56c1619a401211dc396d52c8049b85fe161"
    require(sha256(raw).hexdigest() == expected, "changed_fixture")
    return _edition(
        raw,
        4,
        "utf-8",
        dict(
            work_id="夜渡验票",
            source_id="C02-night-ferry",
            revision=1,
            group="夜渡验票",
            batch="C02-ferry-v1",
            holder="本项目自拟",
            author="本项目自拟",
            withdrawal="本机撤回",
            evidence=fingerprint(["C02", "synthetic", expected]),
            complete=True,
        ),
    )


def _reviewed_files(raw, signature, chapters, encoding):
    """Bind a separately reviewed C02 chapter map to this exact, unsplit delivery."""
    keys = []
    offsets = []
    for i, chapter in enumerate(chapters, 1):
        prefix, _, offset = chapter.key.rpartition(":")
        require(
            prefix == f"txt:{signature}"
            and chapter.number == i
            and chapter.encoding == encoding
            and offset.isdecimal()
            and len(offset) <= 19,
            "txt_position",
        )
        start = int(offset)
        require(
            start < len(raw)
            and (
                (not offsets and start == 0)
                or (offsets and start > offsets[-1] and raw[start - 1] in (10, 13))
            ),
            "txt_position",
        )
        keys.append(chapter.key)
        offsets.append(start)
    return {
        key: raw[left:right]
        for key, left, right in zip(keys, offsets, [*offsets[1:], len(raw)], strict=True)
    }


def prepare_first(
    raw, *, root, signature, volume_sizes, check, encoding="utf-8", reviewed=None, **source
):
    """Prepare an independently checked whole delivery without issuing a usage grant."""
    from novel.storage.material import LocalMaterialStore
    from ops.study_packages import check_edition

    require(sha256(raw).hexdigest() == signature, "source_changed")
    total = sum(volume_sizes)
    if reviewed is None:
        doc, files = _edition(raw, total, encoding, source)
    else:
        doc = Manifest(total=total, chapters=tuple(reviewed), **source)
        files = _reviewed_files(raw, signature, doc.chapters, encoding)
    check_edition(root, doc, len(volume_sizes))
    volumes = Counter(c.volume for c in doc.chapters)
    require(volumes == dict(enumerate(volume_sizes, 1)), "volume_sizes")
    prepared = ingest(
        doc, files, lambda owner: LocalMaterialStore(root / "pack", owner, external=True), check
    )
    require(not prepared.gaps and len(prepared.sections) == 1, "incomplete_study_work")
    check_edition(root, doc, len(volume_sizes), catalog=prepared.version)
    return prepared


def select_first(root, code, subject, items):
    """Install a new private selection of existing grants. Check local usability only."""
    from novel.storage.material import _guard
    from ops.study_packages import SELECTIONS, Pin, reviewed

    require(root.resolve(strict=True) == root and code in SELECTIONS)
    _guard(root.stat())
    pins = []
    for prepared, selection in items:
        grant = selection.grant
        require(
            grant.catalog == prepared.version and grant.evidence == prepared.manifest.evidence,
            "wrong_edition",
        )
        if code != "摘":
            require(grant.project == annotation_book(prepared), "annotation_scope")
        pins.append(asdict(Pin(prepared.pin, grant, selection.bounds)))
    path = root / SELECTIONS[code]
    data = encode(pins)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        try:
            stream.write(data)
            stream.flush()
            return reviewed(root, code, subject, local_only=True)
        except Exception:
            path.unlink(missing_ok=True)
            raise


def reopen_first(source, manifest, directory, *, check):
    """Reopen a reviewed local selection with the custodian's existing C02 pins."""
    from novel.core.rights import Action, Use, authorize
    from novel.library.ingest import reopen
    from novel.library.rights import Edition
    from novel.storage.material import LocalMaterialStore
    from ops.study_packages import check_edition

    reader = source.reader
    grant = source.selection.grant
    bounds = source.selection.bounds
    require(
        grant.catalog == directory.sha256 and grant.evidence == manifest.evidence, "wrong_edition"
    )
    reader.authority.require_active((grant,))
    for mode in (Action.RETAIN, Action.PARSE):
        authorize(grant, Use(reader.subject, reader.project, "summary", mode), bounds, reader.now())
    catalog = reader.package.directory(grant.catalog)
    require(
        (catalog.work_id, catalog.source_id, catalog.revision)
        == (manifest.work_id, manifest.source_id, manifest.revision),
        "study_edition",
    )
    check_edition(
        reader.package.root.parent, manifest, catalog.lines[-1].volume, catalog=grant.catalog
    )
    edition = Edition(manifest.batch, manifest.group, manifest.holder, manifest.withdrawal, catalog)
    prepared = reopen(
        manifest,
        edition,
        directory,
        lambda owner: LocalMaterialStore(reader.package.root, owner, external=True),
        check,
    )
    require(prepared.sections == (bounds,) and not prepared.gaps, "incomplete_study_work")
    reader.authority.require_active((grant,))
    return prepared


def annotation_book(prepared):
    """Keep the same opaque workspace after closing and reopening an edition."""
    if prepared.chapter_range:
        return (
            "annotation_"
            + fingerprint(["study-span-v1", prepared.version, prepared.chapter_range])[:32]
        )
    return "annotation_" + fingerprint(["study-txt-v1", prepared.version])[:32]


def annotation_batches(item, prepared, *, limit=1200, neighbor=16):
    """Partition a pinned edition or chapter range without contacting a model."""
    from novel.core.rights import Action, Selection, Use
    from novel.library.scenes.windows import partition, source

    reader = item.reader
    selection = item.selection
    require(
        selection.grant.catalog == prepared.version
        and reader.project == annotation_book(prepared)
        and selection.grant.evidence == prepared.manifest.evidence,
        "wrong_edition",
    )
    require(not prepared.gaps and len(prepared.sections) == 1, "incomplete_study_work")
    (bounds,) = prepared.sections
    require(selection.bounds.covers(bounds), "outside_selection")
    selection = Selection(selection.grant, bounds)
    use = Use(reader.subject, reader.project, "summary", Action.PARSE)
    lines, _ = source(reader.prepare(use, (selection,)), prepared)
    return tuple(partition(prepared, lines, limit=limit, neighbor=neighbor))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--expected", type=int)
    parser.add_argument("--encoding", choices=("utf-8", "gb18030"), default="utf-8")
    args = parser.parse_args(argv)
    try:
        raw = args.path.read_bytes()
        chapters = split_txt(raw, expected=args.expected, encoding=args.encoding)
    except RightsError as exc:
        parser.exit(1, f"{exc}\n")
    except OSError:
        parser.exit(1, "source_unavailable\n")
    print(
        json.dumps(
            dict(
                sha256=sha256(raw).hexdigest(),
                bytes=len(raw),
                encoding=args.encoding,
                volumes=chapters[-1].volume,
                chapters=len(chapters),
                volume_sizes=list(Counter(c.volume for c in chapters).values())
                if chapters[-1].volume
                else [],
                headed=bool(chapters[0].title),
                count_checked=args.expected is not None,
            )
        )
    )


if __name__ == "__main__":
    main()
