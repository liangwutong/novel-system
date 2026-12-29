"""A frozen round. The semantic validator never queries a store or spends a read."""

from bisect import bisect_left
from dataclasses import dataclass, field
from itertools import pairwise

from novel.core.material import RecordRef
from novel.core.rights import Grant, Reading, Selection, Window, authorize
from novel.core.rights.policy import require
from novel.library.evidence.checks import excerpts
from novel.library.read import Ref
from novel.library.read.windows import normalize
from novel.prompts.compile import Block, External
from novel.prompts.compile.model import canonical

from .protocol import Empty, Expand, Search, Stop


@dataclass(frozen=True, slots=True)
class Part:
    ref: Ref
    windows: tuple[Window, ...]
    avoid: tuple[str, ...] = field(repr=False)
    question: str = field(repr=False)
    stop: tuple[int, int] | None
    reason: str = field(repr=False)
    reading: Reading | None = field(repr=False)

    @property
    def long(self):
        return self.reading is None


@dataclass(frozen=True, slots=True)
class Result:
    identity: str
    parts: tuple[Part, ...]
    reason: str = field(repr=False)
    gaps: tuple[str, ...] = field(repr=False)


def bounds(w):
    return w.first, w.start, w.last, w.end


def ranges(items):
    windows = tuple(r.window() for r in items)
    require(all((a.last, a.end) <= (b.first, b.start) for a, b in pairwise(windows)), "range_order")
    return windows


def _locator(page):
    """Keep the catalog local. Show the coordinates needed to continue this exact read."""
    rows = page.directory

    def entry(i):
        c = rows[i]
        return c.volume, c.chapter, bounds(c.window), c.gap_before

    if len(rows) <= 24:
        return {"目录": [entry(i) for i in range(len(rows))]}

    # Directory windows are source coordinates, never chapter offsets or token indices.
    ends = [(c.window.last, c.window.end) for c in rows]
    focus = set()
    for w in (
        page.hit,
        page.target,
        *page.opened,
        *(w for jump in page.intervals for w in (jump.left, jump.right)),
    ):
        for point in ((w.first, w.start + 1), (w.last, w.end)):
            i = bisect_left(ends, point)
            if i < len(rows):
                focus.add(i)
    shown = set(focus)
    for i in sorted(focus):
        for j in (i - 1, i + 1):
            if 0 <= j < len(rows):
                shown.add(j)
    # All individual jumps and actually sent windows remain in the packet even with many steps.
    if len(shown) > 24:
        core = sorted(focus)
        shown = (
            set(core) if len(core) <= 24 else {core[i * (len(core) - 1) // 23] for i in range(24)}
        )
        shown.update(
            sorted({i for j in focus for i in (j - 1, j + 1) if 0 <= i < len(rows)} - shown)[
                : 24 - len(shown)
            ]
        )
    return {
        "目录": [entry(i) for i in sorted(shown)],
        "目录行数": len(rows),
        "许可目录首尾": [entry(0), entry(len(rows) - 1)],
        "局部定位": "仅列命中、目标、实发和跳读位置附近。省略处仍可据前后坐标申请扩读，首尾之间不保证连续授权。仅依次实发的原文可作依据。",
    }


class Frame:
    def __init__(self, reads, report, reader, use, display, dual):
        self.now = reader.now()
        self.follow = None
        self.q = reads.question
        self.report = report
        self.dual = dual
        self.pages = {p.ref.number: p for p in report.pages}
        self.grants = {}
        self.catalogs = {}
        self.opened = {}
        selections = []
        for n, p in self.pages.items():
            grant = display(reads.identity, p.ref)
            require(type(grant) is Grant and grant.catalog == p.ref.version, "missing_display")
            self.grants[n] = grant
            selections.extend(Selection(grant, w) for w in p.opened)
            source = p.reading.selections[0].grant
            edition = reads.resolve(reads.identity, p.ref.version, source.fingerprint)
            allowed = tuple(
                s.selection.bounds for s in reads.permit.sources if s.selection.grant == source
            )
            self.catalogs[n] = (edition.catalog, allowed)
        self.external = External(reader, use, tuple(selections)) if selections else None

    def plans(self):
        return ((p.ref, p.opened) for p in self.pages.values())

    def verified(self, answer, number, windows):
        cited = list(getattr(answer, "原段依据", ()))
        for pair in getattr(answer, "对读", ()):
            cited.extend((pair.选择依据, pair.后果依据))
        return windows, tuple(dict.fromkeys(p.window() for p in cited if p.候选号 == number))

    def bind(self, reading):
        # Only quote from the compiled DISPLAY packet. SEARCH supplies coordinates, not text.
        quotes = reading.citations if reading else ()
        require(
            quotes == tuple(c for p in self.pages.values() for c in p.reading.citations),
            "display_changed",
        )
        offset = 0
        for n, p in self.pages.items():
            self.opened[n] = [excerpts(c) for c in quotes[offset : offset + len(p.opened)]]
            offset += len(p.opened)

    def blocks(self, book, task, select, excluded, missing, revised):
        titles = []
        groups, versions = {}, {}
        for n, p in self.pages.items():
            titles.append(
                dict(
                    候选号=n,
                    同源组=groups.setdefault(p.group, n),
                    版本别号=versions.setdefault(p.ref.version, n),
                    命中=bounds(p.hit),
                    目标=bounds(p.target),
                    依次实发=[bounds(w) for w in p.opened],
                    **_locator(p),
                    跳读=[
                        (bounds(i.left), bounds(i.right), i.chapters, i.people) for i in p.intervals
                    ],
                )
            )
        rows = [
            (
                "匿名问题",
                ("定选" if select else "取材") + canonical(self.q.model_dump(exclude={"决定"})),
            ),
            (
                "候选与目录",
                "段号从1起，位置为段内码点，从0起含起不含止。范围顺序为起段、起点、止段、止点。目录列卷、章、范围、前方缺口。随后原文逐个对应依次实发，目录未读区只能提议连读。"
                + canonical(titles),
            ),
            ("排除范围", "已排除的候选号" + canonical(excluded)),
            (
                "缺口",
                canonical(
                    dict(
                        已改问=revised,
                        上轮所缺=missing,
                        剩余改问=self.report.queries,
                        剩余扩读=self.report.expansions,
                        候选=[(n, p.gaps) for n, p in self.pages.items()],
                    )
                ),
            ),
            ("余量", self._instruction(select)),
        ]
        return tuple(
            Block(slot, body, RecordRef(book, "选例", task, i), "anonymous")
            for i, (slot, body) in enumerate(rows, 1)
        )

    def _instruction(self, select):
        if not select:
            if self.report.stopped or not (self.report.queries or self.pages):
                return "本轮只能结束取材。"
            return (
                f"改问余{self.report.queries}，扩读余{self.report.expansions}。新问法只从问题前三项摘词，空格分开。原范围照录。"
                "命中只作定位。分清事情当场发生、后来回想和再次解释，按这次要学的部分取舍。若只见一句话，看不清谁先行动、谁如何回应，"
                "有余量和可用范围时，沿同一处境就近补读。遇到场景跳转、缺段或权限边界就停。只提新增范围，所缺简述疑问，勿引原文。"
            )
        pair = (
            "确需对读才取两书。两项按选段顺序交对读表，行动从可选行动中选，实际选择、代价和后续影响各摘自相应依据。"
            if self.dual
            else "限选一书。"
        )
        return (
            "定选关闭工具。取舍理由要回应眼前写法。按原顺序读，哪一处让读者改变了对人或事的看法，或产生了接着读的兴致？"
            "也可以是别的阅读感受。只凭已读原段说清这次回读有什么用，无须提炼成写作规则。"
            "同样能解题时优先比较叙述口气、关系积累和故事阶段相近的长篇。"
            "同题材也要核实人物处境与选择。跨题材时，取舍理由写清原段中哪一步可转用，"
            "把与本题不合的称谓、口气、制度或行为前提写入避用处。"
            "跨章或跨卷要分清亲历、转述与后证。跳读处若缺决定性的一步，标明缺口，不能假定关系已经改变。"
            "若只有事情相似、看不出写法对本题有帮助，缺了真正需要的前因与回应，或干扰大于帮助，"
            "可判无合适材料。有候选须列实读依据及缺口。选用时按原顺序给连读范围，每项至少一处实读原句，列缺口和须避用的内容。"
            "顺序从1起。无停读则位置给空列表、理由留空。点读问题只给一行或留空。单书对读给空列表。"
            + pair
        )

    def _proof(self, proof, windows=None):
        para, left, quote = proof.段号, proof.起点, proof.原句
        for excerpt in self.opened[proof.候选号]:
            if para not in excerpt:
                continue
            start, line = excerpt[para]
            local = left - start
            if local >= 0 and line[local : local + len(quote)] == quote:
                span = Window(para, left, para, left + len(quote))
                return windows is None or any(w.covers(span) for w in windows)
        return False

    def _choice(self, choice, evidence):
        n = choice.候选号
        windows = normalize(*self.catalogs[n], ranges(choice.连读范围))
        require(any(p.候选号 == n and self._proof(p, windows) for p in evidence), "no_support")
        require(
            not choice.点读问题
            or (choice.点读问题.strip() and len(choice.点读问题.splitlines()) == 1)
        )
        require(choice.停读理由.strip() if choice.stop else not choice.停读理由)
        if choice.stop:
            para, end = choice.stop
            require(
                any((w.first, w.start) < choice.stop < (w.last, w.end) for w in windows)
                and end <= self.catalogs[n][0].lines[para - 1].length,
                "bad_stop",
            )
        return windows

    def choose(self, answer):
        require(not self.pages or answer.原段依据, "missing_proof")
        require(all(self._proof(p) for p in answer.原段依据), "unknown_proof")
        if isinstance(answer, Empty):
            return ()
        require(sum(bool(c.stop) for c in answer.选段) <= 1, "multiple_stops")
        result = []
        for pos, c in enumerate(answer.选段, 1):
            require(c.顺序 == pos, "selection_order")
            result.append((c, self._choice(c, answer.原段依据)))
        if len(result) == 1:
            require(not answer.对读)
            return result
        require(self.dual and len(answer.对读) == 2, "comparison_closed")
        claims = []
        for (c, windows), pair in zip(result, answer.对读, strict=True):
            n = c.候选号
            require(n == pair.候选号 == pair.选择依据.候选号 == pair.后果依据.候选号)
            require(self._proof(pair.选择依据, windows) and self._proof(pair.后果依据, windows))
            require(len(set(pair.可选行动)) >= 2 and pair.实际选择 in pair.可选行动)
            require(
                any(
                    w.covers(
                        Window(
                            pair.选择依据.段号,
                            pair.选择依据.起点,
                            pair.后果依据.段号,
                            pair.后果依据.起点 + len(pair.后果依据.原句),
                        )
                    )
                    for w in windows
                )
            )
            require(
                pair.实际选择 in pair.选择依据.原句
                and pair.代价 in pair.后果依据.原句
                and pair.后续影响 in pair.后果依据.原句
            )
            claims.append((pair.实际选择, pair.代价, pair.后续影响))
        first, second = (self.pages[c.候选号] for c, _ in result)
        if (
            first.group == second.group
            or first.ref.version == second.ref.version
            or claims[0] == claims[1]
        ):
            return result[:1]
        return result

    def check(self, answer):
        try:
            if isinstance(answer, Search):
                q = self.q
                words = (q.眼前写法, q.关系与处境, q.需读范围.起, q.需读范围.止)
                return (
                    answer.原范围 == q.需读范围
                    and len(set(answer.排除项)) == len(answer.排除项)
                    and all(n in self.pages for n in answer.排除项)
                    and all(any(w in t for t in words) for w in answer.新问法.split())
                )
            if isinstance(answer, Expand):
                n = answer.候选号
                normalized = normalize(*self.catalogs[n], ranges(answer.范围))
                if self.follow:
                    ref, requested = self.follow
                    require(self.pages[n].ref == ref and requested == normalized, "wrong_refill")
                for window in normalize(*self.catalogs[n], self.pages[n].opened + normalized):
                    authorize(self.grants[n], self.external.use, window, self.now)
                return any(
                    not any(old.covers(w) for old in self.pages[n].opened) for w in normalized
                )
            if not isinstance(answer, Stop):
                self.choose(answer)
            return True
        except (ValueError, KeyError, IndexError):
            return False
