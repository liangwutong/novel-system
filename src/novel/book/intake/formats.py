"""Read the principal Word story in document order, or the local PDF text layer."""

import codecs
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from docx import Document as open_word
from docx.text.paragraph import Paragraph


class InputError(ValueError):
    """No user text, path, parser diagnostics or model transcript crosses the CLI."""

    def __init__(self, code: str, index: int | None = None, page: int | None = None):
        self.code, self.index, self.page = code, index, page
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class Line:
    location: str
    item: int
    kind: str = "paragraph"
    headers: tuple[int, ...] = ()
    subjects: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Document:
    name: str
    original: bytes = field(repr=False)
    text: bytes = field(repr=False)
    extractor: str
    lines: tuple[Line, ...] = field(default=(), repr=False)

    @property
    def locations(self):
        return tuple(line.location for line in self.lines) or None


def _word(data, index):
    word = open_word(BytesIO(data))
    # iter_inner_content covers the main story. Never silently drop a conditional
    # clause in unresolved edits, text boxes, nested tables or embedded objects.
    if word.element.body.xpath(
        ".//w:ins|.//w:del|.//w:sdt|.//w:drawing|.//w:pict|.//w:object|.//w:altChunk|.//w:tc//w:tbl"
    ):
        raise InputError("word_review_required", index)
    text, lines = [], []
    item = table = 0

    def emit(value, location, kind, headers=(), subjects=()):
        for part, content in enumerate(value.split("\n"), 1):
            text.append(content)
            lines.append(Line(f"docx:{location}:{part}", item, kind, headers, subjects))

    for pos, block in enumerate(word.iter_inner_content(), 1):
        if isinstance(block, Paragraph):
            item += 1
            style = block.style.name
            kind = (
                "heading"
                if style.startswith(("Heading", "Title", "标题"))
                or block._p.xpath("./w:pPr/w:outlineLvl")
                else "paragraph"
            )
            emit(block.text, f"{kind}:{pos}", kind)
            continue
        table += 1
        # The same XML cell occurs in each covered grid position. Emit it once
        # and retain the originating paragraph numbers for later rows and columns.
        cells = {}
        heads = {}
        for r, row in enumerate(block.rows, 1):
            header = r == 1 or bool(
                row._tr.xpath("./w:trPr/w:tblHeader[not(@w:val='0' or @w:val='false')]")
            )
            subject = ()
            for col, cell in enumerate(row.cells, 1 + row.grid_cols_before):
                key = cell._tc
                if key not in cells:
                    item += 1
                    start = len(lines) + 1
                    titles = tuple(
                        dict.fromkeys(
                            n for c in range(col, col + cell.grid_span) for n in heads.get(c, ())
                        )
                    )
                    for p, para in enumerate(cell.paragraphs, 1):
                        emit(para.text, f"cell:{table}:{r}:{col}:{p}", "cell", titles, subject)
                    cells[key] = tuple(
                        n for n in range(start, len(lines) + 1) if text[n - 1].strip()
                    )
                refs = cells[key]
                if header:
                    heads[col] = tuple(dict.fromkeys((*heads.get(col, ()), *refs)))
                elif col == 1:
                    subject = refs
    return text, lines


def _poppler(tool, args, data, index):
    executable = shutil.which(tool, path=os.defpath + ":/opt/homebrew/bin:/usr/local/bin")
    if not executable:
        raise InputError("pdf_reader_unavailable", index)
    result = subprocess.run(
        [executable, *args],
        input=data,
        capture_output=True,
        timeout=30,
        env={"LC_ALL": "C"},
        check=True,
    )
    return result.stdout.decode("utf-8")


def _pdf(data, index):
    meta = _poppler("pdfinfo", ["-"], data, index)
    pages = int(re.search(r"^Pages:\s+(\d+)", meta, re.M)[1])
    raw = _poppler("pdftotext", ["-layout", "-enc", "UTF-8", "-", "-"], data, index)
    values = raw.removesuffix("\f").split("\f")
    if pages != len(values):
        raise InputError("pdf_page_missing", index, min(pages, len(values)) + 1)
    text, lines = [], []
    for page, value in enumerate(values, 1):
        if not value.strip() or re.search(
            r"[\x00-\x08\x0e-\x1f\ufffc\ufffd\ue000-\uf8ff]|\(cid:\d+\)", value
        ):
            raise InputError("pdf_page_review", index, page)
        for n, part in enumerate(value.splitlines(), 1):
            text.append(part)
            lines.append(Line(f"pdf:{page}:{n}", len(lines) + 1))
    return text, lines


def decode(name, data, index):
    suffix = Path(name).suffix.casefold()
    if suffix in (".docx", ".pdf"):
        fmt = suffix[1:]
        try:
            parts, lines = (_word if fmt == "docx" else _pdf)(data, index)
            body = "\n".join(parts) + "\n"
        except InputError:
            raise
        except Exception:
            # XML, archive and local process exceptions may embed untrusted text.
            body = None
        if not body or not body.strip():
            raise InputError(f"invalid_{fmt}", index)
        return Document(name, data, body.encode(), fmt + "-v1", tuple(lines))
    text = data.removeprefix(codecs.BOM_UTF8)
    value = text.decode()
    if not value.strip() or re.search(r"[\x00-\x08\x0e-\x1f]", value) or value.startswith("%PDF-"):
        raise InputError("invalid_text", index)
    return Document(name, data, text, "utf8-v1")
