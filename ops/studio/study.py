"""Local reading desk for explicitly imported books. No external model or search service."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from ops import study_windows as windows

_MAX = 32 << 20
_ID = r"p[0-9a-f]{64}"
_HIT = re.compile(rf"({_ID})-(\d{{1,8}})-(\d{{1,8}})-(\d{{1,8}})-([0-9a-f]{{24}})")
_UNAVAILABLE = "书目缺失或版本发生变化，请核对本机原件。"
_HEAD = re.compile(
    r"^(?:第\s*[０-９0-9零〇一二两三四五六七八九十百千万]+\s*[章回节篇]"
    r"|(?:楔子|序章|序言|尾声|后记|番外|终章)(?:$|[\s:：、\d一二三四五六七八九十])"
    r"|chapter\s+\d+\b)",
    re.I,
)
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffd]")


def _check(ok):
    if not ok:
        raise ValueError(_UNAVAILABLE)


def _stamp(path):
    """Check all current dependencies on each use. A replacement invalidates the cache."""
    info = path.lstat()
    _check(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.geteuid()
        and not info.st_mode & 0o022
        and path.resolve(strict=True) == path
        and 0 < info.st_size <= _MAX + 2048
    )
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _contents(path):
    before = _stamp(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        raw = stream.read(_MAX + 2049)
    _check(_stamp(path) == before and len(raw) == before[2])
    return raw


def _personal_parts(text):
    """The personal shelf is a reader, not a C02 completeness certification."""
    lines, heading = [], ""
    for line in text.splitlines(keepends=True):
        label = line.strip()
        if len(label) < 151 and _HEAD.match(label):
            if any(x.strip() for x in lines):
                yield heading or "篇首", lines
            lines, heading = [], label
        else:
            # Use offsets even for multi-MiB one-line files. Avoid quadratic suffix copies.
            start = 0
            while len(line) - start > 1000:
                stop = max(line.rfind(c, start + 300, start + 850) for c in "。！？…；.!?") + 1
                stop = stop or start + 800
                lines.append(line[start:stop])
                start = stop
            lines.append(line[start:])
    if any(x.strip() for x in lines):
        yield heading or "全文", lines


@dataclass(repr=False)
class _Chapter:
    chapter: int
    heading: str
    offset: int
    lines: list[str]

    def __post_init__(self):
        self.left = next(i for i, line in enumerate(self.lines) if line.strip())
        self.right = next(i for i in range(len(self.lines) - 1, -1, -1) if self.lines[i].strip())
        self.body = windows._excerpt(self.lines, self.left, self.right)

    @cached_property
    def passages(self):
        # C02's overlapping windows keep paragraph and chapter boundaries.
        coords = SimpleNamespace(lines=[self] * len(self.lines))
        return [(a, b) for _, a, b in windows._passages(coords, 1, self.lines)]


class _Book:
    def __init__(self, identity, title, author, parts):
        _check(re.fullmatch(_ID, identity))
        self.id = identity
        self.title = title
        self.chapters = []
        self.lines = []
        chars = 0
        for n, (heading, lines) in enumerate(parts, 1):
            section = _Chapter(n, heading, len(self.lines) + 1, lines)
            self.chapters.append(section)
            self.lines.extend(lines)
            # Count non-space characters without allocating one giant list of tokens.
            chars += sum(len(word) for line in lines for word in line.split())
        _check(self.chapters and chars)
        self.info = dict(
            id=identity,
            title=title,
            author=author,
            chapters=len(self.chapters),
            chars=chars,
            source="personal",
            local_only=True,
        )

    def bounds(self, chapter, span):
        n = chapter.chapter
        start = self.chapters[max(0, n - 2)] if span == "sequence" else chapter
        end = self.chapters[min(len(self.chapters) - 1, n)] if span == "sequence" else chapter
        return start.offset + start.left, end.offset + end.right

    def extract(self, first, last):
        return windows._excerpt(self.lines, first - 1, last - 1)

    def hit(self, chapter, first, last, matches, reason):
        text = self.extract(first, last)
        digest = sha256(text.encode()).hexdigest()
        location = f"{self.id}-{chapter.chapter}-{first}-{last}-{digest[:24]}"
        preview = text.strip()
        if len(preview) > 165:
            index = next((preview.find(w) for w in matches if w in preview), 0)
            start = max(0, min(index - 45, len(preview) - 165))
            end = start + 165
            preview = (
                ("…" if start else "") + preview[start:end] + ("…" if end < len(preview) else "")
            )
        return dict(
            id=location,
            book_id=self.id,
            title=self.title,
            chapter=chapter.chapter,
            heading=chapter.heading,
            first=first,
            last=last,
            chars=len(text),
            sha256=digest,
            preview=preview,
            matches=matches[:8],
            reason=reason,
            local_only=True,
        )


def _labels(title, author):
    return all(
        isinstance(v, str)
        and len(v) <= 100
        and not _BAD.search(v)
        and not any(c in v for c in "\n\r\\/")
        for v in (title, author)
    ) and bool(title.strip())


def _personal(path):
    header, _, body = _contents(path).partition(b"\n")
    values = json.loads(header)
    _check(isinstance(values, list) and len(values) == 2)
    title, author = values
    _check(_labels(title, author) and path.stem == "p" + sha256(body).hexdigest())
    return _Book(path.stem, title, author, _personal_parts(body.decode("utf-8")))


def _terms(query):
    words = re.findall(r"[\w]+", query)
    bits = (
        word[i : i + 2]
        for word in words
        if len(word) > 3 and not word.isascii()
        for i in range(len(word) - 1)
    )
    return list(dict.fromkeys([*words, *bits]))[:30]


def _lexical(book, query, topic):
    """Find the best contiguous passage in each chapter."""
    need = windows.NEEDS.get(topic)
    primary = [topic, *need.situation.split()] if need else _terms(query)
    detail = need.detail.split() if need else []
    for chapter in book.chapters:
        heading = any(t in chapter.heading for t in primary if t == query or len(t) > 2)
        terms = [w for w in primary if w in chapter.body]
        if not heading and not terms:
            continue
        best = None
        for left, right in chapter.passages:
            sample = windows._excerpt(chapter.lines, left, right)
            a = [w for w in terms if w in sample]
            b = [w for w in detail if w in sample]
            if not a and not (heading and left == chapter.left):
                continue
            if need and not b and topic not in a and not heading:
                continue
            rank = (
                int(heading) * 10 + int(query in sample) * 10 + min(len(a), 6) * 2 + min(len(b), 4),
                min(sample.count("“"), 3),
                sum(len(w) for w in a),
            )
            if not best or rank > best[0]:
                best = (rank, left, right, a + b)
        if best:
            rank, left, right, matches = best
            reason = "命中章名" if heading else ("情境与细节匹配" if need else "正文关键词")
            yield (
                rank,
                book,
                chapter,
                chapter.offset + left,
                chapter.offset + right,
                matches,
                reason,
            )


class StudyLibrary:
    """One instance per process. Returned quotations are only for private viewing."""

    def __init__(self, project_root, private_dir):
        self.private = Path(private_dir).resolve() / "study"
        self._cache = {}
        self._lock = threading.RLock()

    def _books(self):
        books, warnings = {}, []
        sources = []
        if self.private.exists():
            _check(
                self.private.resolve() == self.private
                and self.private.is_dir()
                and not self.private.stat().st_mode & 0o077
            )
            sources.extend(
                file for file in sorted(self.private.glob("p*.txt")) if re.fullmatch(_ID, file.stem)
            )
        active = set()
        for key in sources:
            try:
                stamp = _stamp(key)
                if key not in self._cache or self._cache[key][0] != stamp:
                    book = _personal(key)
                    _check(stamp == _stamp(key))
                    self._cache[key] = (stamp, book)
                book = self._cache[key][1]
                books[book.id] = book
                active.add(key)
            except (
                AttributeError,
                ValueError,
                OSError,
                TypeError,
                KeyError,
                IndexError,
                StopIteration,
                RuntimeError,
            ):
                warnings.append("有书目未通过本机版本核对，已跳过。")
        for key in self._cache.keys() - active:
            del self._cache[key]
        return books, warnings

    def catalog(self):
        with self._lock:
            books, warnings = self._books()
            return dict(
                books=[dict(b.info) for b in books.values()],
                topics=[dict(id=k, question=n.question) for k, n in windows.NEEDS.items()],
                warnings=warnings,
            )

    def import_txt(self, title, text, author="", *, encoding="utf-8"):
        if not _labels(title, author):
            raise ValueError("请填写书名，书名和作者各限 100 字，不含路径及换行。")
        if (
            not isinstance(text, (str, bytes))
            or len(text) > _MAX
            or encoding not in ("utf-8", "gb18030")
        ):
            raise ValueError("请选择不超过 32 MiB 的 TXT 文件。")
        if isinstance(text, bytes):
            try:
                text = text.decode(encoding)
            except UnicodeError:
                raise ValueError("文本编码不匹配，请转换为 UTF-8 后再导入。") from None
        text = text.removeprefix("\ufeff")
        if (
            not text.strip()
            or _BAD.search(text)
            or sum(text.count(c) for c in "\n\r\x85\u2028\u2029") > 1_000_000
        ):
            raise ValueError("请选择非空的纯文本，检查文件格式、编码或行数。")
        raw = text.encode()
        if len(raw) > _MAX:
            raise ValueError("UTF-8 文本不能超过 32 MiB。")
        name = "p" + sha256(raw).hexdigest()
        title, author = title.strip(), author.strip()
        with self._lock:
            parts = sum(1 for _ in _personal_parts(text))
            if not parts:
                raise ValueError("未找到章节正文。")
            if parts > 50000:
                raise ValueError("章节过多，请检查拆章格式。")
            self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check(
                self.private.resolve() == self.private and not self.private.stat().st_mode & 0o077
            )
            path = self.private / (name + ".txt")
            if not path.exists():
                with tempfile.NamedTemporaryFile(dir=self.private, delete_on_close=False) as tmp:
                    tmp.write(
                        json.dumps([title, author], ensure_ascii=False).encode() + b"\n" + raw
                    )
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, path)
            try:
                stamp = _stamp(path)
                book = _personal(path)
                _check(stamp == _stamp(path))
            except (OSError, ValueError, TypeError, RuntimeError):
                raise ValueError("导入文件未通过本机版本核对，请检查个人书目。") from None
            self._cache[path] = (stamp, book)
            return dict(book.info)

    def search(self, query, book_ids=None, limit=8):
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 240 or _BAD.search(query):
            raise ValueError("请输入 1 至 240 字的检索问题。")
        if type(limit) is not int or not 1 <= limit <= 40:
            raise ValueError("每次可取 1 至 40 个片段。")
        query = query.strip()
        topic = next((k for k, n in windows.NEEDS.items() if query in (k, n.question)), None)
        with self._lock:
            books, warnings = self._books()
            if book_ids is not None:
                if not isinstance(book_ids, (list, tuple)) or not all(
                    isinstance(i, str) and i in books for i in book_ids
                ):
                    raise ValueError(_UNAVAILABLE)
                books = {i: books[i] for i in book_ids}
            rows = [r for b in books.values() for r in _lexical(b, query, topic)]
            rows.sort(key=lambda r: r[0], reverse=True)
            hits = [
                book.hit(chapter, left, right, matches, reason)
                for _, book, chapter, left, right, matches, reason in rows[:limit]
            ]
            return dict(query=query, mode="本机全文检索", hits=hits, warnings=warnings)

    def read(self, hit_id, span="passage"):
        match = _HIT.fullmatch(hit_id) if isinstance(hit_id, str) else None
        if not match or span not in ("passage", "chapter", "sequence"):
            raise ValueError("无效的片段位置或回读范围。")
        book_id, number, left, right, digest = match.groups()
        n, first, last = int(number), int(left), int(right)
        with self._lock:
            books, warnings = self._books()
            book = books.get(book_id)
            _check(book and 1 <= n <= len(book.chapters))
            chapter = book.chapters[n - 1]
            start, end = book.bounds(chapter, "chapter")
            _check(start <= first <= last <= end)
            _check(sha256(book.extract(first, last).encode()).hexdigest()[:24] == digest)
            if span != "passage":
                first, last = book.bounds(chapter, span)
            row = book.hit(chapter, first, last, [], "本机原段回读")
            row.update(
                id=hit_id,
                text=book.extract(first, last),
                span=span,
                warnings=warnings,
            )
            return row
