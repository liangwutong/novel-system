"""D01 paragraphs retain their local coordinates under stable global aliases."""

import json
import re
from dataclasses import dataclass, replace
from math import ceil

from novel.book.intake import Unit, paragraphs
from novel.core.material import Citation, Domain, RecordRef, Source, TextVersion
from novel.core.material.model import check
from novel.core.rights import Window
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.sqlite.sources import load

_INFO = "委托第1版。段号按本次材料清单编号。材料1是大纲，材料2起为附件1起。表头、邻段及关联附件只用于辨义。"
_LINK = re.compile(r"(附件|材料)\s*(\d{1,8})(?!\d)(?:\s*第\s*(\d{1,8})\s*段)?")


def scale_hint(text):
    return any(word in text for word in ("字", "篇幅", "短篇", "中篇", "长篇"))


def references(text):
    """Normalize explicit labels without mistaking an attachment index for a file number."""
    for kind, number, paragraph in _LINK.findall(text):
        if not paragraph and kind != "附件":
            continue
        file = int(number)
        n = int(paragraph) if paragraph else None
        name = f"{kind}{file}" + (f"第{n}段" if n is not None else "")
        material = file + 1 if kind == "附件" and file > 0 else file
        yield name, material, n


@dataclass(frozen=True, slots=True)
class Segment:
    file: int
    unit: Unit
    version: TextVersion
    citation: Citation | None
    context: tuple[int, ...]
    links: tuple[int, ...] = ()
    missing: tuple[str, ...] = ()

    @property
    def reserve(self):
        # Initial reply estimate per sentence/long clause plus its coverage row.
        size = len(self.citation.quote) if self.citation else 0
        return 32 + 300 * max(len(self.unit.sentences), ceil(size / 120))

    def read_window(self):
        """Bound an authorized reread to immediate nonempty neighbours in this file."""
        check(self.citation is not None, "no_read_anchor")
        lines = self.version.paragraphs
        n = self.unit.number
        first = n - 1 if n > 1 and lines[n - 2].start < lines[n - 2].end else n
        last = n + 1 if n < len(lines) and lines[n].start < lines[n].end else n
        return Window(first, 0, last, lines[last - 1].end - lines[last - 1].start)


def read(c, book, store):
    manifest = json.loads(
        c.execute("SELECT manifest FROM submissions WHERE book_id=?", (book,)).fetchone()[0]
    )
    rows = {}
    for file, _ in enumerate(manifest["files"], 1):
        version = load(c, store, Source(Domain.COMMISSION, book, file, 1))
        offset = len(rows)
        heading = ()
        for unit in paragraphs(c, version):
            n = unit.number
            p = version.paragraphs[n - 1]
            cite = version.excerpt(n, 0, n, p.end - p.start) if p.end > p.start else None
            if unit.kind == "heading":
                heading = (offset + n,)
            context = heading + tuple(offset + i for i in unit.headers + unit.subjects)
            rows[offset + n] = Segment(file, unit, version, cite, context)
    index = {(row.file, row.unit.number): i for i, row in rows.items()}
    for i, row in rows.items():
        if not row.citation:
            continue
        links, missing = [], []
        for name, file, n in references(row.citation.quote):
            if n is None and 1 <= file <= len(manifest["files"]):
                continue  # A file name alone is not permission to send the entire file.
            target = index.get((file, n))
            if target and rows[target].citation and rows[target].citation.quote.strip():
                links.append(target)
            else:
                missing.append(name)
        if links or missing:
            rows[i] = replace(row, links=tuple(links), missing=tuple(dict.fromkeys(missing)))
    return rows


def boundaries(rows, start, limit, *, dense=False):
    """Longest eligible whole items first, preferring a volume boundary on overflow."""
    used = 100
    ends = []
    section = []
    for i in range(start, len(rows) + 1):
        row = rows[i]
        # A dense outline often compresses several independent actions into one
        # sentence. This soft estimate only limits the requested output.
        reserve = row.reserve
        if dense and row.citation:
            reserve = max(reserve, 32 + 300 * ceil(len(row.citation.quote) / 15))
        used += reserve
        if used > limit:
            break
        nxt = rows.get(i + 1)
        if not nxt:
            return [i, *reversed(ends)]
        if nxt.file != row.file or nxt.unit.item != row.unit.item:
            ends.append(i)
            if nxt.unit.kind == "heading" or nxt.file != row.file:
                section.append(i)
    return list(dict.fromkeys([*reversed(section), *reversed(ends)]))


_ROLES = (
    "先按全书段号读懂开篇、转折和结局，再只提取责任段。相同人物跨身份、经历或时间线时，条件中保留原文的区分。"
    "原称会登记为动作主体，单人实施不列参与者合称。被动句辨施事与受事，省略主语先查上下文，不把对象当主语。"
    "内容写该动作的对象或命题，条件写角色、限制和其他必要关系。不同动作各带自己的对象。"
    "说者是消息来源。转述注明人物说法，听闻、采信、客观事实分别判断，否定只管本项动作。"
    "前史须在指定开篇前已经发生。开篇后才发生的指定情节和结局列未来硬要求。"
    "故事时间、揭示位置和知情者分清，后文披露不能让人物提前知道。"
    "交卷前将每项连读为谁在何时对谁做了什么，核对姓名、动作边界、时间和否定。"
    "动机、语气和细节保留原意，不把每个修饰语另列成任务。只交紧凑结果。"
)


def reading(manifest):
    data = json.loads(manifest)
    return data["reading"] if isinstance(data, dict) else None


def pack(rows, owned, book, *, guided=False, reading=None):
    own = set(owned)
    linked = {pos for i in own for pos in rows[i].links} - own
    near = {
        j
        for i, j in ((owned[0], owned[0] - 1), (owned[-1], owned[-1] + 1))
        if j in rows and rows[j].file == rows[i].file
    }
    # A row subject can in turn have a column header. Preserve the whole chain once.
    header = set()
    queue = list(own | linked | near)
    while queue:
        for n in rows[queue.pop()].context:
            if n not in own and n not in linked and n not in header:
                header.add(n)
                queue.append(n)
    if reading == "outline":
        # T02 orders I01 headers before the owned text and neighbours after it.
        # Keep outline order without duplicating any quote or adding attachments.
        context = set(range(1, len(rows[1].version.paragraphs) + 1)) - own
        linked -= context
        header -= context
        header.update(i for i in context if i < owned[0])
        near.update(i for i in context if i > owned[-1])
    near -= header | linked
    base = RecordRef(book, "委托", 1, 1)
    info = _INFO
    if reading:
        info += _ROLES
    if guided or reading:
        info += (
            "本次只登记责任段号" + "、".join(map(str, sorted(own))) + "。"
            "局部序号从1起，不是段号。各项引用整句，从句首到句末标点逐字照录，不含段标。"
            "同句拆出多项时每项重复完整引句，不截取逗号前后的半句。"
            "段落覆盖每个责任段一行，条目序号恰好列出引用该段的各项局部序号，不为邻段列行。"
            "示例只表示字段形式，不照抄示例值，不为示例构造关系。"
            "仅有明确的取值、差值或先于才填关联事项，数字端点只指本批条目。"
            "不明的文字填未说明。没有关联或问题时相应数组用[]。不推演后文。"
        )
    if any(rows[i].citation and scale_hint(rows[i].citation.quote) for i in own | header | linked):
        info += (
            "作品整体规模影响故事发展阶段、叙事方式与详略。只提用户明示的偏好，不编造阶段、情节、章数或字数。"
            "全书、卷、章、场景的预期篇幅一律列偏好，即使写严格、必须、不得超过或区间也不列硬要求或禁令。"
            "动作填预期篇幅，原称照录范围，独立字数未给范围才填全书。内容照录本项原话，保留范围、数字与语气，"
            "同句多项分别引完整原句。关联事项留空，不换算上下界。人物写信抄字等故事内条件仍按原意单列。"
        )
    blocks = [Block("委托版", info, base)]
    materials = []
    for slot, ids in (("责任段", own), ("表头", header), ("邻段", near), ("关联附件", linked)):
        if not ids and slot == "邻段":
            blocks.append(Block(slot, "无。", base))
        for i in sorted(ids):
            row = rows[i]
            n = row.unit.number
            cite = row.citation
            label = f"段号{i} 材料{row.file} 第{n}段"
            if reading == "outline" and row.file == 1 and i not in own:
                label += " 大纲背景，仅供辨义"
            if row.unit.kind == "cell":
                label += f" 表格单元{row.unit.item}"
                for name, refs in (("表头", row.unit.headers), ("同行主体", row.unit.subjects)):
                    if refs:
                        label += f" {name}段号" + "、".join(str(i - n + j) for j in refs)
            if i in own and row.missing:
                label += " 未定位" + "、".join(row.missing) + "。请在本段待回查中逐一写明这些编号。"
            materials.append((slot, i, row.file, n, row.version.paragraphs[n - 1].sha256))
            has_text = cite and cite.quote.strip()
            blocks.append(
                Block(
                    slot, label if has_text else label + "（空段）", RecordRef(book, "段标", i, 1)
                )
            )
            if has_text:
                blocks.append(Block(slot, cite.quote, cite))
    manifest = dict(reading=reading, materials=materials) if reading else materials
    return canonical(manifest), tuple(blocks)
