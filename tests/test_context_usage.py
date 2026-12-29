"""T07. A read-only diagnostic must never infer old inputs from today's routes."""

import json
import sqlite3
from contextlib import closing

import pytest

from novel.gateway.budget.rates import BudgetError
from novel.prompts.routes import FLASH
from ops import context_usage

pytestmark = pytest.mark.offline


def test_case_T07_usage_refuses_offline_catalog(monkeypatch):
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    monkeypatch.setattr(context_usage.deepseek, "config", lambda: pytest.fail("live access"))
    with pytest.raises(BudgetError, match="live_disabled"):
        context_usage.report()


def test_case_T07_usage_counts_once_disambiguates_probe_and_keeps_unknown_hold():
    key = dict(card="W04", mode="trial", revision=1)
    meta = json.dumps(
        dict(key=key, model=FLASH, usage=dict(prompt_tokens=41, completion_tokens=10))
    )
    with closing(sqlite3.connect(":memory:")) as c:
        c.row_factory = sqlite3.Row
        c.executescript("""
            CREATE TABLE task_calls(book_id,task_id,attempt,call_id,input_sha256,reservation);
            CREATE TABLE tasks(book_id,task_id,kind,acceptance);
            CREATE TABLE dispatch_replies(book_id,task_id,attempt,metadata,content);
            CREATE TABLE profile_capabilities(book_id,packet,profile);
            CREATE TABLE profile_bindings(book_id,fingerprint,body);
            INSERT INTO profile_capabilities VALUES('private', 'a', 'probe');
        """)
        for kind, output in (("probe", 80), ("writer", 60)):
            route = dict(
                provider="deepseek", model=FLASH, max_output=output, window=800, reasoning="off"
            )
            body = dict(purpose=kind, route=route, key=key)
            c.execute(
                "INSERT INTO profile_bindings VALUES('private',?,?)", (kind, json.dumps(body))
            )
        for i, (token, task) in enumerate((("a", "check"), ("b", "check"), ("c", "trial"))):
            c.execute(
                "INSERT INTO task_calls VALUES('private',?,1,?,?,?)", (i, token, token, token)
            )
            c.execute("INSERT INTO tasks VALUES('private',?,?,'W04')", (i, task))
            c.execute("INSERT INTO dispatch_replies VALUES('private',?,1,?,'private')", (i, meta))
        c.execute("PRAGMA query_only=ON")
        bindings = context_usage._bindings(c)
    entry = dict(
        book="private",
        attempt=1,
        model=FLASH,
        reserved=200,
        state="settled",
        prompt=41,
        completion=10,
        consumed=51,
        charged=120,
        held=0,
        reasoning=None,
    )
    rows = [dict(entry, call_id=k) for k in "abc"]
    rows.append(dict(entry, call_id="d", attempt=2, state="unknown", charged=None, held=30))
    groups = context_usage._summarize(rows, lambda _: bindings)
    assert len(groups) == sum(g["attempts"] for g in groups) == 4
    probe, mixed, writer, missing = groups
    assert probe["plan"] == "legacy" and probe["purpose"] == "probe"
    assert probe["input_bound"] == 120 and probe["prompt"] == 41
    assert mixed["purpose"] is None and "input_bound" not in mixed
    assert writer["input_bound"] == 140 and "reasoning" not in writer
    assert missing["held_nano"] == 30 and missing["retries"] == missing["unknown"] == 1
    assert missing["card"] is None and "prompt" not in missing
    assert "private" not in json.dumps(groups)
