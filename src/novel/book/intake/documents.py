"""Capture local files, resuming a damaged submission before reserving a book."""

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from novel.book import SERIAL_FORMS
from novel.book.viewpoint import parse as parse_viewpoint
from novel.core.material import Domain, Kind, Source, Stored
from novel.storage.material import LocalMaterialStore

from .formats import Document, InputError, decode

_HEADINGS = {"volume_titles": True, "chapter_titles": True}


def presentation(manifest):
    """A missing policy preserves the original two headings. Explicit policies are all-or-nothing."""
    values = manifest.get("presentation", _HEADINGS)
    if (
        type(values) is not dict
        or values.keys() != _HEADINGS.keys()
        or any(type(v) is not bool for v in values.values())
    ):
        raise InputError("invalid_presentation")
    return dict(values)


def title_rules(manifest):
    """Only explicit requests can replace ordinal headings. Keep the original field choices."""
    rules = manifest.get("title_rules", {})
    if type(rules) is not dict or rules.keys() - {"volume", "chapter"}:
        raise InputError("invalid_title_rules")
    display = presentation(manifest)
    fields = {"mode", "given", "fallback", "request", "basis", "images", "banned"}
    for kind, rule in rules.items():
        if type(rule) is not dict or rule.keys() - fields:
            raise InputError("invalid_title_rules")
        mode = rule.get("mode", "序号")
        given = rule.get("given", {})
        if (
            mode not in ("序号", "拟题")
            or type(rule.get("fallback", False)) is not bool
            or type(given) is not dict
            or any(type(k) is not str or not re.fullmatch("[1-9][0-9]*", k) for k in given)
            or (not display[kind + "_titles"] and (mode == "拟题" or given))
        ):
            raise InputError("invalid_title_rules")
        texts = [*given.values(), *(rule[k] for k in ("request", "basis") if k in rule)]
        for field_name in ("images", "banned"):
            entries = rule.get(field_name, [])
            if type(entries) is not list:
                raise InputError("invalid_title_rules")
            texts.extend(entries)
        if any(
            type(s) is not str or not s.strip() or re.search(r"[\0\ud800-\udfff]", s) for s in texts
        ):
            raise InputError("invalid_title_rules")
    return rules


def _options(form, headings, rules):
    if form is not None and form not in ("短篇", "中篇", *SERIAL_FORMS):
        raise InputError("invalid_extent")
    values = {"form": form}
    if headings is not None:
        values["presentation"] = presentation({"presentation": headings})
    if rules is not None:
        checked = title_rules({**values, "title_rules": rules})
        if checked:
            values["title_rules"] = checked
    return {k: v for k, v in values.items() if v is not None}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class Submission:
    subject: str
    output: Path = field(repr=False)
    target_chars: int | None
    files: tuple[Document, ...] = field(repr=False)
    chapters: int | None = None
    viewpoint: str | None = field(default=None, repr=False)
    target_origin: str = "submit"
    form: str | None = None
    presentation: dict | None = field(default=None, hash=False)
    title_rules: dict | None = field(default=None, hash=False, repr=False)
    manifest: bytes = field(init=False, repr=False)

    def __post_init__(self):
        records = [
            {
                "local_id": i,
                "revision": 1,
                "role": "outline" if i == 1 else "attachment",
                "name": doc.name,
                "extractor": doc.extractor,
                "original_sha256": _digest(doc.original),
                "text_sha256": _digest(doc.text),
            }
            for i, doc in enumerate(self.files, 1)
        ]
        metadata = {
            "schema": 1,
            "subject": self.subject,
            "target_chars": self.target_chars,
            "chapters": self.chapters,
            "viewpoint": self.viewpoint,
            "choices": {
                key: self.target_origin if key == "target_chars" else "submit"
                for key, value in (
                    ("target_chars", self.target_chars),
                    ("chapters", self.chapters),
                    ("viewpoint", self.viewpoint),
                )
                if value is not None
            },
            "output": str(self.output),
            "scope": "local",
            "files": records,
        }
        extra = _options(self.form, self.presentation, self.title_rules)
        metadata.update(extra)
        metadata["choices"].update({k: "submit" for k in extra})
        data = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        object.__setattr__(self, "manifest", data.encode())

    @property
    def fingerprint(self) -> str:
        return _digest(self.manifest)

    def store(self, store: LocalMaterialStore) -> tuple[tuple[Stored, Stored], ...]:
        """Publish the captured bytes only. The caller registers them transactionally."""
        pairs = []
        for i, doc in enumerate(self.files, 1):
            source = Source(Domain.COMMISSION, store.owner_id, i, 1)
            pairs.append(
                (
                    store.put(source, Kind.ORIGINAL, doc.original),
                    store.put(source, Kind.TEXT, doc.text),
                )
            )
        return tuple(pairs)


def _capture(path: Path, name: str, index: int | None):
    """One reread on a transient read, parse or replacement failure."""
    error = InputError("input_unavailable", index)
    for _ in range(2):
        try:
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                break
            data = path.read_bytes()
            after = path.lstat()
            if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
                continue
            return decode(name, data, index)
        except InputError as exc:
            error = exc
        except UnicodeError:
            error = InputError("invalid_text", index)
        except OSError:
            continue
    raise error


def _attachment(root: Path, name: object, index: int):
    if not isinstance(name, str) or not name.strip() or "\0" in name:
        raise InputError("invalid_attachment_path", index)
    rel = Path(name)
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        raise InputError("invalid_attachment_path", index)
    parent = (root / rel.parent).resolve()
    if not parent.is_relative_to(root):
        raise InputError("invalid_attachment_path", index)
    return parent / rel.name, rel.as_posix()


@contextmanager
def _locked(staging):
    staging.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(staging.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def clear_pending(staging: Path):
    """The caller confirms the catalog receipt before dropping a pending copy."""
    if staging.exists():
        with _locked(staging):
            staging.unlink(missing_ok=True)


def _pending(staging, identity, paths, files, errors):
    # One local private archive per (subject,request). It exists only during
    # incomplete intake. Failed slots are intentionally not pinned until readable.
    with _locked(staging):
        if staging.is_symlink():
            raise InputError("pending_unavailable")
        restored = 0
        if staging.exists():
            with ZipFile(staging) as archive:
                members = archive.namelist()
                if not members or members[0] != "identity" or len(set(members)) != len(members):
                    raise InputError("pending_unavailable")
                restored = len(members) - 1
                if archive.read("identity") != identity:
                    raise InputError("changed_submission")
                for member in members[1:]:
                    if (
                        not member.isdecimal()
                        or len(member) > len(str(len(paths)))
                        or not 1 <= int(member) <= len(paths)
                    ):
                        raise InputError("pending_unavailable")
                    i = int(member)
                    data = archive.read(member)
                    if i in files:
                        if files[i].original != data:
                            raise InputError("changed_submission", i)
                    else:
                        path, name = paths[i - 1]
                        if path.exists() or path.is_symlink():
                            raise InputError("changed_submission", i)
                        files[i] = decode(name, data, i)
                        del errors[i]
        if errors and len(files) > restored:
            temp = tempfile.NamedTemporaryFile(dir=staging.parent, delete=False)
            try:
                with temp:
                    with ZipFile(temp, "w") as archive:
                        archive.writestr("identity", identity)
                        for i, doc in files.items():
                            archive.writestr(str(i), doc.original)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp.name, staging)
            finally:
                Path(temp.name).unlink(missing_ok=True)


def read_submission(
    outline: Path,
    attachments: Path,
    output: Path,
    *,
    target_chars: int | None,
    subject: str,
    chapters: int | None = None,
    viewpoint: str | None = None,
    staging: Path | None = None,
    target_origin: str = "submit",
    form: str | None = None,
    presentation: dict | None = None,
    title_rules: dict | None = None,
) -> Submission:
    """Read an ordered array of relative names. No foreign scope or delivery rights."""
    if (
        target_origin not in ("submit", "config")
        or not isinstance(subject, str)
        or not subject.strip()
        or any(
            value is not None and (type(value) is not int or value < 1)
            for value in (target_chars, chapters)
        )
        or (viewpoint is not None and (type(viewpoint) is not str or not viewpoint.strip()))
    ):
        raise InputError("invalid_submission")
    try:
        parse_viewpoint(viewpoint)
    except ValueError:
        raise InputError("unclear_viewpoint") from None
    extra = _options(form, presentation, title_rules)
    raw = _capture(attachments, "list.json", None).text
    try:
        names = json.loads(raw)
    except (ValueError, RecursionError):
        names = None
    if not isinstance(names, list):
        raise InputError("invalid_attachments")
    reason = "invalid_input_path"
    try:
        root = attachments.parent.resolve()
        paths = [(outline, outline.name)]
        paths.extend(_attachment(root, name, i) for i, name in enumerate(names, 2))
        files, errors = {}, {}
        for i, (path, name) in enumerate(paths, 1):
            try:
                files[i] = _capture(path, name, i)
            except InputError as e:
                errors[i] = e
        if staging is not None and (errors or staging.exists()):
            key = [
                subject,
                str(output.absolute()),
                target_chars,
                target_origin if target_chars is not None else None,
                chapters,
                viewpoint,
                [n for _, n in paths],
            ]
            if extra:
                key.append(json.dumps(extra, sort_keys=True))
            _pending(staging, _digest(json.dumps(key).encode()).encode(), paths, files, errors)
        if errors:
            raise next(iter(errors.values()))
        ordered = tuple(files[i] for i in range(1, len(paths) + 1))
        return Submission(
            subject,
            output.absolute(),
            target_chars,
            ordered,
            chapters,
            viewpoint,
            target_origin,
            **extra,
        )
    except BadZipFile:
        reason = "pending_unavailable"
    except (OSError, RuntimeError, UnicodeError):
        pass
    raise InputError(reason)
