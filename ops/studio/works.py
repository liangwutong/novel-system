"""Local working copies of imported manuscripts and user-created commissions."""

import io
import json
import os
import re
import secrets
import tempfile
import time
from threading import RLock

from novel.book import SERIAL_FORMS


def count(s):
    return sum(x.isalpha() or x.isdecimal() for x in s)


def string(s, size=100000, *, required=False):
    if (
        not isinstance(s, str)
        or len(s) > size
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", s)
    ):
        raise ValueError("内容过长或含有不可用字符")
    if required and not s.strip():
        raise ValueError("请填入必需内容")
    return s.strip()


def spec(data):
    t = string(data.get("title"), 65, required=True)
    n = data.get("target")
    if type(n) is not int or not 1 <= n <= 50000000 or data.get("form") not in SERIAL_FORMS:
        raise ValueError("请选择作品形式，填写预期字数")
    return dict(
        title=t,
        target=n,
        form=data["form"],
        view=string(data.get("view", ""), 180),
        outline=string(data.get("outline", ""), 500000, required=True),
    )


def split_txt(s):
    found = list(
        re.finditer(
            r"(?m)^[ \t　]*(?:第[零〇两一二三四五六七八九十百千万0-9０-９]+[章节回卷]|序章|尾声|番外|楔子|后记|Chapter\s+\d+)[^\n]{0,70}$",
            s,
            re.I,
        )
    )
    rows = []

    def add(title, body):
        rows.append(
            dict(
                n=len(rows) + 1,
                title=title,
                body=body.strip(),
                plan="",
                versions=[],
                state="本地导入",
            )
        )

    if not found:
        add("正文", s)
    else:
        if s[: found[0].start()].strip():
            add("卷首", s[: found[0].start()])
        for i, m in enumerate(found):
            add(
                m.group().strip(), s[m.end() : found[i + 1].start() if i + 1 < len(found) else None]
            )
    if len(rows) > 15000:
        raise ValueError("标题数量过多，请检查段落格式")
    return rows


def exported(d, fmt):
    lines = [(c["title"], c["body"]) for c in d["chapters"] if c["body"].strip()]
    if not lines:
        raise ValueError("尚无可导出的正文")
    if fmt == "txt":
        return (
            "《" + d["title"] + "》\n\n" + "\n\n".join(t + "\n\n" + s for t, s in lines)
        ).encode("utf-8-sig")
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt

    doc = Document()
    doc.core_properties.author = "中文网络小说自主创作系统"
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    doc.add_heading(d["title"], 0)
    for i, (title, text) in enumerate(lines):
        h = doc.add_heading(title, level=1)
        if i:
            h.paragraph_format.page_break_before = True
        for line in text.splitlines():
            if line.strip():
                p = doc.add_paragraph(line.strip()).paragraph_format
                p.first_line_indent = Pt(24)
                p.line_spacing = 1.65
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class Works:
    def __init__(self, home):
        self.folder = home / "books"
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.mutex = RLock()

    def get(self, key):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{20}", key):
            raise ValueError("作品不存在")
        return json.loads((self.folder / (key + ".json")).read_bytes())

    def save(self, d):
        if d.get("archive"):
            raise ValueError("已归档的作品只读")
        d["updated"] = int(time.time())
        d["revision"] = d.get("revision", 0) + 1
        with tempfile.NamedTemporaryFile("w", dir=self.folder, delete=False, encoding="utf-8") as p:
            json.dump(d, p, ensure_ascii=False)
            p.flush()
            os.fsync(p.fileno())
        os.replace(p.name, self.folder / (d["id"] + ".json"))
        return d

    def change(self, a, study):
        with self.mutex:
            op = a["op"]
            if op == "new":
                s = string(a.get("text", ""), 5000000)
                return self.save(
                    dict(
                        **spec(a),
                        id=secrets.token_hex(10),
                        chapters=split_txt(s) if s else [],
                        notes=[],
                        refs=[],
                        status="本地书稿" if s else "委托草案",
                    )
                )
            d = self.get(a["id"])
            if d.get("archive"):
                raise ValueError("已归档的作品不可更改")
            if a.get("revision") != d["revision"]:
                raise ValueError("内容已更新，请重新打开作品后再编辑")
            if op in ("spec", "edit") and d.get("registered"):
                raise ValueError("正式受理后请通过任务中心推进，原委托和章稿不可覆盖")
            if op == "spec":
                d.update(spec(a))
            elif op == "edit":
                n = a["index"]
                if type(n) is not int or not 0 <= n <= len(d["chapters"]):
                    raise ValueError("章次无效")
                item = dict(
                    n=n + 1,
                    title=string(a["name"], 90, required=True),
                    body=string(a["body"], 500000),
                    plan=string(a["plan"], 50000),
                    versions=[],
                    state="本地编辑",
                )
                if not item["body"] and not item["plan"]:
                    raise ValueError("请写入章务或正文")
                if n == len(d["chapters"]):
                    d["chapters"].append(item)
                else:
                    old = d["chapters"][n]
                    if any(item[k] != old[k] for k in ["title", "plan", "body"]):
                        item["versions"] = [
                            dict(
                                title=f"第 {len(old['versions']) + 1} 稿 · " + old["title"],
                                body=old["body"],
                                plan=old["plan"],
                            )
                        ] + old["versions"]
                        d["chapters"][n] = item
                d["status"] = "本地书稿"
            elif op == "memo":
                d["notes"].append(
                    dict(
                        name=string(a["name"], 60, required=True),
                        content=string(a["content"], 6000, required=True),
                        kind=string(a["kind"], 24, required=True),
                    )
                )
            elif op == "pin":
                if not any(r["id"] == a["hit"] for r in d["refs"]):
                    hit = study.read(string(a["hit"], 300, required=True))
                    d["refs"].append({k: hit[k] for k in ("id", "title", "heading", "sha256")})
            elif op in ("unpin", "forget"):
                group = d["refs" if op == "unpin" else "notes"]
                if type(a["index"]) is not int or not 0 <= a["index"] < len(group):
                    raise ValueError("条目已更新")
                group.pop(a["index"])
            else:
                raise ValueError("操作不支持")
            return self.save(d)

    def list(self):
        books = []
        for p in sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            books.append(self.get(p.stem))
        return [
            {
                **{k: d[k] for k in ("id", "title", "status", "form", "target", "view", "updated")},
                "archive": bool(d.get("archive")),
                "chars": sum(count(r["body"]) for r in d["chapters"]),
                "size": len(d["chapters"]),
            }
            for d in books
        ]
