"""Run with python -B -m ops.retrieval_trial > report.json (always offline).

Controlled algorithm comparison, not publication, readback or a reader decision.
The only inputs are two disjoint sets of synthetic passages and masked queries.
Each document stores source, genre, description, optional directed fact and
ordered paragraphs. Each question stores style, situation, scope, required
passage/paragraph numbers and hard negatives. Only the first three go to search.
"""

import json
import os
import resource
import subprocess
import sys
from hashlib import sha256
from math import sumprod
from pathlib import Path
from time import perf_counter

from novel.core.rights import Window
from novel.learning.question.protocol import Example, Span
from novel.library.index.text import Lexicon
from novel.library.rank import Direction, Ranker
from novel.library.retrieve import Candidate, Recall
from ops.encoder import SemanticEncoder, SemanticReranker
from ops.encoder.lexical import Encoder, Reranker
from ops.tasks.offline import _scratch, isolation

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests/fixtures/G06/retrieval.json"
BASE = ("keyword", "original", "situation")
DENSE = ("dense_original", "dense_situation")


def _ms(start):
    return round((perf_counter() - start) * 1000, 3)


def _order(scores):
    return sorted(scores, key=lambda k: (-scores[k], k))


def _recall(data, timing):
    """Exact cosine over unit vectors; keyword overlap uses the project lexicon.
    Neither in-memory search is a PostgreSQL query or an ANN latency measurement.
    """
    lexicon = Lexicon(())
    words = {}
    for split in data.values():
        for k, (_, _, _, _, lines) in split["documents"].items():
            words[k] = set(lexicon.tokens("\n".join(lines)))
    ranks = {}
    for split in data.values():
        for q, (style, *_) in split["questions"].items():
            terms = set(lexicon.tokens(style))
            hits = {k: len(terms & words[k]) for k in split["documents"]}
            ranks[q] = {"keyword": _order({k: n for k, n in hits.items() if n})}

    # Load one model at a time. Preserve raw ranks beyond the G06 top-20 lane cut.
    for engine, routes in ((Encoder, BASE[1:]), (SemanticEncoder, DENSE)):
        start = perf_counter()
        with engine() as model:
            stats = dict(load_ms=_ms(start), version=model.version, documents={}, queries_ms={})
            timing[engine.__name__] = stats
            for name, split in data.items():
                docs = split["documents"]
                texts = [t for _, _, d, _, lines in docs.values() for t in ("\n".join(lines), d)]
                start = perf_counter()
                rows = model.encode(texts)
                stats["documents"][name] = dict(vectors=len(rows), ms=_ms(start))
                for q, (style, relation, *_) in split["questions"].items():
                    start = perf_counter()
                    vectors = model.encode((style, relation))
                    stats["queries_ms"][q] = _ms(start)
                    for i, route in enumerate(routes):
                        ranks[q][route] = _order(
                            {
                                k: sumprod(vectors[i], v)
                                for k, v in zip(docs, rows[i::2], strict=True)
                            }
                        )
    return ranks


def _candidate(docs, key, route, rank):
    source, genre, description, fact, lines = docs[key]
    window = Window(1, 0, len(lines), len(lines[-1]))
    # In this fixture a three-part passage supplies beginning, middle and outcome.
    extended = len(lines) == 3
    return Candidate(
        route,
        rank,
        key,
        key,
        "fixture",
        source,
        (genre,),
        window,
        window,
        1 if extended else None,
        (1,),
        (),
        (1,) if fact else (),
        description,
        "\n".join(lines),
        (),
        (),
        (),
        (),
        complete=extended,
    )


def _rank(docs, query, ranks, routes, scorer):
    style, relation, scope = query
    question = Example(
        决定="请求范例",
        眼前写法=style,
        关系与处境=relation,
        需读范围=Span(起="前因", 止="后果", 粒度=scope),
        回避条件="无",
    )
    lanes = {
        route: tuple(_candidate(docs, k, route, i) for i, k in enumerate(ranks[route][:20], 1))
        for route in routes
    }
    identity = sha256(question.model_dump_json().encode()).hexdigest()
    recall = Recall(identity, question, (), lanes, ())

    def direction(_, c):
        fact = docs[c.version][3]
        return Direction(*fact) if fact else None

    ranker = Ranker(scorer, verify=lambda r: r is recall, direction=direction)
    return ranker.rank(recall)


def _audit(result, docs, labels):
    gold, traps = labels
    selected = [c.version for c in result.selected]
    fused = {r.candidate.version: r for r in result.audit}
    scores = {k: r.score for k, r in fused.items() if r.score}
    ordered = sorted(scores, key=lambda k: -scores[k].logit)
    positions = {}
    for k in [*gold, *traps]:
        row = fused.get(k)
        score = scores.get(k)
        # Full inclusion in scorer input is not proof of model comprehension.
        positions[k] = dict(
            fusion=list(fused).index(k) + 1 if row else None,
            scorer=ordered.index(k) + 1 if score else None,
            selected=selected.index(k) + 1 if k in selected else None,
            outcome=row.reason or "selected" if row else "not_recalled",
        )
        if k in gold:
            lines = docs[k][-1]
            ends = [len("\n".join(lines[:i])) for i in gold[k]]
            positions[k]["evidence_in_input"] = bool(score and max(ends) <= score.quote_end)
    return dict(
        gold=gold,
        hard_negatives=traps,
        positions=positions,
        selected=selected,
        pool_size=len(scores),
    )


def _summary(rows):
    answers = [r for r in rows.values() if r["gold"]]
    wanted = [r["positions"][k] for r in answers for k in r["gold"]]
    return dict(
        positives=len(wanted),
        recalled=sum(bool(p["fusion"]) for p in wanted),
        rescored=sum(bool(p["scorer"]) for p in wanted),
        included_evidence=sum(p["evidence_in_input"] for p in wanted),
        selected_at_1=sum(p["selected"] == 1 for p in wanted),
        selected_at_3=sum(bool(p["selected"]) for p in wanted),
        trap_in_first_3=sum(bool(set(r["selected"]) & set(r["hard_negatives"])) for r in answers),
        no_answer_suggestions={q: r["selected"] for q, r in rows.items() if not r["gold"]},
    )


def _trial():
    raw = SAMPLE.read_bytes()
    data = json.loads(raw)
    timing = {}
    ranks = _recall(data, timing)
    report = dict(
        fixture_sha256=sha256(raw).hexdigest(),
        timing=timing,
        lane_orders=ranks,
        scope="Synthetic local recall + G06 only. No G07, L05/L06, or creative evaluation.",
        groups={},
    )
    for engine, groups in (
        (Reranker, {"A": BASE, "B": BASE + DENSE}),
        (SemanticReranker, {"C": BASE, "D_local": BASE + DENSE, "E": ("keyword",) + DENSE}),
    ):
        start = perf_counter()
        with engine() as scorer:
            timing[engine.__name__] = dict(load_ms=_ms(start), version=scorer.version)
            for group, routes in groups.items():
                splits = {}
                for name, split in data.items():
                    rows = {}
                    docs = split["documents"]
                    for q, task in split["questions"].items():
                        start = perf_counter()
                        result = _rank(docs, task[:3], ranks[q], routes, scorer)
                        ms = _ms(start)
                        rows[q] = _audit(result, docs, task[3:]) | {"rank_ms": ms}
                    splits[name] = dict(summary=_summary(rows), questions=rows)
                report["groups"][group] = dict(lanes=routes, scorer=engine.__name__, splits=splits)

    # getrusage reports the largest completed worker, not simultaneous memory.
    scale = 1024**2 if sys.platform == "darwin" else 1024
    timing["child_peak_mib"] = round(
        resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / scale, 1
    )
    return report


def main():
    command, _ = isolation()
    with _scratch() as home:
        subprocess.run(
            [
                *command,
                sys.executable,
                "-B",
                "-c",
                "import json; from ops.retrieval_trial import _trial; print(json.dumps(_trial(), indent=2))",
            ],
            cwd=ROOT,
            env={
                "HOME": home,
                "TMPDIR": home,
                "PATH": os.defpath,
                "PYTHONNOUSERSITE": "1",
                "NOVEL_EXECUTION": "offline",
                "UV_OFFLINE": "1",
            },
            check=True,
        )


if __name__ == "__main__":
    main()
