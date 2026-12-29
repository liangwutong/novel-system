"""Opt in to the official V4 tokenizer for borderline contexts, never for the charge hold."""

import json
import os
import subprocess
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ZIP = ROOT / ".local/tokenizers/deepseek_v4_tokenizer.zip"
PYTHON = ROOT / ".local/c04/venv/bin/python"
DATA = "deepseek_v4_tokenizer/tokenizer.json"
DIGEST = "89085f12ef79460ac5f66d1119325ddfc694b4ab209d80bbd81d35f081dc9614"


def _worker():
    # Load data only. Never import, extract, or run anything from the downloaded archive.
    import sys

    import tokenizers

    if tokenizers.__version__ != "0.22.1":
        raise ValueError("tokenizer_runtime")
    with ZipFile(ZIP) as archive:
        if archive.getinfo(DATA).file_size != 6367096:
            raise ValueError("tokenizer_size")
        data = archive.read(DATA)
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("tokenizer_version")
    tokenizer = tokenizers.Tokenizer.from_str(data.decode())
    tokenizer.no_truncation()
    tokenizer.no_padding()
    print(
        json.dumps(
            [len(tokenizer.encode(s, add_special_tokens=False).ids) for s in json.load(sys.stdin)]
        )
    )


def counts(texts):
    from novel.prompts.compile import CompileError

    cmd = [str(PYTHON), "-B", "-I", str(Path(__file__).resolve())]
    if os.environ.get("NOVEL_EXECUTION") != "offline":
        from ops.tasks.offline import isolation

        cmd = [*isolation()[0], *cmd]
    try:
        reply = subprocess.run(
            cmd,
            check=True,
            timeout=45,
            input=json.dumps(texts, ensure_ascii=False),
            env={"PATH": os.defpath, "TOKENIZERS_PARALLELISM": "false"},
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        values = json.loads(reply.stdout)
        if len(values) == len(texts) and all(
            type(n) is int and (n > 0 if text else n == 0)
            for text, n in zip(texts, values, strict=True)
        ):
            return values
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise CompileError("v4_counter_unavailable")


@contextmanager
def capacity():
    from novel.prompts.compile.render import _v4_counter

    if _v4_counter.get() is not None:
        yield
        return

    # One session owns these lengths. Never retain the request, its components or a bill.
    cache = {}

    def measure(texts):
        identity = os.getpid(), os.geteuid(), os.environ.get("NOVEL_EXECUTION")
        lengths = cache.setdefault(identity, {})
        keys = [sha256(text.encode()).digest() for text in texts]
        missing = {k: t for k, t in zip(keys, texts, strict=True) if k not in lengths}
        if missing:
            values = counts(tuple(missing.values()))
            lengths.update(dict(zip(missing, values, strict=True)))
        return [lengths[k] for k in keys]

    token = _v4_counter.set(measure)
    try:
        yield
    finally:
        _v4_counter.reset(token)
        cache.clear()


if __name__ == "__main__":
    _worker()
