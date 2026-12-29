"""H01. Exact relations and full-text recovery from an authorised prefix of the locked book."""

import sqlite3
from collections import defaultdict
from dataclasses import asdict, replace
from threading import RLock

from novel.core.material import Domain, MaterialError, Source, Status
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory.opening import planning
from novel.storage.sqlite import StorageError
from novel.storage.sqlite.sources import load
from novel.workflow import graph

from . import rank as ranking
from .model import Alias, Hit, Note, Query, Result, View, Visible

__all__ = ["Search", "Alias", "Visible", "View", "Query", "Note", "Hit", "Result"]

_PLANNING = {"P01", "P03", "P05", "P07"}


def _key(view, query):
    return fingerprint(
        [
            asdict(view.snapshot),
            view.task,
            view.role,
            view.cutoff,
            view.viewpoint,
            view.address,
            view.day,
            None
            if view.allowed is None
            else [
                asdict(item)
                for (ch, _), item in _limits(view).items()
                if query.first <= ch <= (view.cutoff if query.last is None else query.last)
            ],
            query.first,
            query.last,
        ]
    )


def _scope(c, book, task_id, authorize, waiting=False):
    task = graph.current(c, book, task_id)
    if not (
        task["state"] in {"ready", "running"} or waiting and task["state"] == "waiting"
    ) or not graph.valid(c, task):
        return None
    v = authorize(c, task)
    if (
        not v
        or v.task != task_id
        or v.role != task["acceptance"]
        or v.snapshot != graph.head(c, book)
        or task["snapshot_id"] != v.snapshot.snapshot_id
        or not 0 <= v.cutoff <= v.snapshot.last_chapter
    ):
        return None
    if task["kind"] == "specialty" and task["acceptance"] == "W02":
        # A registered proof can use its planning parent's exact view, never a wider one.
        p = graph.current(c, book, task["parent"])
        if (
            p["acceptance"] not in _PLANNING
            or not c.execute(
                "SELECT 1 FROM split_items WHERE book_id=? AND task_id=?", (book, task_id)
            ).fetchone()
        ):
            return None
        parent = _scope(c, book, p["task_id"], authorize, waiting=True)
        if not parent or replace(v, task=parent.task, role=parent.role) != parent:
            return None
        return replace(parent, task=task_id)
    if v.allowed is None and (v.role not in _PLANNING or v.day is not None):
        return None
    if v.role not in _PLANNING and (v.day is None or v.viewpoint is None):
        return None
    return v


def _limits(v):
    if v.allowed is None:
        return None
    allowed = {}
    for item in v.allowed:
        if v.day is not None and (item.day is None or item.day > v.day):
            continue
        if v.role not in _PLANNING and (item.learned is None or item.learned > v.day):
            continue
        check(item.position not in allowed, "ambiguous_slice")
        allowed[item.position] = item
    return allowed


def _version(c, book, store, chapter):
    row = c.execute(
        "SELECT local_id,revision FROM chapters WHERE book_id=? AND chapter_no=?", (book, chapter)
    ).fetchone()
    check(row, "missing_locked_chapter")
    return load(c, store, Source(Domain.FINAL, book, *row), final_evidence=True)


def _collect(c, view, store, first, last, selected=None):
    allowed = _limits(view)
    result = {}
    chapters = (
        range(first, last + 1)
        if allowed is None
        else sorted({ch for ch, _ in allowed if first <= ch <= last})
    )
    if selected is not None:
        chapters = sorted({p[0] for p in selected})
    for ch in chapters:
        doc = _version(c, view.snapshot.book_id, store, ch)
        for line in doc.paragraphs:
            p = (ch, line.number)
            if selected is not None and p not in selected:
                continue
            start, end = 0, line.end - line.start
            if allowed is not None:
                if p not in allowed:
                    continue
                part = allowed[p]
                start = part.start
                if part.stop is not None:
                    end = part.stop
                check(0 <= start < end <= line.end - line.start, "bad_slice")
            if end > start:
                quote = doc.excerpt(p[1], start, p[1], end)
                if quote.quote.strip():
                    result[p] = quote
    if allowed is not None:
        check(
            all(
                p in result
                for p in allowed
                if first <= p[0] <= last and (selected is None or p in selected)
            ),
            "unavailable_slice",
        )
    return result


def _material(c, v, store, query, last):
    allowed = _limits(v)

    def visible(p):
        return query.first <= p[0] <= last and (allowed is None or p in allowed)

    notes = [
        n
        for n in v.notes
        if visible(n.position)
        and n.recorded <= v.cutoff
        and n.revision <= v.snapshot.memory
        and (v.day is None or n.day is not None and n.day <= v.day)
    ]
    if query.holder or query.cause:
        selected = {p for path in ranking.exact(notes, query).values() for p in path if visible(p)}
        if query.cause and visible(query.cause):
            selected.add(query.cause)
        docs = _collect(c, v, store, query.first, last, selected)
        check(selected == docs.keys(), "missing_evidence")
        return docs, notes, ()
    corpus = _collect(c, v, store, query.first, last)
    notes = [n for n in notes if n.position in corpus]
    aliases = [
        a for a in v.aliases if a.recorded <= last and (a.until is None or a.until >= query.first)
    ]
    if v.allowed is None and v.snapshot.memory and corpus:
        plan = planning(c, v.snapshot)
        for r in plan.records:
            if (
                r.subject
                and r.state == "已核"
                and r.name.isalnum()
                and (r.chapter is None or r.chapter <= last)
            ):
                aliases.append(Alias(r.subject, r.name, r.chapter or 0))
    if query.people:
        # The witness may be named in the preceding paragraph of the same scene.
        participants = defaultdict(set)
        by_scene = defaultdict(set)
        for n in notes:
            people = {*n.people, n.actor, n.target} - {None}
            participants[n.position].update(people)
            if n.scene is not None:
                by_scene[n.scene].update(people)
        for n in notes:
            if n.scene is not None:
                participants[n.position].update(by_scene[n.scene])
        requested = set(query.people)
        corpus = {
            p: q
            for p, q in corpus.items()
            if not participants.get(p) or requested <= participants[p]
        }
        notes = [
            replace(n, people=tuple(sorted(participants[n.position])))
            for n in notes
            if n.position in corpus
        ]
    return corpus, notes, aliases


class Search:
    def __init__(self, db, store, authority, encoder=None):
        self.db = db
        self.book = db.identity.book_id
        self.store = store
        self.authority = authority
        self.encoder = encoder
        self._lock = RLock()
        self._cache = {}
        self._key = None
        self._material = None

    def close(self):
        with self._lock:
            if self._cache:
                ranking.clear_cache(self._cache)
            self._key = self._material = None

    def view(self, c, task, *, waiting=False):
        return _scope(c, self.book, task, self.authority, waiting)

    def reopen(self, c, view, position):
        """Recover one previously selected span, including during a waiting-parent decision."""
        check(view and self.view(c, view.task, waiting=True) == view, "changed_permission")
        ch, p = position
        check(1 <= ch <= view.cutoff and p >= 1, "outside_scope")
        docs = _collect(c, view, self.store, ch, ch, {position})
        check(position in docs, "outside_scope")
        return docs[position]

    def cover(self, task, chapter, first, last):
        """A single hard-evidence interval is complete only when every original paragraph is visible."""
        check(1 <= first <= last, "invalid_window")

        def read(c):
            v = self.view(c, task)
            check(v and 1 <= chapter <= v.cutoff, "outside_scope")
            doc = _version(c, self.book, self.store, chapter)
            check(last <= len(doc.paragraphs), "missing_coverage")
            allowed = _limits(v)
            scope = _key(v, Query("全段", first=chapter, last=chapter))
            rows = []
            for line in doc.paragraphs[first - 1 : last]:
                p = (chapter, line.number)
                size = line.end - line.start
                if allowed is not None:
                    check(
                        p in allowed and allowed[p].start == 0 and allowed[p].stop in (None, size),
                        "missing_coverage",
                    )
                if size:
                    rows.append(
                        Hit(
                            p,
                            doc.excerpt(p[1], 0, p[1], size),
                            ("coverage",),
                            0.0,
                            scope,
                            chapter,
                            chapter,
                        )
                    )
            check(len(rows) == last - first + 1, "missing_coverage")
            return v, tuple(rows)

        original, rows = self.db.read(read)
        check(self.db.read(lambda c: self.view(c, task)) == original, "changed_permission")
        return rows

    def ask(self, task, query: Query) -> Result:
        # The retained corpus and FTS connection belong to one visible task view at a time.
        with self._lock:
            return self._ask(task, query)

    def _ask(self, task, query):
        check(
            query.text.strip()
            and query.depth in (1, 2)
            and (not query.holder or query.object_id)
            and not (query.holder and query.cause),
            "invalid_question",
        )

        def read(c):
            v = self.view(c, task)
            if not v:
                return None
            last = v.cutoff if query.last is None else query.last
            if (
                not 1 <= query.first
                or last > v.cutoff
                or last < query.first
                and not (v.cutoff == 0 and query.last is None)
            ):
                return None
            if query.holder or query.cause:
                if self._key and self._key[0] != v:
                    self.close()
                return v, _material(c, v, self.store, query, last)
            key = v, query.first, last, query.people
            if key != self._key:
                # The same authorized reader may change only the chapter range.
                # Do not share embeddings across views, versions or people filters.
                if self._key and (self._key[0] != v or self._key[3] != query.people):
                    self.close()
                self._material = _material(c, v, self.store, query, last)
                self._key = key
            return v, self._material

        try:
            bundle = self.db.read(read)
            if not bundle:
                self.close()
                return Result(Status.DENIED, reason="outside_scope")
            view, (corpus, notes, aliases) = bundle
            if query.cause and query.cause not in corpus:
                return Result(Status.DENIED, reason="outside_scope")
            ranked = (
                ranking.rank(corpus, query, notes, aliases, self.encoder, cache=self._cache)
                if corpus
                else ()
            )

            def confirm(c):
                if self.view(c, task) != view:
                    return False
                opened = {}
                for position, *_ in ranked:
                    chapter = position[0]
                    if chapter not in opened:
                        opened[chapter] = _version(c, self.book, self.store, chapter)
                    opened[chapter].verify(corpus[position])
                return True

            if not self.db.read(confirm):
                self.close()
                return Result(Status.STALE, reason="changed_permission")
            scope = _key(view, query)
            hits = tuple(
                Hit(p, corpus[p], paths, score, scope, query.first, query.last)
                for p, paths, score in ranked
            )
            return (
                Result(Status.OK, hits)
                if hits
                else Result(Status.EMPTY, reason="no_visible_evidence")
            )
        except TimeoutError:
            return Result(Status.TIMEOUT, reason="retry_lookup")
        except (OSError, sqlite3.Error, MaterialError, StorageError):
            self.close()
            return Result(Status.UNAVAILABLE, reason="rebuild_or_restore")
        except RuntimeError as exc:
            if str(exc) == "encoder_timeout":
                return Result(Status.TIMEOUT, reason="retry_lookup")
            if str(exc) in ("missing_encoder", "encoder_unavailable"):
                return Result(Status.UNAVAILABLE, reason="encoder")
            raise

    def expand(self, task, hit, start, stop):
        """At most three consecutive paragraphs around a previously returned position."""
        ch, p = hit.position
        check(start <= 0 <= stop and stop - start < 3, "invalid_window")

        def read(c):
            v = self.view(c, task)
            check(
                v
                and hit.scope == _key(v, hit)
                and hit.first <= ch <= (v.cutoff if hit.last is None else hit.last),
                "changed_permission",
            )
            corpus = _collect(c, v, self.store, ch, ch)
            check(corpus.get(hit.position) == hit.citation, "changed_origin")
            wanted = [(ch, n) for n in range(p + start, p + stop + 1)]
            check(all(pos in corpus for pos in wanted), "outside_scope")
            doc = _version(c, self.book, self.store, ch)
            return v, doc.cite(tuple(corpus[pos].spans[0] for pos in wanted))

        original, result = self.db.read(read)
        check(self.db.read(lambda c: self.view(c, task)) == original, "changed_permission")
        return result
