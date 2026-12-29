"""Standard-library client for one local, network-isolated BGE-M3 worker."""

import json
import os
import select
import subprocess
from pathlib import Path
from threading import Lock
from weakref import WeakValueDictionary, finalize

from .worker import EncoderError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LOCAL = ROOT / ".local/c04"


def _start(pair):
    command = [str(LOCAL / "venv/bin/python"), "-I", "-B", str(HERE / "semantic_worker.py")]
    if pair:
        command.append("pair")
    # ops.tasks.offline already applies an inherited OS sandbox. macOS cannot
    # apply a second sandbox profile to a process inside that runner.
    if os.environ.get("NOVEL_EXECUTION") != "offline":
        from ops.tasks.offline import isolation

        command = [*isolation()[0], *command]
    env = dict(
        HOME=str(LOCAL / "home"),
        PATH="/usr/bin:/bin",
        TMPDIR=str(LOCAL / "home"),
        TOKENIZERS_PARALLELISM="false",
        HF_HUB_OFFLINE="1",
        VECLIB_MAXIMUM_THREADS="1",
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="1",
    )
    try:
        return subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=ROOT,
            env=env,
            text=True,
            encoding="utf-8",
        )
    except OSError:
        raise EncoderError("encoder_unavailable") from None


class _Engine:
    def __init__(self, *, pair):
        self._lock = Lock()
        self._process = _start(pair)
        self.close = finalize(self, _stop, self._process)
        try:
            self.version = self._read("version", 90)
        except BaseException:
            self.close()
            raise

    def _read(self, key, timeout):
        output = self._process.stdout
        try:
            if not select.select([output], [], [], timeout)[0]:
                self.close()
                raise EncoderError("encoder_timeout")
            data = json.loads(output.readline())
            if "error" in data:
                raise EncoderError(data["error"])
            return data[key]
        except (OSError, ValueError, KeyError, TypeError):
            self.close()
            raise EncoderError("encoder_unavailable") from None

    def _send(self, op, texts):
        if not isinstance(texts, (list, tuple)) or any(type(x) is not str for x in texts):
            raise EncoderError("invalid_batch")
        with self._lock:
            try:
                self._process.stdin.write(json.dumps(dict(op=op, texts=texts)) + "\n")
                self._process.stdin.flush()
                return self._read("result", 120 * max(1, len(texts)))
            except (OSError, ValueError):
                self.close()
                raise EncoderError("encoder_unavailable") from None


def _stop(child):
    if child.stdout.closed:
        return
    try:
        child.stdin.close()
        child.wait(timeout=3)
    except (subprocess.TimeoutExpired, OSError):
        child.kill()
        child.wait()
    finally:
        child.stdout.close()


# Concurrent clients for the same local model share its read-only session.
# A weak reference keeps no idle service or per-book cache after the last close.
_guard = Lock()
_sessions = WeakValueDictionary()


class _LocalCPU:
    def __init__(self, *, pair):
        key = (os.getpid(), pair, os.environ.get("NOVEL_EXECUTION") == "offline")
        with _guard:
            engine = _sessions.get(key)
            if engine is None or engine._process.poll() is not None:
                engine = _sessions[key] = _Engine(pair=pair)
            self._engine = engine
            self.version = engine.version

    def _send(self, op, texts):
        engine = self._engine
        if engine is None:
            raise EncoderError("encoder_closed")
        return engine._send(op, texts)

    def close(self):
        self._engine = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class SemanticEncoder(_LocalCPU):
    def __init__(self):
        super().__init__(pair=False)

    def count(self, texts) -> tuple[int, ...]:
        return tuple(self._send("count", texts))

    def split(self, texts) -> tuple[tuple[tuple[int, int, int], ...], ...]:
        return tuple(tuple(tuple(p) for p in pieces) for pieces in self._send("split", texts))

    def encode(self, texts) -> tuple[tuple[float, ...], ...]:
        return tuple(map(tuple, self._send("encode", texts)))


class SemanticReranker(_LocalCPU):
    """G06 shares the isolated process boundary, never the encoder's weights."""

    def __init__(self):
        super().__init__(pair=True)

    def score(self, question, choices):
        from novel.library.rank import Batches, Score

        payload = [question]
        for description, quote in choices:
            payload.extend((description, quote))
        rows = self._send("score", payload)
        return Batches(self.version, tuple(Score(*r[:4], tuple(map(tuple, r[4]))) for r in rows))
