"""Studio service for named serials. Reads never schedule jobs or create databases.

The host owns the job queue and explicit operator confirmations. Each advance
reopens the accepted book and dispatches at most one requested serial stage.
There is no automatic follow-up, replay fallback, or grant for external books.
"""

import json
import os
import re
from contextlib import contextmanager
from functools import wraps
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from novel.book import SERIAL_FORMS, STORY_UNIT, extract, resolve
from novel.bootstrap import deepseek as deployment
from novel.bootstrap import intake
from novel.bootstrap.config import ConfigError, checked_path
from novel.bootstrap.flash_session import BudgetNotice
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import build_runtime
from novel.core.material import MaterialError
from novel.gateway.budget import Ledger
from novel.gateway.dispatch import journal
from novel.memory import opening
from novel.memory.replay import frames
from novel.planning import book as planning
from novel.planning import chapter
from novel.prompts import RoundKey
from novel.workflow import graph
from ops import deepseek, story_chapter, story_planning, story_serial, story_titles
from ops.flash_receipts import readonly

# Both thresholds must match the active grant. This policy grants no spending authority.
_BUDGET_LIMIT_FEN = 20_000
_BUDGET_REPORT_FEN = 16_000
_PREFIX = "Studio_"
_STAGES = ("I01", "I02", "D06", *story_planning.PLAN_STAGES, "E14", "E12")
_ERRORS = {
    "live_disabled": "当前为离线模式。请在已授权的设备上明确启用正式模式。",
    "confirmation_required": "本次操作需要单独确认。",
    "invalid_submission": "请核对委托正文、故事形式、预期字数和视角。",
    "unclear_viewpoint": "视角无法识别，可用“第三人称限知，跟随某某”或留空。",
    "unsafe_output": "成稿必须保存在工作台分配的独立目录。",
    "not_studio_book": "仅可操作本工作台正式受理的新书。",
    "changed_submission": "同一受理号下的委托已改变，请新建独立任务。",
    "changed_configuration": "受理时的模型配置与当前配置不一致。",
    "database_busy": "正式库正在写入，完成当前步骤后再刷新。",
    "restore_required": "原件、受理记录或回执不一致，请先核对本机记录。",
    "report_required": "已到费用报告条件，先核对原账并报告。",
    "commission_not_released": "未找到与本书、本次委托及有效授权一致的逐书放行记录。",
    "live_deployment": "无法核实本机身份或正式部署配置。",
    "authorization_mismatch": "正式服务授权或预算与项目约定不一致。",
    "authorization_expired": "本机授权已过期。",
    "restore_ledger": "无法核实历史总账，已停止派发。",
    "connection_incomplete": "缺少本机正式接口的有效回执。",
    "flash_budget_exhausted": "剩余额度不足以预占本次调用。",
    "unreconciled": "本书仍有未核清的模型请求，请先复核原账及回执。",
    "stale_step": "步骤或章号与当前进度不一致，请刷新后再操作。",
    "invalid_step": "步骤或章号不在工作台支持范围内。",
    "engine_error": "正式流程暂时不能继续，请核对本机配置、当前任务和回执。",
}


class EngineError(RuntimeError):
    """Only controlled diagnostic codes cross the HTTP service boundary."""

    def __init__(self, code):
        self.code = code
        super().__init__(_ERRORS.get(code, f"正式流程已停止，请核对当前步骤（{code}）。"))


def _require(value, code):
    if not value:
        raise EngineError(code)


def _public(fn):
    @wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except EngineError:
            raise
        except ConfigError:
            code = "live_deployment"
        except Exception as exc:
            # Never echo paths, wire diagnostics, user data, or provider messages.
            value = str(exc)
            code = "engine_error"
            if value in _ERRORS or (
                type(exc).__module__.startswith("novel.")
                and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,63}", value)
            ):
                code = value
        raise EngineError(code)

    return guarded


def _check_window(window):
    _require(
        window.limit_fen == _BUDGET_LIMIT_FEN and window.report_fen == _BUDGET_REPORT_FEN,
        "authorization_mismatch",
    )


def _totals(permit, ledger):
    values = BudgetNotice.current(permit.window).totals(ledger)
    return {
        k: values[k]
        for k in (
            "settled",
            "held",
            "unknown",
            "remaining",
            "limit_fen",
            "report_fen",
            "warn",
            "report_due",
            "unit",
        )
    }


def _catalog_totals(permit, catalog):
    _check_window(permit.window)
    ledger = Ledger(catalog, build_runtime(permit.config))
    state = deployment._history(ledger, permit.window)
    _require(state.probe_count == state.probe_settled == 2, "connection_incomplete")
    return _totals(permit, ledger)


@_public
def budget():
    """One cumulative meter. A failed check never produces a zero balance."""
    cfg = deployment.config()
    permit = deployment.Permit.read(cfg)
    _require(cfg.catalog_db.is_file(), "restore_ledger")
    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        return _catalog_totals(permit, catalog)


@contextmanager
def _session():
    _require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    with deepseek.session() as (permit, meter):
        _check_window(permit.window)
        with permit.config.activate():
            yield permit, meter


def _check_output(cfg, path):
    base = cfg.workspace.parent
    _require(
        isinstance(path, Path)
        and path.parent == base / "studio" / "outputs"
        and path.name not in ("", ".", ".."),
        "unsafe_output",
    )
    try:
        checked_path(base, path)
    except (OSError, ValueError, RuntimeError):
        raise EngineError("unsafe_output") from None


def _check_id(book):
    _require(type(book) is str and re.fullmatch(r"b[0-9a-f]{32}", book), "not_studio_book")


@contextmanager
def _registered(cfg, catalog, book):
    """Validate both halves of the D01 receipt without sqlite bootstrap or migration."""
    _check_id(book)
    route = catalog.read(
        lambda c: c.execute(
            "SELECT request_id,input_sha256,receipt_id FROM confirmations WHERE subject=? AND book_id=?",
            (cfg.subject, book),
        ).fetchone()
    )
    _require(route and route[0].startswith(_PREFIX), "not_studio_book")
    key, pin, receipt = route
    with readonly(cfg.book_dir(book) / "book.sqlite3", cfg.subject, book) as db:
        c = db.connection
        row = c.execute(
            """SELECT s.manifest,s.input_sha256,r.receipt_id,r.input_sha256,r.config_fingerprint
            FROM submissions s JOIN receipts r USING(book_id,operation,request_id)
            WHERE s.book_id=? AND s.request_id=? AND r.subject=? AND r.space=?""",
            (book, key, cfg.subject, cfg.space),
        ).fetchone()
        _require(
            row
            and row[1] == pin == sha256(row[0]).hexdigest()
            and str(row[2]) == receipt
            and row[3] == intake._request(book, key, pin).fingerprint,
            "restore_required",
        )
        _require(row[4] == cfg.fingerprint, "changed_configuration")
        meta = json.loads(row[0])
        _require(
            meta["subject"] == cfg.subject
            and meta["form"] in SERIAL_FORMS
            and len(meta["files"]) == 1
            and meta["files"][0]["role"] == "outline",
            "not_studio_book",
        )
        _check_output(cfg, Path(meta["output"]))
        meta["request_id"] = key[len(_PREFIX) :]
        yield db, meta, pin


def _opening_stage(c, book):
    # A response count is insufficient when a batch has been subdivided or stopped.
    try:
        extract.results(c, book)
    except MaterialError as exc:
        if str(exc) != "incomplete_extraction":
            raise
        return "D01", "I01"
    try:
        resolve.results(c, book)
    except MaterialError as exc:
        if str(exc) != "incomplete_resolution":
            raise
        return "D02", "I02"
    return "D03", "D06"


def _status(cfg, db, meta):
    c, book = db.connection, db.identity.book_id
    head = graph.head(c, book)
    form = meta["form"]
    ends = planning.results(c, head).layout.ends if head.plan else ()
    total = ends[-1] if ends else None
    terminal = published = False
    blocked = None
    if not head.memory:
        stage, step = _opening_stage(c, book)
    elif head.plan < 3:
        info = story_planning._status(c, head)
        stage = info["stage"]
        blocked = info.get("blocked")
        step = story_planning.PLAN_STAGES[head.plan]
        if head.plan == 2 and story_titles.opening_due(c, head):
            step = "D10"
    else:
        _, info = story_chapter._read(c, book_store(cfg, book), head, unit=True)
        stage = "E14" if head.last_chapter else "D12"
        role = info["next_role"]
        blocked = info.get("blocked")
        terminal = info["terminal"]
        if role == "export":
            published = bool(
                c.execute(
                    """SELECT 1 FROM delivery_exports e JOIN receipts r
                USING(book_id,operation,request_id) WHERE e.book_id=? AND r.actual=?""",
                    (book, head.snapshot_id),
                ).fetchone()
            )
        if published:
            stage, step = "E12", None
        elif role in ("F02", "P03") or (
            role == "impact"
            and (head.last_chapter in ends[:-1] or head.last_chapter + 1 in ends[:-1])
        ):
            step, blocked = None, blocked or "volume_handoff_required"
        elif (
            terminal
            or role in ("F05", "export", "F03")
            or head.last_chapter + 1 >= total
            or (role in ("P08", "lock") and chapter.results(c, head).permit)
        ):
            step = "E12"
            if len(ends) != 1:
                blocked = blocked or "volume_handoff_required"
            elif form != STORY_UNIT:
                blocked = blocked or "long_closing_required"
        else:
            step = "E14"
    if blocked:
        step = None
    last = c.execute("SELECT max(receipt_id) FROM receipts WHERE book_id=?", (book,)).fetchone()
    return dict(
        book_id=book,
        request_id=meta["request_id"],
        form=form,
        target_chars=meta["target_chars"],
        viewpoint=meta.get("viewpoint") or "",
        stage=stage,
        next_stage=step,
        outline_sha256=meta["files"][0]["original_sha256"],
        next_chapter=head.last_chapter + 1 if step == "E14" else None,
        locked=head.last_chapter,
        total_chapters=total,
        terminal=bool(terminal),
        published=published,
        blocked=blocked,
        receipt_id=str(last[0]),
    )


def _release_fields(cfg, book, pin, permit):
    return dict(book=book, subject=cfg.subject, manifest=pin, permit=permit.proof)


def _inspect(cfg, catalog, book, permit=None):
    with _registered(cfg, catalog, book) as (db, meta, pin):
        state = _status(cfg, db, meta)
        try:
            active = permit or deployment.Permit.read(cfg)
            if permit is None:
                state["budget"] = _catalog_totals(active, catalog)
            story_serial._check_release(
                cfg.book_dir(book) / "commission.toml",
                "confirmed",
                **_release_fields(cfg, book, pin, active),
            )
        except (OSError, ValueError):
            state["released"] = False
        else:
            state["released"] = True
        return state


@_public
def inspect_book(book_id: str):
    _check_id(book_id)
    cfg = deployment.config()
    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        return _inspect(cfg, catalog, book_id)


def _snapshot(permit, meter, book):
    result = _inspect(permit.config, meter.ledger.db, book, permit)
    result["budget"] = _totals(permit, meter.ledger)
    return result


@_public
def register(
    request_id: str, outline: str, *, target_chars: int, viewpoint: str, form: str, output: Path
):
    """Local intake only. The frozen outline is the only submitted source."""
    with _session() as (permit, meter):
        cfg = permit.config
        _require(
            type(request_id) is str
            and re.fullmatch(r"[A-Za-z0-9一-鿿_-]{1,89}", request_id)
            and type(outline) is str
            and outline.strip()
            and type(viewpoint) is str
            and form in SERIAL_FORMS
            and type(target_chars) is int
            and target_chars > 0,
            "invalid_submission",
        )
        _check_output(cfg, output)
        studio = output.parent.parent
        studio.mkdir(mode=0o700, exist_ok=True)
        with TemporaryDirectory(dir=studio) as folder:
            source, listing = Path(folder) / "大纲.txt", Path(folder) / "清单.json"
            source.write_text(outline, encoding="utf-8")
            listing.write_text("[]", encoding="utf-8")
            result = intake.submit(
                cfg,
                _PREFIX + request_id,
                source,
                listing,
                output,
                target_chars=target_chars,
                form=form,
                viewpoint=viewpoint.strip() or None,
                runtime=meter.ledger.runtime,
            )
        return _snapshot(permit, meter, result["book_id"])


@_public
def release(book_id: str, *, confirmed: bool = False):
    """Record a separate, explicit release of these exact submitted bytes."""
    _require(confirmed is True, "confirmation_required")
    _check_id(book_id)
    with _session() as (permit, meter):
        cfg = permit.config
        with _registered(cfg, meter.ledger.db, book_id) as (db, meta, pin):
            story_serial._originals(db.connection, book_id, book_store(cfg, book_id), meta["files"])
            path = cfg.book_dir(book_id) / "commission.toml"
            fields = _release_fields(cfg, book_id, pin, permit)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as out:
                    for k, v in dict(fields, scope="confirmed").items():
                        out.write(f"{k} = {json.dumps(v, ensure_ascii=False)}\n")
                    out.flush()
                    os.fsync(out.fileno())
            story_serial._check_release(path, "confirmed", **fields)
        return _snapshot(permit, meter, book_id)


@_public
def advance(book_id: str, *, stage: str, chapter: int | None = None, confirmed: bool = False):
    """One native stage. Model probes, review, repair, and locks remain with their owners."""
    _require(confirmed is True, "confirmation_required")
    _check_id(book_id)
    _require(
        stage in _STAGES
        and (type(chapter) is int and chapter > 0 if stage == "E14" else chapter is None),
        "invalid_step",
    )
    with _session() as (permit, meter):
        before = _snapshot(permit, meter, book_id)
        _require(not before.get("budget", {}).get("report_due"), "report_required")
        _require(before["released"], "commission_not_released")
        _require((stage, chapter) == (before["next_stage"], before["next_chapter"]), "stale_step")
        options = dict(chapter=chapter) if stage == "E14" else {}
        if stage == "I02":
            options.update(limit=1)
        result = story_serial.run(
            permit.config,
            meter,
            book_id=book_id,
            permit=permit,
            release="confirmed",
            through=stage,
            send=True,
            **options,
        )
        after = _snapshot(permit, meter, book_id)
        if result.get("blocked"):
            after.update(blocked=result["blocked"], next_stage=None, next_chapter=None)
        return after


_ROLES = {
    "I01": "委托提取",
    "I02": "实体归并",
    "I03": "依据复核",
    "I04": "创作意图",
    "P01": "全书方案",
    "P02": "方案复核",
    "P03": "卷计划",
    "P07": "章计划",
    "P08": "执笔任务",
    "W04": "主笔候选",
    "V01": "章稿提取",
    "V02": "章稿审校",
    "V04": "返修候选",
    "V06": "语义复核",
    "F03": "收束计划",
    "F04": "终章复核",
    "F05": "定稿核验",
}


def _read(cfg, db):
    """Read only journal-selected, retained business replies and verified final frames."""
    book, c = db.identity.book_id, db.connection
    store = book_store(cfg, book)
    head = graph.head(c, book)
    chapters = [
        dict(
            number=p.chapter,
            title=p.title,
            text=store.read(p.version.text).decode("utf-8"),
            receipt_id=p.receipt,
        )
        for p in frames(c, store, head)
    ]
    drafts, materials = [], []
    if head.memory:
        memory = opening.planning(c, head)
        lines = [
            f"{r.id}. {r.state} · {r.category}　{r.name} {r.action} {r.content}"
            for r in memory.records
        ]
        materials.append(dict(title="开书记忆", text="\n".join(lines), receipt_id=memory.receipt))
    rows = c.execute(
        """SELECT t.task_id,t.result_ref,t.chapter,d.metadata,r.receipt_id
        FROM tasks t JOIN dispatch_replies d USING(book_id,task_id,result_ref)
        JOIN receipts r USING(book_id,task_id)
        WHERE t.book_id=? AND t.state='done' AND d.status='accepted'
        AND r.operation='dispatch' AND r.config_fingerprint=?
        AND json_extract(d.metadata,'$.context.purpose') IN ('summary','review','planning','writer')
        AND json_extract(d.metadata,'$.context.external_use') IS NULL
        ORDER BY r.receipt_id""",
        (book, cfg.fingerprint),
    )
    for task, ref, n, metadata, receipt in rows:
        key = RoundKey(**json.loads(metadata)["key"])
        if key.card not in _ROLES:
            continue
        raw = journal.selected(c, book, task, ref, key)
        title = f"{_ROLES[key.card]} · {key.card} · 回执 {receipt}"
        if key.card in ("W04", "V04"):
            _require(type(n) is int and n > 0, "restore_required")
            drafts.append(
                dict(number=n, title=f"第{n}章 · {title}", text=raw, receipt_id=str(receipt))
            )
        else:
            try:
                body = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
            except ValueError:
                body = raw
            materials.append(dict(title=title, text=body, receipt_id=str(receipt)))
    return dict(book_id=book, chapters=chapters, drafts=drafts, materials=materials)


@_public
def read_book(book_id: str):
    _check_id(book_id)
    cfg = deployment.config()
    with readonly(cfg.catalog_db, cfg.subject) as catalog:
        with _registered(cfg, catalog, book_id) as (db, _, _):
            return _read(cfg, db)
