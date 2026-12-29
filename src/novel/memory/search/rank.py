"""Retrieve without letting hidden chapters contribute terms, statistics or vectors."""

import sqlite3
from array import array
from collections import defaultdict
from itertools import batched
from math import sumprod
from threading import RLock

from novel.library.index.text import _RUN, Lexicon


class _Index:
    """One active visible corpus. The caller also clears it on authority or task changes."""

    def __init__(self):
        self.lock = RLock()
        self.db = None
        self.scope = None
        self.version = None
        self.vectors = {}

    def clear(self, *, retain=None):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.scope = self.lex = self.names = None
        if retain is None:
            self.vectors.clear()
        else:
            self.vectors = {k: v for k, v in self.vectors.items() if k in retain}

    def build(self, corpus, aliases):
        scope = (tuple((p, corpus[p].sha256) for p in sorted(corpus)), tuple(aliases))
        if scope == self.scope:
            return
        # Search clears on any authority, task or people change. When only the
        # chapter interval moves, retain vectors still present in both windows.
        self.clear(retain={h for _, h in scope[0]} if self.vectors else None)
        names = defaultdict(list)
        for a in aliases:
            # Mixed-script labels still use ordinary tokenization, never poison the lexicon.
            if _RUN.fullmatch(a.word) and len(a.word.encode()) < 2047:
                names[a.word.lower()].append(a)
        lex = Lexicon(tuple(names))

        def tokens(chapter, line):
            for word in lex.tokens(line):
                if word not in names:
                    yield "w" + word
                else:
                    # A title held by two people is not the same query term in both periods.
                    for a in names[word]:
                        if a.recorded <= chapter and (a.until is None or chapter <= a.until):
                            yield f"p{a.entity}"

        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute(
            "CREATE VIRTUAL TABLE passages USING fts5(words, content='', tokenize='unicode61 remove_diacritics 0')"
        )
        self.db.executemany(
            "INSERT INTO passages(rowid,words) VALUES(?,?)",
            ((i, " ".join(tokens(p[0], corpus[p].quote))) for i, (p, _) in enumerate(scope[0], 1)),
        )
        self.db.commit()
        self.scope, self.lex, self.names = scope, lex, names

    def lexical(self, corpus, query, aliases, *, hybrid):
        self.build(corpus, aliases)
        names = self.names
        wanted = {*query.people, query.actor, query.target} - {None}
        raw = self.lex.tokens(query.text)
        words = {f"w{w}" for w in raw if w not in names}
        people = {
            f"p{a.entity}"
            for w in raw
            if w in names
            for a in names[w]
            if not wanted or a.entity in wanted
        }

        def match(terms):
            return " OR ".join('"' + x + '"' for x in sorted(terms))

        if not (words or people):
            return [], not raw
        found = [
            self.scope[0][n - 1][0]
            for (n,) in self.db.execute(
                "SELECT rowid FROM passages WHERE passages MATCH ? ORDER BY bm25(passages),rowid",
                (match(words | people),),
            )
        ]
        if hybrid and found:
            # One common bigram can outrank the real event by matching two
            # channels. Check lexical coverage only to choose the leading lane.
            best_terms = {"w" + w for w in self.lex.tokens(corpus[found[0]].quote)}
            weak = not words <= best_terms
        else:
            weak = bool(words) and (
                not found
                or bool(people)
                and not self.db.execute(
                    "SELECT 1 FROM passages WHERE passages MATCH ? LIMIT 1", (match(words),)
                ).fetchone()
            )
        return found, weak

    def meaning(self, corpus, text, encoder):
        if encoder is None:
            raise RuntimeError("missing_encoder")
        (query,) = encoder.encode((text,))
        version = getattr(encoder, "version", None)
        if not version or self.version != version:
            self.vectors.clear()
            self.version = version
        unique = {q.sha256: q.quote for q in corpus.values()}
        scores = {k: sumprod(query, self.vectors[k]) for k in unique if k in self.vectors}
        for batch in batched((k for k in unique if k not in scores), 32):
            words = tuple(unique[k] for k in batch)
            chunks = [
                (key, s[i:j], len(parts) == 1)
                for key, s, parts in zip(batch, words, encoder.split(words), strict=True)
                for i, j, _ in parts
                if s[i:j].strip()
            ]
            for segments in batched(chunks, 16):
                values = encoder.encode(tuple(t for _, t, _ in segments))
                for (k, _, single), v in zip(segments, values, strict=True):
                    vector = array("f", v)
                    scores[k] = max(scores.get(k, -1.0), sumprod(query, vector))
                    if single and version and len(self.vectors) < 8192:
                        # Up to 32 MiB of 1024-dimensional float32 values. Longer texts still score every chunk.
                        self.vectors[k] = vector
        return sorted(corpus, key=lambda p: (-scores[corpus[p].sha256], p))[:20]


def clear_cache(cache):
    index = cache.get("rank")
    if index:
        with index.lock:
            index.clear()


def exact(notes, query):
    if query.cause:
        seen = {query.cause}
        level = seen.copy()
        result = []
        for _ in range(query.depth):
            level = {p for n in notes if n.position in level for p in n.causes} - seen
            result.extend(sorted(level))
            seen.update(level)
        return {"cause": result}
    if query.holder:
        transfers = [
            n for n in notes if n.transfer and not n.counter and n.object_id == query.object_id
        ]
        transfers.sort(key=lambda n: (n.day if n.day is not None else -1, n.position), reverse=True)
        if not transfers:
            return {}
        latest = transfers[0]
        previous = next(
            (n for n in transfers[1:] if n.target == latest.actor and n.actor != latest.actor), None
        )
        return {"handover": [latest.position] + ([previous.position] if previous else [])}
    paths = defaultdict(list)
    for n in notes:
        if query.object_id is not None and query.object_id != n.object_id:
            continue
        if query.place is not None and query.place != n.place:
            continue
        relevant = bool(query.object_id or query.place)
        if query.actor or query.target:
            if (not query.actor or n.actor == query.actor) and (
                not query.target or n.target == query.target
            ):
                paths["direction"].append(n.position)
                relevant = True
            elif (query.actor, query.target) == (n.target, n.actor):
                paths["reverse"].append(n.position)
                relevant = True
        if query.people and set(query.people) <= set(n.people + (n.actor, n.target)):
            paths["scene"].append(n.position)
            relevant = True
        if query.object_id:
            paths["object"].append(n.position)
        if query.place:
            paths["place"].append(n.position)
        if n.counter and relevant:
            paths["counter"].append(n.position)
    return paths


def rank(corpus, query, notes, aliases, encoder, cache=None):
    paths = exact(notes, query)
    ordered = query.holder or query.cause
    weak = False
    if not ordered:
        index = _Index() if cache is None else cache.setdefault("rank", _Index())
        with index.lock:
            try:
                words, weak = index.lexical(corpus, query, aliases, hybrid=encoder is not None)
                paths["lexical"] = words
                # A bound title alone is an identity lookup. Ordinary narrative
                # queries combine both lanes even when BM25 finds an exact phrase.
                named = query.people or query.actor or query.target
                identity = named and query.text.strip().lower() in index.names
                hybrid = encoder is not None and not identity
                need_evidence = weak and (words or not any(paths.values()))
                if query.semantic or hybrid or need_evidence:
                    paths["semantic"] = index.meaning(corpus, query.text, encoder)
            finally:
                if cache is None:
                    index.clear()
    scores = defaultdict(float)
    routes = defaultdict(list)
    for channel, positions in paths.items():
        for n, p in enumerate(dict.fromkeys(positions), 1):
            if p in corpus:
                scores[p] += 1 / (60 + n)
                routes[p].append(channel)
    ranked = sorted(scores, key=lambda p: (-scores[p], p))
    if not ranked:
        return ()
    chosen = ranked[:3]
    if not ordered:
        # A denial is useful counterevidence, not the affirmative action.
        best = paths["semantic"][0] if weak and paths.get("semantic") else ranked[0]
        direct = next(
            (p for p in ranked if "direction" in routes[p] and "counter" not in routes[p]), best
        )
        counter = next((p for p in ranked if "counter" in routes[p] and p != direct), None)
        related = [p for p in ranked if any(t not in ("lexical", "semantic") for t in routes[p])]
        if not related and paths.get("semantic"):
            # Keep the semantic lead inside the three returned excerpts even if
            # a common literal match also appears in the semantic top twenty.
            preferred = (best, paths["semantic"][0], *words[:1])
        elif paths.get("semantic") and set(paths) <= {"scene", "lexical", "semantic"}:
            # Co-presence alone cannot settle a motive. Retain the semantic
            # lead alongside both ends of the relationship's visible history.
            anchors = (paths["semantic"][0], min(related), max(related))
            preferred = (best, *anchors) if best in anchors else anchors
        else:
            timeline = related or ranked
            preferred = (direct, min(timeline), counter, max(timeline))
        chosen = list(dict.fromkeys(p for p in (*preferred, *ranked) if p))[:3]
    return tuple((p, tuple(routes[p]), scores[p]) for p in chosen)
