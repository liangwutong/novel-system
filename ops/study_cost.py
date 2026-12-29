"""Read-only cost attribution for dedicated G01–G03 workspaces. No text or transport."""

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import ceil

from novel.gateway.budget import deepseek_estimate, flash_estimate
from novel.gateway.budget.flash import DeepSeekPolicy, FlashPolicy
from novel.gateway.budget.gemini import global_price
from novel.gateway.budget.ledger import _balance, _channel
from novel.gateway.budget.rates import FEN, Price, require
from novel.gateway.budget.window import DeepSeekWindow, FlashWindow, balance
from novel.gateway.providers.response import Usage
from novel.library.scenes import Batch
from novel.prompts.routes import ARGON, CARBON, FLASH, PRO
from novel.storage.sqlite import Database


@dataclass(frozen=True)
class _Attempt:
    """One priced physical attempt, including billed retries and discarded candidates."""

    call_id: str
    model: str
    role: str
    group: str
    usage: Usage | None
    retry: bool = False


class GeminiAttempt(_Attempt):
    """A normalized Gemini candidate or retry."""


class DeepSeekAttempt(_Attempt):
    """A current DeepSeek attempt; not a historical Flash account entry."""


def estimate_deepseek(attempts, *, sampled, target):
    """Peak/off-peak projections in billionths of a yuan. No live budget or grant."""
    models = {"L01": FLASH, "L02": PRO, "L03": FLASH}
    return _projection(attempts, sampled, target, DeepSeekAttempt, models) | {
        "provider": "deepseek"
    }


def estimate_gemini(attempts, *, sampled, target, cny_per_usd: Decimal):
    """Global text projection from normalized T04 counters. No ledger access or acceptance."""
    price = global_price(cny_per_usd)
    models = {"L01": ARGON, "L02": CARBON, "L03": CARBON}
    return _projection(attempts, sampled, target, GeminiAttempt, models, price) | {
        "provider": "google",
        "cny_per_usd": str(cny_per_usd),
    }


def _projection(attempts, sampled, target, kind, assignments, price=None):
    units = {"characters", "volumes", "books", "crossings"}
    for counts in (sampled, target):
        require(
            isinstance(counts, dict)
            and counts.keys() <= units
            and all(type(v) is int and v >= 0 for v in counts.values())
            and any(counts.values()),
            "study_units",
        )
    seen = set()
    models, parts = defaultdict(Counter), defaultdict(Counter)
    for item in attempts:
        require(
            type(item) is kind
            and type(item.call_id) is str
            and item.call_id.strip()
            and item.call_id not in seen
            and type(item.retry) is bool,
            "study_attempt",
        )
        seen.add(item.call_id)
        require(
            item.role in assignments
            and item.model == assignments[item.role]
            and sampled.get(item.group, 0) > 0
            and (item.role != "L01" or item.group == "characters"),
            "study_role",
        )
        u = item.usage
        require(
            isinstance(u, Usage)
            and all(
                type(v) is int and v >= 0
                for v in (
                    u.prompt_tokens,
                    u.uncached_tokens,
                    u.cached_tokens,
                    u.completion_tokens,
                    u.total_tokens,
                )
            )
            and u.cache_write_tokens is None
            and u.prompt_tokens > 0
            and u.prompt_tokens == u.cached_tokens + u.uncached_tokens
            and u.total_tokens == u.prompt_tokens + u.completion_tokens
            and (
                type(u.reasoning_tokens) is int
                and 0 <= u.reasoning_tokens <= u.completion_tokens
                or kind is DeepSeekAttempt
                and u.reasoning_tokens is None
            ),
            "study_usage",
        )
        values = dict(
            attempts=1,
            retries=int(item.retry),
            prompt_tokens=u.prompt_tokens,
            cached_tokens=u.cached_tokens,
            completion_tokens=u.completion_tokens,
            reasoning_tokens=u.reasoning_tokens or 0,
            unknown_reasoning=int(u.reasoning_tokens is None),
        )
        if kind is DeepSeekAttempt:
            low, high = deepseek_estimate(
                item.model, u.prompt_tokens, u.completion_tokens, cached=u.cached_tokens
            )
            no_hit = deepseek_estimate(item.model, u.prompt_tokens, u.completion_tokens)
            values.update(
                off_peak=low, peak=high, off_peak_no_cache=no_hit[0], peak_no_cache=no_hit[1]
            )
        else:
            values.update(
                cost=price.cost(u), no_cache=price.estimate(u.prompt_tokens, u.completion_tokens)
            )
        models[item.model].update(values)
        parts[item.group].update(values)
    projected = Counter()
    for group, n in target.items():
        if n:
            require(group in parts, "study_missing_unit")
            for key, value in parts[group].items():
                projected[key] += Fraction(value * n, sampled[group])

    def totals(counts):
        out = {k: ceil(v) for k, v in counts.items()}
        if out.pop("unknown_reasoning"):
            out["reasoning_tokens"] = None
        return out

    return dict(
        estimate_only=True,
        models={k: totals(v) for k, v in models.items()},
        parts={k: totals(v) for k, v in parts.items()},
        projected=totals(projected),
    )


@dataclass(frozen=True)
class Sample:
    db: Database
    batches: tuple[Batch, ...] = ()
    volumes: tuple[tuple[int, ...], ...] = ()
    work: tuple[int, ...] = ()
    crossings: tuple[tuple[int, ...], ...] = ()
    complete: bool = False


def _groups(sample):
    """The sample operator supplies one disjoint group per measured extra unit."""
    by_task = {}
    counts = Counter(characters=0, books=0, volumes=0, crossings=0)
    last = (0, 0)
    for n, b in enumerate(sample.batches, 1):
        require(n == b.number and b.slices, "study_batches")
        for p in b.slices:
            require(
                last <= (p.first, p.start) and p.first == p.last and p.end > p.start,
                "study_batches",
            )
            counts["characters"] += p.end - p.start
            last = p.last, p.end
    for role, entries in (
        ("volumes", sample.volumes),
        ("books", (sample.work,) if sample.work else ()),
        ("crossings", sample.crossings),
    ):
        counts[role] = len(entries)
        for group in entries:
            require(group, "study_group")
            for task in group:
                require(type(task) is int and task > 1 and task not in by_task, "study_group")
                by_task[task] = role
    return by_task, counts


def _calls(c, book, space, current):
    # A Flash quote alone cannot distinguish an archived workspace from a current one.
    plans = {
        r[0]
        for r in c.execute(
            "SELECT DISTINCT json_extract(body,'$.plan') FROM profile_bindings WHERE book_id=?",
            (book,),
        )
    }
    require(plans == {"deepseek"} if current else plans <= {None}, "study_plan")
    require(
        c.execute(
            "SELECT 1 FROM receipts WHERE book_id=? AND task_id=1 AND space=? AND operation='accept'",
            (book, space),
        ).fetchone(),
        "study_origin",
    )
    covered = c.execute(
        "SELECT 1 FROM receipts WHERE book_id=? AND operation='scene_cover' AND task_id=1",
        (book,),
    ).fetchone()
    rows = c.execute(
        """SELECT t.task_id,t.acceptance,t.run_id,t.state AS task_state,t.result_ref AS chosen,
                   a.attempt,a.call_id,a.input_sha256,a.reservation,a.state,r.status,r.result_ref,
                   json_extract(r.metadata,'$.key.card') AS card,
                   json_extract(r.metadata,'$.key.mode') AS mode,
                   json_extract(r.metadata,'$.model') AS model,
                   json_extract(r.metadata,'$.usage') AS usage
            FROM tasks t LEFT JOIN task_calls a USING(book_id,task_id)
            LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt)
            WHERE t.book_id=? AND (a.call_id IS NOT NULL OR t.acceptance IN ('L01','L02','L03'))
              AND NOT EXISTS(SELECT 1 FROM receipts x WHERE x.book_id=t.book_id
                    AND x.task_id=t.task_id AND x.operation='withdraw_identity')
            ORDER BY t.task_id,a.attempt""",
        (book,),
    ).fetchall()
    return bool(covered), rows


def _charge(entry, row, scope, meter, policies):
    require(
        entry
        and entry["attempt"] == row["attempt"]
        and entry["call_id"] == row["input_sha256"] == row["reservation"],
        "study_reservation",
    )
    policy = json.loads(entry["policy"])
    require(
        policy.get("model") in policies
        and entry["channel"] == _channel(policies[policy["model"]])
        and (row["status"] != "accepted" or row["model"] == policy["model"])
        and policy.get("window") == (meter.flash_window.dates if scope == "live" else None),
        "study_tariff",
    )
    stats = Counter(held=entry["held"], attempts=1, retries=int(row["attempt"] > 1))
    if entry["state"] == "rejected":
        require(row["state"] == "rejected" and not entry["held"], "study_rejection")
        stats["not_sent" if entry["rejection"] == "not_sent" else "rejected"] += 1
    elif entry["state"] != "settled":
        stats["pending"] += 1
    else:
        usage = Usage(**json.loads(entry["usage"]))
        period = policy["period"]
        require(
            period in ("peak", "off_peak")
            and not entry["held"]
            and usage.total_tokens
            == entry["consumed"]
            == usage.prompt_tokens + usage.completion_tokens
            and usage.cached_tokens is not None
            and usage.uncached_tokens is not None
            and usage.cached_tokens + usage.uncached_tokens == usage.prompt_tokens
            and Price(**policy[period]).cost(usage) == entry["charged"],
            "study_charge",
        )
        if row["usage"]:
            require(
                all(
                    getattr(usage, k) == v
                    for k, v in json.loads(row["usage"]).items()
                    if v is not None
                ),
                "study_usage",
            )
        stats.update(
            settled=entry["charged"],
            settled_calls=1,
            prompt_tokens=usage.prompt_tokens,
            cached_tokens=usage.cached_tokens,
            uncached_tokens=usage.uncached_tokens,
            completion_tokens=usage.completion_tokens,
        )
        stats[period] += entry["charged"]
        if row["status"] != "accepted" or row["chosen"] != row["result_ref"]:
            stats["unselected"] += 1
    return policy["model"], stats


def _summary(counter):
    fields = (
        "attempts",
        "retries",
        "rereads",
        "expansion_calls",
        "rejected",
        "not_sent",
        "pending",
        "settled_calls",
        "unselected",
        "off_peak",
        "peak",
        "settled",
        "held",
    )
    tokens = ("prompt_tokens", "completion_tokens", "cached_tokens", "uncached_tokens")
    return {k: counter[k] for k in fields} | {
        k: None if counter["pending"] else counter[k] for k in tokens
    }


def measure(meter, samples, *, writing_fen):
    """Reconcile archived single-model books only."""
    require(
        len(meter.policies) == 1
        and isinstance(meter.policies[0], FlashPolicy)
        and type(meter.flash_window) is FlashWindow,
        "study_scope",
    )
    return _measure(meter, samples, writing_fen, {FLASH: meter.policies[0]})


def measure_deepseek(meter, samples, *, writing_fen):
    """Read actual dual-plan attempts. T10 is overhead, never a per-character cost."""
    require(
        len(meter.policies) == 2
        and all(isinstance(p, DeepSeekPolicy) for p in meter.policies)
        and {p.model for p in meter.policies} == {FLASH, PRO}
        and (
            isinstance(meter.flash_window, DeepSeekWindow)
            or meter.ledger.runtime.scope.space == "replay"
            and meter.flash_window is None
        ),
        "study_scope",
    )
    return _measure(meter, samples, writing_fen, {p.model: p for p in meter.policies})


def _measure(meter, samples, writing_fen, policies):
    current = PRO in policies
    ledger = meter.ledger
    scope = ledger.runtime.scope
    require(
        scope.space in ("live", "replay") and type(writing_fen) is int and writing_fen > 0,
        "study_scope",
    )
    sources = {}
    for sample in samples:
        db = sample.db
        b = db.identity.book_id
        require(
            db.identity.subject == scope.subject
            and b.startswith("annotation_")
            and b not in sources,
            "study_workspace",
        )
        sources[b] = sample, db.read(lambda c, b=b: _calls(c, b, scope.space, current))
    require(sources, "no_sample")

    def read(c):
        # Replays without a spending window still have charges but no live allowance.
        global_cost = balance(c, meter.flash_window) if meter.flash_window else _balance(c)
        remaining = global_cost.remaining if meter.flash_window else None
        if scope.space == "live":
            require(global_cost.probe_count == global_cost.probe_settled == 2, "study_origin")
        units, total = Counter(), Counter()
        roles, parts, models = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
        complete = True
        for b, (sample, (covered, calls)) in sources.items():
            group, counts = _groups(sample)
            units.update(counts)
            account = {
                r["call_id"]: r
                for r in c.execute("SELECT * FROM model_attempts WHERE book=?", (b,))
            }
            done, tasks, seen, merges = set(), set(), set(), set()
            for r in calls:
                task, host = r["task_id"], r["acceptance"]
                probe = current and host == "T10"
                card = r["card"] or host
                if probe:
                    require(r["run_id"].startswith("T10_") and task not in group, "study_task")
                    part = "probes"
                else:
                    require(
                        host in ("L01", "L02", "L03")
                        and (
                            r["run_id"] == "L01"
                            if host == "L01"
                            else r["run_id"].startswith(host + "_")
                        ),
                        "study_task",
                    )
                    tasks.add(task)
                    if not r["call_id"]:
                        continue
                    require(card == host or (card == "B03" and r["mode"] == host), "study_role")
                    part = group.get(task, "characters")
                    require(host != "L01" or part == "characters", "study_group")
                model, stats = _charge(
                    account.pop(r["call_id"], None), r, scope.space, meter, policies
                )
                if not probe and card == "B03":
                    stats["expansion_calls"] += 1
                if host == "L01" and task % 2 and r["attempt"] == 1:
                    stats["rereads"] += 1
                roles[host].update(stats)
                models[model].update(stats)
                parts[part].update(stats)
                total.update(stats)
                if (
                    not probe
                    and r["task_state"] == "done"
                    and r["status"] == "accepted"
                    and r["result_ref"] == r["chosen"]
                ):
                    done.add(task)
                    seen.add(card)
                    if card == "L02" and r["mode"] == "merge":
                        merges.add(task)
            require(not account and group.keys() <= tasks, "study_unmatched")
            require(
                all(
                    merges.intersection(g)
                    for g in (*sample.volumes, *((sample.work,) if sample.work else ()))
                ),
                "study_summary",
            )
            if not (
                sample.complete is True
                and covered
                and done == tasks
                and counts["characters"]
                and {"L01", "L02", "L03"} <= seen
                and all(group.get(t) in ("volumes", "books") for t in merges)
                and {2 * x.number for x in sample.batches}
                == {
                    r["task_id"]
                    for r in calls
                    if r["acceptance"] == "L01" and r["task_id"] % 2 == 0
                }
            ):
                complete = False
        reserve = max(meter.protected_fen, writing_fen) * FEN
        return dict(
            space=scope.space,
            archive_only=not current,
            **(
                dict(models={k: _summary(v) for k, v in models.items()})
                if current
                else dict(model=FLASH)
            ),
            complete=complete and not total["pending"],
            units=dict(units),
            total=_summary(total),
            roles={k: _summary(v) for k, v in roles.items()},
            parts={k: _summary(v) for k, v in parts.items()},
            balance=dict(
                settled=global_cost.settled,
                held=global_cost.held,
                remaining=remaining,
                warn=global_cost.warn if meter.flash_window else None,
            ),
            reserved=reserve,
            available=max(0, remaining - reserve) if remaining is not None else None,
        )

    return ledger.db.read(read)


def estimate(report, *, characters, books, volumes, crossings):
    """Reproduce historical Flash numbers only. Never a current budget."""
    require(
        report.get("archive_only") is True and report.get("model") == "deepseek-flash",
        "study_archive",
    )
    target = dict(characters=characters, books=books, volumes=volumes, crossings=crossings)
    require(
        report["complete"]
        and all(type(v) is int and v >= 0 for v in target.values())
        and characters > 0
        and books > 0,
        "study_incomplete",
    )
    totals = Counter()
    for group, n in target.items():
        if not n:
            continue
        require(report["units"][group] > 0, "study_missing_unit")
        scale = Fraction(n, report["units"][group])
        values = report["parts"][group]
        for k in ("attempts", "retries", "prompt_tokens", "completion_tokens", "cached_tokens"):
            totals[k] += values[k] * scale
        prompt, output = values["prompt_tokens"], values["completion_tokens"]
        low, high = flash_estimate(prompt, output, cached=values["cached_tokens"])
        totals["off_peak"] += low * scale
        totals["peak"] += high * scale
        totals["peak_no_cache"] += flash_estimate(prompt, output)[1] * scale
    result = {k: ceil(v) for k, v in totals.items()}
    return result | dict(archive_only=True, fits=result["peak_no_cache"] <= report["available"])
