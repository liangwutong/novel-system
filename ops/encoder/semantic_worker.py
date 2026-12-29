"""Pinned BGE-M3 CPU process. Run only through the local encoder client."""

import hashlib
import json
import sys
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAIR = sys.argv[1:] == ["pair"]
WEIGHTS = HERE.parents[1] / (".local/g06/weights" if PAIR else ".local/c04/weights")
LIMIT = 1024
PAIR_LIMIT = 1024


class Failure(Exception):
    pass


def verified_profile(pair):
    for line in (HERE / "requirements.lock").read_text().splitlines():
        if line and not line.startswith(" "):
            name, pinned = line.split()[0].split("==")
            if version(name) != pinned:
                raise Failure("dependency_mismatch")
    if pair:
        profile = json.loads((HERE / "pair.json").read_text())
        if profile["license"] != "apache-2.0" or profile["limit"] != PAIR_LIMIT:
            raise Failure("license_mismatch")
        for file, digest in profile["weights"].items():
            path = WEIGHTS / file
            if path.resolve() != path:
                raise Failure("weight_mismatch")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise Failure("weight_mismatch")
        return hashlib.sha256(
            (HERE / "pair.json").read_bytes()
            + (HERE / "requirements.lock").read_bytes()
            + b"bge-pair-overlap64-max-v1"
        ).hexdigest()
    upstream = json.loads((HERE / "origin.json").read_text())
    checks = json.loads((HERE / "sha256.json").read_text())
    if upstream["license"] != "MIT" or upstream["files"].keys() != checks.keys():
        raise Failure("weight_mismatch")
    for name, expected in checks.items():
        path = WEIGHTS / name
        if path.resolve() != path or path.stat().st_size != upstream["files"][name][0]:
            raise Failure("weight_mismatch")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise Failure("weight_mismatch")
    profile = dict(
        encoder=upstream["model"],
        revision=upstream["revision"],
        files=checks,
        onnxruntime=version("onnxruntime"),
        tokenizers=version("tokenizers"),
        numpy=version("numpy"),
        device="CPUExecutionProvider",
        precision="float32",
        pooling="CLS+L2",
        prefix="",
        special_tokens=True,
        max_tokens=LIMIT,
        truncate=False,
    )
    return hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def load():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(WEIGHTS / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    opts = ort.SessionOptions()
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    opts.enable_cpu_mem_arena = False
    opts.enable_mem_pattern = False
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    opts.add_session_config_entry("session.disable_prepacking", "1")
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(
        str(WEIGHTS / "model.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
    )
    if session.get_providers() != ["CPUExecutionProvider"]:
        raise Failure("provider_mismatch")
    return tokenizer, session


def split(tokenizer, text):
    if not text:
        return []

    def partition(start, end):
        part = tokenizer.encode(text[start:end], add_special_tokens=True)
        n = len(part.ids)
        if n <= LIMIT:
            yield start, end, n
            return
        # Balance on token offsets, not byte length. Independent re-tokenization
        # can add a leading segment marker or alter a piece at either edge.
        if end - start == 1:
            raise Failure("unsplittable")
        pieces = (n - 3) // (LIMIT - 3) + 1
        offsets = part.offsets
        cuts = {start + offsets[1 + i * (n - 2) // pieces][0] for i in range(1, pieces)}
        cuts -= {start, end}
        if not cuts:
            cuts.add((start + end) // 2)
        for a, b in pairwise([start, *sorted(cuts), end]):
            yield from partition(a, b)

    return list(partition(0, len(text)))


def vector(session, tokens, *, probe=False):
    import numpy as np

    feed = {
        "input_ids": np.array([tokens.ids], dtype=np.int64),
        "attention_mask": np.array([tokens.attention_mask], dtype=np.int64),
    }
    outputs = ["sentence_embedding", "token_embeddings"] if probe else ["sentence_embedding"]
    result = session.run(outputs, feed)
    row = result[0][0]
    norm = np.linalg.norm(row)
    if row.shape != (1024,) or row.dtype != np.float32 or not np.isfinite(norm) or norm <= 0:
        raise Failure("invalid_vector")
    value = row / norm
    if not np.isfinite(value).all() or abs(float(np.linalg.norm(value)) - 1) > 1e-5:
        raise Failure("invalid_vector")
    if probe:
        cls = result[1][0, 0, :]
        if not np.allclose(value, cls / np.linalg.norm(cls), atol=1e-5, rtol=0):
            raise Failure("pooling_mismatch")
    return value.tolist()


def relevance(tokenizer, session, question, description, quote):
    import numpy as np

    if not question.strip() or not quote.strip():
        raise Failure("empty_pair")

    def pair(d, text):
        value = description[:d] + "\n" + text if d else text
        return tokenizer.encode(question, value, add_special_tokens=True).ids

    d = len(description)
    ids = pair(d, quote)
    if len(ids) > PAIR_LIMIT:
        d = min(d, 192)
        if len(pair(d, "")) > PAIR_LIMIT - 64:
            d = 0
        if len(pair(d, "")) >= PAIR_LIMIT:
            raise Failure("input_too_long")
        ids = pair(d, quote)

    def windows(a, b, ids):
        if len(ids) <= PAIR_LIMIT:
            yield a, b, ids
            return
        if b - a < 2:
            raise Failure("input_too_long")
        # Cut on original code point offsets. Independent pair tokenization verifies
        # the actual window including question, separators, and description.
        offsets = tokenizer.encode(quote[a:b], add_special_tokens=False).offsets
        mid = len(offsets) // 2
        margin = min(32, len(offsets) // 8)
        if offsets:
            left = a + offsets[mid - margin][0]
            right = a + offsets[mid + margin][0]
        if not offsets or not a < left <= right < b:
            left = right = (a + b) // 2
        yield from windows(a, right, pair(d, quote[a:right]))
        yield from windows(left, b, pair(d, quote[left:b]))

    coverage = []
    best = float("-inf")
    chunks = windows(0, len(quote), ids)
    for start, end, ids in chunks:
        if ids[0] != 0 or ids[-1] != 2 or ids.count(2) != 3 or 1 in ids:
            raise Failure("special_tokens")
        val = session.run(["logits"], {"input_ids": np.asarray(ids, dtype=np.int64)})[0]
        if val.shape != (1, 1) or val.dtype != np.float32 or not np.isfinite(val[0, 0]):
            raise Failure("invalid_logit")
        best = max(best, float(val[0, 0]))
        coverage.append((start, end, len(ids)))
    return best, sum(w[2] for w in coverage), d, len(quote), coverage


def process(tokenizer, session, request):
    op, texts = request["op"], request["texts"]
    if type(texts) is not list or any(type(x) is not str for x in texts):
        raise Failure("invalid_batch")
    if PAIR:
        if op != "score" or len(texts) < 3 or len(texts) % 2 != 1:
            raise Failure("invalid_batch")
        return [
            relevance(tokenizer, session, texts[0], texts[i], texts[i + 1])
            for i in range(1, len(texts), 2)
        ]
    if op == "split":
        return [split(tokenizer, x) for x in texts]
    if op == "count":
        return [len(tokenizer.encode(x, add_special_tokens=True).ids) for x in texts]
    if op != "encode":
        raise Failure("invalid_operation")
    batch = tokenizer.encode_batch(texts, add_special_tokens=True)
    if any(len(x.ids) > LIMIT for x in batch):
        raise Failure("input_too_long")
    if any(not x.strip() for x in texts):
        raise Failure("empty_input")
    return [vector(session, x) for x in batch]


def respond(**data):
    print(json.dumps(data, allow_nan=False, separators=(",", ":")), flush=True)


def main():
    try:
        stamp = verified_profile(PAIR)
        tokenizer, session = load()
        if PAIR:
            scores = [
                relevance(tokenizer, session, "找回遗失的账册", "", x)[0]
                for x in ("伙计翻遍柜底，终于找到了那本丢失的账册。", "掌柜给窗边的盆栽浇水。")
            ]
            if not scores[0] > scores[1]:
                raise Failure("rank_mismatch")
        else:
            probe = tokenizer.encode("船灯回到了渡口。", add_special_tokens=True)
            if probe.ids[0] != 0 or probe.ids[-1] != 2:
                raise Failure("special_tokens")
            vector(session, probe, probe=True)
        respond(version=stamp)
    except Failure as exc:
        respond(error=str(exc))
        return
    except Exception:
        respond(error="encoder_unavailable")
        return
    for line in sys.stdin:
        try:
            respond(result=process(tokenizer, session, json.loads(line)))
        except Failure as exc:
            respond(error=str(exc))
        except Exception:
            respond(error="encoder_failed")


if __name__ == "__main__":
    main()
