"""Interactive dispatch. No generation on startup, navigation or process recovery."""

import os
import threading
from hashlib import sha256
from pathlib import Path

from .study import StudyLibrary
from .works import Works, exported, string


class Service:
    def __init__(self, root: Path, home: Path, live=False):
        self.home = home
        self.live = live and os.getenv("NOVEL_EXECUTION") == "live"
        self.works = Works(home)
        self.library = StudyLibrary(root, home)
        self.gate = threading.Lock()
        self.job = None
        self.cancel = threading.Event()
        self.current = None

    def detail(self, key):
        d = self.works.get(key)
        if d.get("registered") and d.get("status") == "执行中" and self.current != key:
            d["status"] = "待核对进度"
        return d

    def run(self, a):
        op = a["op"]
        if op == "home":
            ls = self.works.list()
            for d in ls:
                if d["status"] == "执行中" and d["id"] != self.current:
                    d["status"] = "待核对进度"
            return dict(books=ls, live=self.live, active=self.current)
        if op == "detail":
            return self.detail(a["id"])
        if op == "download":
            if a.get("fmt") not in ("txt", "docx"):
                raise ValueError("导出类型无效")
            return exported(self.works.get(a["id"]), a["fmt"])
        if op == "catalog":
            return self.library.catalog()
        if op == "search":
            keys = a.get("keys") or None
            if keys and (not isinstance(keys, list) or any(not isinstance(v, str) for v in keys)):
                raise ValueError("请重新选择书目")
            return self.library.search(string(a["q"], 250, required=True), keys, limit=12)
        if op == "read":
            if a["span"] not in ("passage", "chapter", "sequence"):
                raise ValueError("范围无效")
            result = self.library.read(string(a["hit"], 300), a["span"])
            if a.get("sha") and a["span"] == "passage" and result["sha256"] != a["sha"]:
                raise ValueError("学习材料已更新，请重新选读")
            return result
        if op == "import":
            return self.library.import_txt(
                string(a["title"], 65, required=True),
                string(a["text"], 32000000, required=True),
                string(a.get("author", ""), 60),
            )
        if op == "pause":
            if self.current != a["id"]:
                raise ValueError("没有该书的运行任务")
            self.cancel.set()
            return {"ok": True}
        if op in ("budget", "register", "release", "start", "sync"):
            if not self.live:
                raise ValueError("本地模式不会调用模型。正式创作请使用授权运行入口。")
            if not self.gate.acquire(blocking=False):
                raise ValueError("已有任务在运行，请等本步结束")
            try:
                return self.dispatch(a)
            finally:
                self.gate.release()
        return self.works.change(a, self.library)

    def update(self, key, **patch):
        with self.works.mutex:
            d = self.works.get(key)
            d.update(patch)
            return self.works.save(d)

    @staticmethod
    def check_binding(d, snap):
        if (
            snap["request_id"] != d["id"]
            or snap["outline_sha256"] != sha256(d["outline"].encode()).hexdigest()
            or snap["form"] != d["form"]
            or snap["target_chars"] != d["target"]
            or snap["viewpoint"] != d["view"]
        ):
            raise ValueError("委托与正式回执不一致，请核对受理记录。")

    def dispatch(self, a):
        from . import engine

        op = a["op"]
        try:
            if op == "budget":
                return engine.budget()
            d = self.detail(a["id"])
            key = d["id"]
            if d.get("archive"):
                raise ValueError("已归档的作品不会自动续写")
            if self.current:
                raise ValueError("请等待当前任务结束")
            if op != "sync" and (
                a.get("confirmed") is not True or a.get("revision") != d["revision"]
            ):
                raise ValueError("请重新核对本书和当前步骤")
            if op == "register":
                with self.works.mutex:
                    if (
                        d.get("registered")
                        or self.works.get(key)["revision"] != d["revision"]
                        or d["chapters"]
                    ):
                        raise ValueError("请使用未写正文、尚未受理的新委托")
                    snap = engine.register(
                        key,
                        d["outline"],
                        target_chars=d["target"],
                        viewpoint=d["view"],
                        form=d["form"],
                        output=self.home / "outputs" / key,
                    )
                    self.check_binding(d, snap)
                    return self.update(key, registered=True, snapshot=snap, status="已受理")
            if not d.get("registered"):
                raise ValueError("请先受理本书")
            bid = d["snapshot"]["book_id"]
            fresh = engine.inspect_book(bid)
            self.check_binding(d, fresh)
            if op == "release":
                snap = engine.release(bid, confirmed=True)
                return self.update(key, snapshot=snap, status="已核对委托")
            if op == "sync":
                return self.refresh(key, bid, fresh)
            if fresh.get("budget", {}).get("report_due"):
                raise ValueError("已达报告条件，请先核对费用并报告。")
            steps = a.get("steps")
            if type(steps) is not int or not 1 <= steps <= 36:
                raise ValueError("单次最多推进 36 步")
            if (
                not fresh["released"]
                or fresh["blocked"]
                or not fresh["next_stage"]
                or fresh["published"]
            ):
                raise ValueError("未放行、待核对或已结束。请先同步状态。")
            for k in ("next_stage", "next_chapter", "stage", "receipt_id"):
                if d["snapshot"][k] != fresh[k]:
                    raise ValueError("任务状态已变化，请先同步")
            self.cancel.clear()
            self.current = key
            self.update(key, status="执行中", message="")
            self.job = threading.Thread(
                target=self.work, args=(key, bid, fresh, steps), daemon=False
            )
            self.job.start()
            return self.detail(key)
        except engine.EngineError as exc:
            raise ValueError(str(exc)) from None

    def refresh(self, key, bid, snap, active=False):
        from . import engine

        self.check_binding(self.detail(key), snap)
        data = engine.read_book(bid)
        variants = {}
        for draft in data["drafts"]:
            variants.setdefault(draft["number"], []).append(draft)
        chapters = [
            dict(
                title=c.get("title") or f"第{c['number']}章",
                n=c["number"],
                state="正式锁定",
                body=c["text"],
                receipt=c["receipt_id"],
                versions=[
                    dict(title=v["title"], body=v["text"])
                    for v in variants.get(c["number"], [])
                    if v["text"].strip() != c["text"].strip()
                ],
            )
            for c in data["chapters"]
        ]
        return self.update(
            key,
            snapshot=snap,
            chapters=chapters,
            drafts=data["drafts"],
            materials=data["materials"],
            status="已结束"
            if snap["published"]
            else ("执行中" if active else ("待核对进度" if snap.get("blocked") else "等待推进")),
            message="已达费用报告条件。请先核对原账并报告，停止新派发。"
            if snap.get("budget", {}).get("report_due")
            else "",
        )

    def work(self, key, bid, snap, n):
        from . import engine

        try:
            for i in range(n):
                stage = snap["next_stage"]
                if self.cancel.is_set():
                    self.refresh(key, bid, snap)
                    break
                prev = snap
                snap = engine.advance(
                    bid,
                    stage=stage,
                    chapter=snap["next_chapter"] if stage == "E14" else None,
                    confirmed=True,
                )
                same = all(
                    prev[k] == snap[k]
                    for k in ("next_stage", "next_chapter", "receipt_id", "stage")
                )
                stop = (
                    i + 1 >= n
                    or self.cancel.is_set()
                    or same
                    or not snap["next_stage"]
                    or snap["published"]
                    or not snap["released"]
                    or snap.get("blocked")
                    or snap.get("budget", {}).get("report_due")
                )
                self.refresh(key, bid, snap, not stop)
                if stop:
                    break
        except engine.EngineError as exc:
            self.update(key, status="待核对进度", message=str(exc))
        except Exception:
            self.update(
                key, status="待核对进度", message="本步未核实，请先同步正式回执。不会自动重试。"
            )
        finally:
            self.current = None
