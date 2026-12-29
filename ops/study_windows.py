"""Local recall over complete reviewed editions. Addresses only, never a model send permit."""

import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import sumprod

from novel.core.rights import Action, Selection, Use, Window, authorize
from novel.core.rights.policy import require

from .encoder import Encoder, Reranker


@dataclass(frozen=True)
class Need:
    """A non-identifying question and two independent sets of retrieval cues."""

    question: str
    situation: str
    detail: str


# Retrieval questions only. These do not add story requirements or enter a writer message.
NEEDS = {
    "疏离": Need(
        "昔日亲近的人重逢却礼数周全，举止里流露生疏和克制。",
        "生疏 疏远 疏离 客气 见外 陌生 冷淡 久别",
        "以前 从前 当年 熟悉 称呼 行礼 低头 不再 身份",
    ),
    "动机": Need(
        "故意表现绝情，实际上是为了保护对方，隐瞒自己的难处。",
        "为了你 为了我 保护你 保护他 牵连 连累 不想让 瞒着 瞒住",
        "故意 瞒 骗 装作 假装 不知道 不能说 隐瞒 保密 离开",
    ),
    "辨认": Need(
        "旧识根据习惯和细节看出眼前的人身份有异。",
        "冒充 假扮 不是他 不是她 不是你 认出 身份 你是谁 假的",
        "习惯 语气 称呼 眼神 熟悉 动作 声音 一模一样 记得 以前",
    ),
    "误解": Need(
        "彼此因隐瞒而误解多年，直到重新交谈才知道对方受了多少委屈。",
        "误会 误解 冤枉 怨我 恨我 怪我 骗了我 怪你 委屈",
        "当年 原来 一直 这些年 那时候 以为 从来 真相 解释 为何",
    ),
    "揭晓": Need(
        "新证据让人恍然大悟，重新理解当初难以解释的举动。",
        "原来如此 恍然 明白了 终于知道 真相 这才知道 原来是 难怪",
        "当初 之前 所以 当年 那时 隐瞒 线索 因为 记得 那天",
    ),
    "重逢": Need(
        "相隔多年重新见到旧人，双方的记忆和心境已经不同。",
        "久别 重逢 好久不见 多年不见 久违 再次见到 再见到 再相见 不认识我",
        "记得 忘记 还记得 以前 当初 当年 如今 从前 这些年 眼眶 熟悉",
    ),
    "修复": Need(
        "伤害之后一方试着道歉和补偿，另一方仍难释怀。",
        "原谅 对不起 道歉 亏欠 补偿 愧疚 辜负 欠你",
        "沉默 摇头 低头 害怕 忘了 当年 对不起 没有 恨 再也",
    ),
    "选择": Need(
        "一个人明知有危险，仍选择留下或牺牲自己来救对方。",
        "为了救 救你 救我 保护你 不走 代价 牺牲 陪你 不后悔",
        "留下 不怕 代价 会死 一起 性命 愿意 活下去 值得 选择 放弃",
    ),
    "生活": Need(
        "共同生活中的习惯和细微动作展现家人之间的亲密。",
        "饭桌 筷子 盛饭 用膳 早膳 夹菜 吃饭 端着 碗里 一家人",
        "递给 嘱咐 妹妹 夫人 娘亲 女儿 妻子 孩子 父亲 笑着 母亲",
    ),
    "年月": Need(
        "以少数日常片段表现岁月流逝、孩子长大和亲人老去。",
        "多年后 年过去 十年 光阴 岁月 转眼 一晃 白发 苍老 年复一年",
        "长大 孩子 变化 年轻 记得 从前 女儿 老去 老人 依旧 皱纹",
    ),
    "送别": Need(
        "至亲生离死别之际，最后的对话和动作里藏着不舍。",
        "临终 最后一次 最后一眼 最后一面 临死 弥留 永别 气息 奄奄一息 闭上了眼睛",
        "握住 眼泪 流泪 眼眶 伸手 抱着 握紧 泪水 手掌 颤抖 一声",
    ),
    "回响": Need(
        "往事里的物件或约定再度出现，人物回应当初的承诺。",
        "约定 承诺 答应过 还记得 曾经说 还给你 信物 誓言 当初说",
        "当年 当初 那时 曾经 记得 还给 忘了 兑现 取出 手里 递给 怀里",
    ),
}


def _use(source, action):
    g = source.selection.grant
    return Use(source.reader.subject, source.reader.project, g.purpose, action)


def _check(source):
    g = source.selection.grant
    source.reader.authority.require_active((g,))
    for mode in (Action.SEARCH, Action.EMBED):
        authorize(g, _use(source, mode), source.selection.bounds, source.reader.now())


def _passages(catalog, offset, lines):
    """Overlapping paragraph blocks, with no crossing, truncation or dropped chapter tails."""
    pages = defaultdict(list)
    for i, text in enumerate(lines):
        if text.strip():
            pages[catalog.lines[offset + i - 1].chapter].append(i)
    for chapter, positions in pages.items():
        i = 0
        while i < len(positions):
            j = i
            left = positions[i]
            width = len(lines[left].removesuffix("\n"))
            while j + 1 < len(positions) and width < 220:
                j += 1
                width += len(lines[positions[j]].removesuffix("\n")) + 1
            right = positions[j]
            yield chapter, left, right
            if j + 1 == len(positions):
                break
            i += max(1, (j - i + 1) // 2)


def _lines(quote):
    # The catalog counts only paragraph content. Preserve CRLF/LF inside each citation.
    return re.findall(r"[^\r\n]*(?:\r\n?|\n|$)", quote)[:-1]


def _excerpt(lines, left, right):
    return "".join(lines[left : right + 1]).rstrip("\r\n")


def _range(lines, offset, left, right):
    text = _excerpt(lines, left, right)
    return dict(
        first=offset + left,
        start=0,
        last=offset + right,
        end=len(lines[right].rstrip("\r\n")),
        chars=len(text),
        sha256=sha256(text.encode()).hexdigest(),
    )


def _shortlist(source, needs):
    _check(source)
    s = source.selection
    cat = source.reader.package.directory(s.grant.catalog)
    offset = s.bounds.first
    lines = _lines(source.reader.prepare(_use(source, Action.SEARCH), (s,)).citations[0].quote)
    require(
        len(lines) == s.bounds.last - offset + 1
        and s.bounds.start == 0
        and s.bounds.end == cat.lines[s.bounds.last - 1].length,
        "study_alignment",
    )
    terms = {key: (q.situation.split(), q.detail.split()) for key, q in needs.items()}
    candidates = defaultdict(dict)
    ends = {}
    for chapter, left, right in _passages(cat, offset, lines):
        ends[chapter] = (ends.get(chapter, (left,))[0], right)
        text = _excerpt(lines, left, right)
        for key, (primary, secondary) in terms.items():
            a = sum(w in text for w in primary)
            if not a:
                continue
            b = sum(w in text for w in secondary)
            if not b:
                continue
            weight = (min(a, 3) * 2 + min(b, 4), min(text.count("“"), 3), a, b)
            previous = candidates[key].get(chapter)
            if not previous or weight > previous[0]:
                candidates[key][chapter] = (weight, left, right)
    first, last = min(ends), max(ends)
    require(len(ends) == last - first + 1, "missing_chapter")
    found = defaultdict(list)
    for key, group in candidates.items():
        selected = set()
        # Reserve a place in each third of the book before comparing by meaning.
        for ch, (weight, left, right) in sorted(group.items(), key=lambda p: p[1][0], reverse=True):
            band = 3 * (ch - first) // len(ends)
            if band in selected:
                continue
            selected.add(band)
            lo, hi = max(first, ch - 1), min(last, ch + 1)
            hit = dict(
                source_id=cat.source_id,
                version=s.grant.catalog,
                work=cat.work_id,
                volume=cat.lines[left + offset - 1].volume,
                chapter=ch,
                chapters=[lo, hi],
                anchors=weight[2],
                details=weight[3],
                matched_chapters=len(group),
                passage=_range(lines, offset, left, right),
                chapter_text=_range(lines, offset, *ends[ch]),
                sequence=_range(lines, offset, ends[lo][0], ends[hi][1]),
            )
            for window in ("passage", "chapter_text", "sequence"):
                row = hit[window]
                cat.check_window(Window(row["first"], 0, row["last"], row["end"]))
            found[key].append((hit, _excerpt(lines, left, right)))
    _check(source)
    return dict(
        source_id=cat.source_id,
        version=s.grant.catalog,
        chapters=len(ends),
        paragraphs=len(lines),
        nonblank=sum(not c.isspace() for t in lines for c in t),
    ), found


def search(sources, needs, *, encoder=Encoder, reranker=Reranker):
    """Full-text first, then local vectors and pair scoring. No raw text in results."""
    sources = tuple(sources)
    reports = []
    options = defaultdict(list)
    for source in sources:
        report, rows = _shortlist(source, needs)
        reports.append(report)
        for key, items in rows.items():
            options[key].extend(items)
    with encoder() as model:
        encoding = model.version
        for key, need in needs.items():
            for source in sources:
                _check(source)
            if options[key]:
                query, *passages = model.encode(
                    [need.question, *(text for _, text in options[key])]
                )
                for (hit, _), vector in zip(options[key], passages, strict=True):
                    hit["cosine"] = round(sumprod(query, vector), 6)
    ranked = {}
    with reranker() as model:
        for key, need in needs.items():
            for source in sources:
                _check(source)
            ranked[key] = []
            selected = []
            works = defaultdict(int)
            for hit, text in sorted(options[key], key=lambda pair: -pair[0]["cosine"]):
                if works[hit["version"]] < 2:
                    selected.append((hit, text))
                    works[hit["version"]] += 1
            if not selected:
                continue
            scores = model.score(need.question, tuple(("", text) for _, text in selected))
            for (hit, text), score in zip(selected, scores.items, strict=True):
                require(score.quote_end == len(text), "truncated_pair")
                hit["logit"] = round(score.logit, 6)
                ranked[key].append(hit)
            ranked[key].sort(key=lambda hit: -hit["logit"])
    for source in sources:
        _check(source)
    return dict(books=reports, encoder=encoding, reranker=model.version, actions=ranked)


def selection(source, hit, span="passage", *, catalog=None):
    """A batch caller may reuse the directory opened for this grant's catalog hash.

    The result is a locator only. Reader verifies the grant and original at use.
    """
    g = source.selection.grant
    require(
        g.catalog == hit["version"] and span in ("passage", "chapter_text", "sequence"),
        "wrong_edition",
    )
    row = hit[span]
    window = Window(row["first"], row["start"], row["last"], row["end"])
    require(source.selection.bounds.covers(window), "outside_selection")
    cat = source.reader.package.directory(g.catalog) if catalog is None else catalog
    cat.check_window(window)
    lo, hi = hit["chapters"] if span == "sequence" else (hit["chapter"], hit["chapter"])
    require(
        (cat.source_id, cat.work_id) == (hit["source_id"], hit["work"])
        and (cat.lines[window.first - 1].chapter, cat.lines[window.last - 1].chapter) == (lo, hi)
        and lo <= hit["chapter"] <= hi,
        "wrong_locator",
    )
    return Selection(g, window)


def reread(source, hit, span="passage"):
    """Reopen a candidate through Reader; private caller may inspect the exact citation."""
    chosen = selection(source, hit, span)
    reading = source.reader.prepare(_use(source, Action.READ), (chosen,))
    proof = reading.citations[0]
    require(
        proof.sha256 == hit[span]["sha256"] and len(proof.quote) == hit[span]["chars"],
        "changed_window",
    )
    return proof
