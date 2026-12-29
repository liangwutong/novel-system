"""Locate original I01 mentions; no normalized offset may be used to cut a quotation."""

from dataclasses import asdict, dataclass

from novel.book import extract
from novel.book.extract.materials import scale_hint
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .protocol import IDENTITY, REVISION, matches_endpoint, normalized, sole_mention

OUTLINE_LAYOUT = 7


@dataclass(frozen=True, slots=True)
class Mention:
    candidate: int
    mention: int
    paragraph: int
    start: int
    end: int
    spelling: str


@dataclass(frozen=True, slots=True)
class Inputs:
    rows: dict
    candidates: dict
    mentions: tuple[Mention, ...]
    questions: tuple
    sources: tuple[str, ...]
    outlines: frozenset[int] = frozenset()

    def whole(self, ids):
        return all(self.candidates[n].batch in self.outlines for n in ids)


def read(c, book, store):
    batches = extract.results(c, book)
    rows = extract.read(c, book, store)
    candidates = {i: v for i, v in enumerate((v for b in batches for v in b.candidates), 1)}
    return Inputs(
        rows,
        candidates,
        locate(rows, candidates),
        tuple(q for b in batches for q in b.questions),
        tuple(b.result_ref for b in batches),
        frozenset(
            n
            for (n,) in c.execute(
                """SELECT batch FROM extract_batches WHERE book_id=?
                   AND json_extract(manifest,'$.reading')='outline'""",
                (book,),
            )
        ),
    )


def locate(rows, candidates):
    """Resolve each candidate's literal mentions against its verified source spans."""
    occurrences = set()
    for i, v in candidates.items():
        word = v.item.原称与内容.原称
        for e, p in zip(v.evidence, v.item.段号与原句, strict=True):
            row = rows[p.段号]
            check((row.file, row.unit.number) == (e.local_id, e.paragraph), "wrong_evidence")
            cite = row.version.excerpt(e.paragraph, e.start, e.paragraph, e.end)
            check(cite.sha256 == e.sha256 and cite.quote == p.原句, "changed_evidence")
            if word == "未说明":
                continue
            cursor = 0
            while (at := cite.quote.find(word, cursor)) >= 0:
                occurrences.add((p.段号, e.start + at, e.start + at + len(word), word, i))
                cursor = at + 1
    aliases = {}
    mentions = []
    for n, left, right, name, i in sorted(occurrences):
        alias = aliases.setdefault((n, left, right), len(aliases) + 1)
        mentions.append(Mention(i, alias, n, left, right, name))
    return tuple(mentions)


def components(candidates):
    """Keep a bound and its explicit endpoints together even when they span attachments."""
    names, spelling, actions, local = {}, {}, {}, {}
    for n, candidate in candidates.items():
        local[candidate.batch, str(candidate.local_no)] = n
        body = candidate.item.原称与内容
        for s in (body.原称, body.动作, body.内容):
            if s != "未说明":
                key = normalized(s)
                names.setdefault(key, set()).add(n)
                catalog = spelling if s == body.原称 else actions
                catalog.setdefault(key, set()).add(n)
    neighbors = {n: set() for n in candidates}
    for n, candidate in candidates.items():
        for edge in candidate.item.关联事项:
            for label in (edge.首项, edge.次项):
                other = local.get((candidate.batch, label))
                neighbors[n].update((other,) if other else names.get(normalized(label), ()))
        for quote in candidate.item.段号与原句:
            text = normalized(quote.原句)
            for cue, catalog in ((IDENTITY, spelling), (REVISION, actions)):
                if cue.search(text):
                    for term, matches in catalog.items():
                        if term in text:
                            neighbors[n].update(matches)
        for j in neighbors[n].copy():
            neighbors[j].add(n)
    remaining = set(candidates)
    for start in sorted(candidates, key=lambda i: normalized(candidates[i].item.原称与内容.原称)):
        if start not in remaining:
            continue
        group = set()
        queue = [start]
        while queue:
            n = queue.pop()
            if n in remaining:
                remaining.remove(n)
                group.add(n)
                queue.extend(neighbors[n])
        yield tuple(sorted(group))


_RULES = (
    "候选号按本轮清单。关系目录中未换号的数字只指来源批次内局部序号。"
    "每组列全成员各自的原称、说者、段号与完整原句。保持不同可列单项。"
    "仅建议归并时保留一个有据候选号，暂待辨认不保留对象，明确修订按新、旧列编号且只保留新项，其余保留全部。"
    "同一候选只作一次身份判别，允许另作关联或修订。尚有歧义的逐项填未定项，未处理的只列编号。"
    "每条来源事项用关联两项要求单列双方和来源候选，事项序号从1起。"
    "首项和次项填候选号的十进制字符串，取值的次项和无法确定的量填未说明。差值按首项减次项。"
    "按说者、听者、场合、任期和同场互斥记录辨认。原称相同不能证明同一，归并须有两端和明示对应的引句。"
    "明确修订须引出旧动作或旧内容。未定项的可能所指列出候选号，未找到则留空。"
    "时间锚按原句填，无法确定填待查。无关列表留空。"
)


# A type-only example can populate mutually exclusive branches simultaneously.
# Keep one valid, explicitly fictitious record together with the field contract.
_SINGLE = {
    "关联": [
        {
            "候选号": [901],
            "决定": "保持不同",
            "保留对象": [901],
            "原称": [
                dict(
                    候选号=901,
                    原称="云栈",
                    类别="地点",
                    说者="未说明",
                    听者="未说明",
                    场合="未说明",
                    任期="未说明",
                    身份="未说明",
                    互斥候选=[],
                )
            ],
            "适用范围": "本段",
            "段号与引句": [dict(候选号=901, 段号=81, 引句="云栈建在山腰。")],
            "关系": [],
            "新旧编号": [],
        }
    ],
    "未定项": [],
    "未处理编号": [],
}


def directory_entry(owner, index, edge, batch, *, event_labels=False):
    def options(label):
        return [
            n
            for n, v in batch.items()
            if matches_endpoint(
                label, batch[owner], v, sequence=event_labels and edge.关系 == "先于"
            )
        ]

    return dict(
        来源候选号=owner,
        事项序号=index,
        来源事项=edge.model_dump(),
        首项可选=options(edge.首项),
        次项可选=options(edge.次项),
    )


def _positions(batch):
    """Summarize literal co-reference only where distinct spans share a spelling."""
    names = {}
    for n, candidate in batch.items():
        site = sole_mention(candidate)
        if site:
            names.setdefault(candidate.item.原称与内容.原称, {}).setdefault(site, []).append(n)
    hints = [
        "同名分处" + canonical(list(sites.values())) for sites in names.values() if len(sites) > 1
    ]
    if not hints:
        return ""
    return (
        "。".join(hints) + "。每个内层列表只表示这些候选号源自同一处称呼，不是归并决定。"
        "跨列表仅凭名称相同或叙事相邻不能归为同一对象，须引原文明示同一身份的依据。"
        "不同事项分别保留。身份关系不明且影响后续时暂待辨认，不推定为同一人或不同人。"
    )


def pack(book, inputs, ids, *, revision=1, event_labels=False):
    rows = inputs.rows
    base = RecordRef(book, "委托", 1, 1)
    check(revision in (1, 2, 3, 4, 5, 6, OUTLINE_LAYOUT), "wrong_layout")
    whole = revision == OUTLINE_LAYOUT and inputs.whole(ids)
    rules = _RULES
    if revision >= 2:
        rules += (
            "格式说明中的通用示例只展示类型。下列虚构单项演示字段归属，不属于委托，不得复制示例内容。"
            "列表无内容也必须保留空数组。例中只有一项，实际逐项判别，不能为省事全列未处理或一律保持不同。"
            + canonical(_SINGLE)
            + "本批全局候选号为"
            + canonical(ids)
            + "。只用这些编号。每条候选后紧跟的逐字引句与原句段号按次序配对，勿改用背景段落。"
            "原称数组逐项填原称与内容中的原称和说者，缺失属性填未说明，互斥候选不含自己。"
        )
    if revision >= 3:
        rules += (
            "同一人名下各项要求分别按事项保留，不能因共享称呼合并要求。判别人物身份时，同一段同一位置的唯一一次称呼可作为对应证据，须结合原句确认所指，合并身份仍逐条保留不同事实。"
            "多人合称不建成单个人物，未指明个体的共同经历按事项分别保留，身份不确定则暂待辨认。"
            "关系目录中来源事项保留原值。首项可选、次项可选已换为本轮候选号，核对原句再选，不能确定填未说明。"
            "逐条核对来源候选号与事项序号，不把关联当身份合并。暂待辨认的每名成员各填一条未定项，其他成员勿填。"
        )
    if any(scale_hint(p.原句) for n in ids for p in inputs.candidates[n].item.段号与原句):
        rules += (
            "篇幅偏好分别保留全书、卷、章、场景的范围及原话，不建立字数约束或正文时间锚。"
            "若原候选误列限字关系，按原候选号标为待查，交回原段核对。人物抄字等故事内条件仍依原文辨认。"
        )
    if whole:
        rules += (
            "重叠提及中附主大纲原序全文，仅供辨义。结合全文分辨叙述时间、同名称谓、转述及身份揭示，"
            "人物误信与已经发生的事实分开。只判断本批候选号，各号只引自己名下的逐字原句。"
            "远处背景不能补作身份桥梁、修订依据或新增关联；缺失的关键所指保留待辨。"
        )
    blocks = [Block("候选与原句", rules, base)]
    owned = set()
    directory = []
    batch = {n: inputs.candidates[n] for n in ids}
    for n, c in batch.items():
        item = c.item
        detail = item.model_dump(exclude={"段号与原句", "关联事项"})
        if revision >= 2:
            detail["来源批内序号"] = detail.pop("局部序号")
        detail.update(候选号=n, 批号=c.batch, 原句段号=[p.段号 for p in item.段号与原句])
        if revision >= 3:
            directory.extend(
                directory_entry(n, i, r, batch, event_labels=event_labels)
                for i, r in enumerate(item.关联事项, 1)
            )
        else:
            directory.append((n, [r.model_dump() for r in item.关联事项]))
        blocks.append(Block("候选与原句", canonical(detail), RecordRef(book, "委托候选", n, 1)))
        for proof, e in zip(item.段号与原句, c.evidence, strict=True):
            owned.add(proof.段号)
            version = rows[proof.段号].version
            cite = version.excerpt(e.paragraph, e.start, e.paragraph, e.end)
            blocks.append(Block("候选与原句", cite.quote, cite))
    if revision >= 4:
        # Index this batch only. Nearby mentions may be outside its decision scope.
        checklist = [(n, [p.段号 for p in c.item.段号与原句]) for n, c in batch.items()]
        reminder = (
            "本批核对表（全局候选号、原句段号列表）"
            + canonical(checklist)
            + "。同一句支持多项也逐号交代。所有关联组的候选号去重后与未处理编号不得重叠，合起来恰为表中全部候选号。"
            "暂待辨认组的每个候选号恰好一条未定项，可能读法非空。可能所指只列本批其他候选号。"
            "跨组复用同一候选的原称资料须一致，引句逐字保留标点。计划、愿望和要求不作已发生的事实。"
        )
        if revision >= 5:
            reminder += _positions(batch)
        if revision >= 6:
            reminder += (
                "先区分事项和身份。不同动作、条件、经历可以分别保持不同，这不代表认定为不同的人。"
                "“归为同一对象”只归并身份，类别须明确且一致，不能是事项、未说明或合称。"
                "同名仅凭同段、同一叙事主角不足以归并。须各引句唯一指向原文同一位置的称呼且上下文相容，"
                "或原句明说同一人、同一件等。没有明示桥梁就保留各项，确有身份歧义则暂待辨认。"
                "身份判别和明确修订组的关系一律用空数组。关系专指目录内的约束，不填人物关系。"
            )
            if directory:
                reminder += (
                    "再把关系目录逐条单列为决定“关联两项要求”的组。只有这类组关系非空。"
                    "每对来源候选号与事项序号仅填一次，关系种类照录。首项、次项只能从各自可选中核实，"
                    "没有选项或证据不足填未说明，不拿来源号代填。候选号和保留对象均列来源及确定的端点，"
                    "去重后可以只有来源自身，取值的次项填未说明。涉及待辨项的时间锚填待查。"
                )
            else:
                reminder += "本批没有来源事项，不建立关联两项要求组。"
        blocks.append(Block("候选与原句", reminder, base))
    blocks.append(Block("关系目录", canonical(directory), base))
    questions = [q.model_dump() for q in inputs.questions if q.段号 in owned]
    blocks.append(
        Block(
            "修订证据", "只认原文明示的新旧对应，不按先后覆盖。待回查" + canonical(questions), base
        )
    )
    names = {normalized(inputs.candidates[i].item.原称与内容.原称) for i in ids}
    overlaps = [
        asdict(m) for m in inputs.mentions if m.candidate in ids or normalized(m.spelling) in names
    ]
    blocks.append(
        Block("重叠提及", "仅处理清单内候选，跨组仅作辨义。提及位置" + canonical(overlaps), base)
    )
    # D02's complete reading covers file 1 only. Never follow links from added background.
    context = {i for i, row in rows.items() if row.file == 1} if whole else set()
    for n in owned:
        context.update(rows[n].context + rows[n].links)
        context.update(i for i in (n - 1, n + 1) if i in rows and rows[i].file == rows[n].file)
    for n in sorted(context | owned):
        row = rows[n]
        if row.citation and row.citation.quote.strip():
            blocks.append(
                Block(
                    "重叠提及",
                    f"段号{n} 材料{row.file} 第{row.unit.number}段",
                    RecordRef(book, "段标", n, 1),
                )
            )
            blocks.append(Block("重叠提及", row.citation.quote, row.citation))
    return tuple(blocks)
