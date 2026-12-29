"""Compare ledger estimates with reported usage. No request bodies, credentials or new calls."""

import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from itertools import groupby

from novel.bootstrap import deepseek
from novel.gateway.budget.rates import require
from novel.gateway.budget.window import balance
from novel.prompts.routes import FLASH, PRO

from .flash_receipts import readonly


def _bindings(c):
    # One task can have both probe and business bindings. Only a capability issued
    # for this very packet pins a probe profile. Never join the ledger to duplicates.
    rows = c.execute("""
        SELECT DISTINCT a.call_id,a.attempt,json_extract(r.metadata,'$.key.card') AS card,
               json_extract(r.metadata,'$.model') AS model,
               json_extract(p.body,'$.plan') AS plan,json_extract(p.body,'$.purpose') AS purpose,
               json_extract(p.body,'$.route.reasoning') AS effort,
               json_extract(p.body,'$.route.max_output') AS output,
               json_extract(p.body,'$.route.window') AS capacity,
               json_extract(r.metadata,'$.usage.prompt_tokens') AS prompt,
               json_extract(r.metadata,'$.usage.completion_tokens') AS completion
        FROM task_calls a JOIN dispatch_replies r USING(book_id,task_id,attempt)
        JOIN tasks t USING(book_id,task_id)
        LEFT JOIN profile_capabilities cap ON cap.book_id=a.book_id AND cap.packet=a.call_id
        JOIN profile_bindings p ON p.book_id=a.book_id
            AND (cap.packet IS NULL OR cap.profile=p.fingerprint)
            AND json_extract(p.body,'$.key')=json_extract(r.metadata,'$.key')
            AND json_extract(p.body,'$.route.model')=json_extract(r.metadata,'$.model')
            AND json_extract(p.body,'$.route.provider')='deepseek'
        WHERE a.call_id=a.input_sha256 AND a.reservation=a.call_id
            AND (t.kind!='trial' OR json_extract(p.body,'$.purpose')='writer')
            AND (t.acceptance!='T10' OR json_extract(p.body,'$.purpose')='probe')
    """)
    matches = defaultdict(list)
    for row in rows:
        matches[row["call_id"]].append(row)
    return matches


def _unique(rows, field):
    values = {r[field] for r in rows}
    return values.pop() if len(values) == 1 else None


def _summarize(rows, lookup):
    groups = defaultdict(Counter)
    for book, attempts in groupby(rows, lambda r: r["book"]):
        calls = lookup(book)
        for row in attempts:
            model = row["model"]
            require(model in (FLASH, PRO), "unknown_tariff")
            options = [
                item
                for item in calls.get(row["call_id"], ())
                if item["model"] == model
                and item["attempt"] == row["attempt"]
                and all(item[k] is None or item[k] == row[k] for k in ("prompt", "completion"))
            ]
            card, purpose, effort, output, capacity = (
                _unique(options, k) for k in ("card", "purpose", "effort", "output", "capacity")
            )
            plans = {r["plan"] for r in options}
            plan = "deepseek" if plans == {"deepseek"} else "legacy" if plans == {None} else None
            require(
                (card is None or re.fullmatch("[A-Z][0-9]{2}", card))
                and purpose in {None, "probe", "review", "writer", "planning", "summary"}
                and effort in {None, "off", "low", "high", "max"}
                and (output is None or type(output) is int and 0 < output < row["reserved"])
                and (capacity is None or type(capacity) is int and capacity > 0),
                "invalid_profile",
            )
            group = groups[plan, model, card, purpose, effort, output, capacity]
            group.update(attempts=1, retries=int(row["attempt"] > 1), held_nano=row["held"])
            group[row["state"]] += 1
            if row["state"] != "settled":
                continue
            prompt, completion, reasoning = row["prompt"], row["completion"], row["reasoning"]
            require(
                row["consumed"] == prompt + completion
                and not row["held"]
                and (reasoning is None or 0 <= reasoning <= completion),
                "invalid_usage",
            )
            group.update(prompt=prompt, completion=completion, charged_nano=row["charged"])
            group["max_prompt"] = max(group["max_prompt"], prompt)
            if reasoning is not None:
                group.update(reasoning=reasoning, reasoning_reports=1)
            if output is not None:
                # reserved = wire.input_bound + route.max_output. A reconstructed
                # estimate neither proves raw byte length nor shows omitted material.
                bound = row["reserved"] - output
                group.update(input_bound=bound, bounds=1, underestimates=int(bound < prompt))
                group["max_input_bound"] = max(group["max_input_bound"], bound)
    names = ("plan", "model", "card", "purpose", "effort", "output_limit", "route_window")
    return [dict(zip(names, key, strict=True), **stats) for key, stats in groups.items()]


def report():
    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = deepseek.config()
    permit = deepseek.Permit.read(cfg)

    def lookup(book):
        with readonly(cfg.book_dir(book) / "book.sqlite3", cfg.subject, book) as reader:
            return reader.read(_bindings)

    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        total = catalog.read(lambda c: balance(c, permit.window))
        rows = catalog.read(
            lambda c: c.execute("""
            SELECT book,call_id,attempt,reserved,charged,held,consumed,state,
                   json_extract(policy,'$.model') AS model,
                   json_extract(usage,'$.prompt_tokens') AS prompt,
                   json_extract(usage,'$.completion_tokens') AS completion,
                   json_extract(usage,'$.reasoning_tokens') AS reasoning
            FROM model_attempts ORDER BY book,started
        """)
        )
        groups = _summarize(rows, lookup)
        require(
            sum(g.get("charged_nano", 0) for g in groups) == total.settled
            and sum(g["held_nano"] for g in groups) == total.held,
            "ledger_mismatch",
        )
    return dict(charged_nano=total.settled, held_nano=total.held, groups=groups)


if __name__ == "__main__":
    try:
        print(json.dumps(report(), ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error) as exc:
        raise SystemExit(f"元数据核查未完成（{type(exc).__name__}）") from None
