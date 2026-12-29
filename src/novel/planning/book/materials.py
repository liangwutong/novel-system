"""Assemble private P01/P02 inputs from published, ordered, cited material."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from novel.book import STORY_UNIT, extract
from novel.core.material import RecordRef, Versions
from novel.core.material.model import check
from novel.memory import opening
from novel.planning.actions import length_rules
from novel.planning.comparison import Material, render_action
from novel.planning.scale import from_memory, guidance
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


@dataclass(frozen=True)
class Inputs:
    snapshot: Versions
    parent: int
    spec: dict
    plan: opening.Plan
    records: dict
    proof: dict
    rows: dict
    positions: dict
    groups: tuple
    basis: str

    @property
    def narrative(self):
        """Effective creative preferences never rewrite the signed layout or the manifest."""
        return from_memory(self.spec, self.plan)

    @property
    def required(self):
        limits = length_rules(self.plan)
        return [
            n
            for n, r in self.records.items()
            if r.kind in ("要求", "禁令") and r.state not in ("已替代", "待证") and n not in limits
        ]

    def paragraphs(self, record_id):
        return [
            self.positions[c.source.local_id, c.spans[0].paragraph] for c in self.proof[record_id]
        ]

    def group(self, index):
        span = self.groups[index]
        ids = [n for n in self.records if self.paragraphs(n)[0] in span]
        return dict(mode="batch", group=index, ids=ids)


def _groups(ranges, records, proof, positions):
    # Keep a multi-party paragraph intact. Within a D02 range, group by actor
    # (or by time for an unnamed subject); reattach unclassified paragraphs.
    anchors = {}
    for r in records.values():
        cite = proof[r.id][0]
        p = positions[cite.source.local_id, cite.spans[0].paragraph]
        anchors.setdefault(p, r.subject or r.story)
    for part in ranges:
        groups = {}
        key = anchors.get(part.start)
        for p in part:
            key = anchors.get(p, key)
            groups.setdefault(key, set()).add(p)
        yield from groups.values()


def specification(row):
    check(row and sha256(row["manifest"]).hexdigest() == row["input_sha256"], "opening_required")
    manifest = json.loads(row["manifest"])
    spec = {k: manifest[k] for k in ("target_chars", "chapters", "viewpoint", "choices")}
    if "form" in manifest:
        spec["form"] = manifest["form"]
    # Private disclosure evidence belongs only to the title review.
    spec["choices"].pop("presentation", None)
    spec["choices"].pop("title_rules", None)
    return spec


def read(c, book, store):
    row = c.execute(
        """SELECT b.*,m.plan_task,s.manifest,s.input_sha256 FROM memory_publications m
       JOIN book_snapshots b USING(book_id,snapshot_id)
       JOIN submissions s USING(book_id) WHERE m.book_id=? AND m.revision=1""",
        (book,),
    ).fetchone()
    spec = specification(row)
    s = Versions(*tuple(row)[:-3])
    plan = opening.planning(c, s)
    rows = extract.read(c, book, store)
    positions = {(r.file, r.unit.number): n for n, r in rows.items()}
    records = {r.id: r for r in plan.records}
    versions = {r.version.text.source: r.version for r in rows.values()}
    proof = {i: opening.evidence(c, store, s, i, versions=versions) for i in records}
    groups = tuple(
        range(a, b + 1)
        for a, b in c.execute(
            "SELECT first_no,last_no FROM extract_batches WHERE book_id=? ORDER BY batch", (book,)
        )
    )
    check([i for part in groups for i in part] == list(rows), "missing_paragraphs")
    groups = tuple(_groups(groups, records, proof, positions))
    basis = digest(
        [
            row["input_sha256"],
            plan.receipt,
            plan.intent.receipts,
            [i.note.model_dump() for i in plan.intent.items],
            [
                [asdict(v) for v in group]
                for group in (
                    plan.records,
                    plan.mentions,
                    plan.entities,
                    plan.grants,
                    plan.knowledge,
                    plan.conditions,
                )
            ],
            plan.choices,
            [[e.sha256 for e in v] for v in proof.values()],
        ]
    )
    return Inputs(s, row["plan_task"], spec, plan, records, proof, rows, positions, groups, basis)


def blocks(inputs, scope, turns):
    book = inputs.snapshot.book_id
    plan = inputs.plan
    mode = scope["mode"]
    review = mode == "book"
    ids = scope.get("ids", list(inputs.records))
    responsible = [n for n in inputs.required if n in ids]
    limits = length_rules(plan)
    spec = inputs.narrative
    spec = dict(
        spec,
        叙事规模=guidance(spec),
        结构="只有明确指定的总章数及结构是硬要求。按故事经历组织各卷和阶段，预计数量可随发展调整。卷章字数和范围均为偏好，不列入剧情行动或硬期限。",
    )
    if spec.get("form") == STORY_UNIT:
        spec["结构"] = (
            "独立故事按单卷交付，分卷草案仅设一个卷，从第1章写到本故事结束。"
            "在卷内安排不同阶段、时间跨度和场景，保留各阶段的行动和因果联系。"
            "遵守委托明确指定的章数，未指定则按叙事需要安排。预计字数不作硬期限。"
        )
    if spec.get("chapters") == 1:
        spec["组织"] = "全篇一个交付单元，按情节需要换场，连同结局一起规划。"
    if limits:
        spec["篇幅偏好"] = [
            dict(记录=r.owner, 范围=r.anchor, 原估计=[r.low, r.high]) for r in limits.values()
        ]

    def data(slot, value, *, source=None):
        record = (
            RecordRef(book, "全书轮", source, 1) if source else RecordRef(book, "开书记忆", 1, 1)
        )
        return Block(slot, canonical(value), record, scope="proposal" if source else "private")

    yield data(
        "范围",
        dict(
            层级="全书",
            模式=mode,
            开书收据=plan.receipt,
            规格=spec,
            责任记录=ids,
            分段说明="仅负责本段，保留跨段条件" if mode == "batch" else "按全部原要求反查",
        ),
    )
    focus = set()
    if mode == "main":
        focus.update(inputs.rows)
    elif mode == "batch":
        focus.update(inputs.groups[scope["group"]])
    elif scope.get("read"):
        for n in scope["read"]:
            focus.update(inputs.paragraphs(n))
    for n in tuple(focus):
        focus.update(inputs.rows[n].context)
        focus.update(inputs.rows[n].links)
    for n in sorted(focus):
        row = inputs.rows[n]
        if row.citation:
            yield data("委托", dict(段号=n, 材料=row.file, 缺件=row.missing))
            yield Block("委托", row.citation.quote, row.citation, scope="private")

    # Cross-part records follow their evidence, not the writer's selection.
    selected = set(ids) | limits.keys()
    intent_records = plan.intent_records
    anchors = {
        r.id
        for r in plan.records
        if r.category == "开场" or r.position in ("开篇", "终章", "第一章", "第1章")
    }
    for item in plan.intent.items:
        if set(item.note.限制范围).intersection(("开场", "结局")):
            anchors.update(intent_records[item.note.编号])
    selected.update(anchors)
    for rule in plan.conditions:
        if selected.intersection((rule.owner, rule.lhs, rule.rhs)):
            selected.update({rule.owner, rule.lhs, rule.rhs} - {None})
    ordered = sorted(selected, key=lambda n: (inputs.paragraphs(n)[0], n))
    if not ordered:
        yield data("委托", dict(范围="本段无登记事项"))
    for n in ordered:
        record = inputs.records[n]
        yield data(
            "委托", dict(记录=n, 性质=record.kind, 状态=record.state, 段号=inputs.paragraphs(n))
        )
        for cite in inputs.proof[n]:
            yield Block("委托", cite.quote, cite, scope="private")
    yield data(
        "意图",
        [
            dict(类别=i.category, 说明=i.note.model_dump(), 正式记录=intent_records[i.note.编号])
            for i in plan.intent.items
        ],
    )
    state = dict(
        实体=[asdict(e) for e in plan.entities],
        正式记录=[asdict(inputs.records[n]) for n in ordered],
        称谓=[asdict(m) for m in plan.mentions if m.record_id in selected],
        知情=[asdict(m) for m in plan.knowledge if m.record_id in selected],
        权限=[asdict(m) for m in plan.grants if m.record_id in selected],
        条件=[asdict(t) for t in plan.conditions if t.owner in selected],
    )
    yield data("前态" if review else "开场", state)
    if review:
        source = scope["source"]
        turn = turns[source - 1]
        plan_data = turn.value
        yield data("候选", plan_data.model_dump(), source=source)
        yield data(
            "修改边界",
            dict(
                行动={
                    str(i): a.可改范围.model_dump() for i, a in enumerate(plan_data.actions(), 1)
                },
                只核验="要求按正式号，行动按卷内顺序贯穿全书从1编号，待决项另从1编号。原句和计划落点依次照取要求的原句和行动、行动的描述和简称、未决项的内容和适用范围。禁令仍列要求。核对保留边界与场合、受众和指定见证要求，不能用收件人代替见证人。可采用时处理范围内四项列表均须为空。",
                分卷="如具体情节缺口确需重分章卷，逐一列出直接受影响的行动号和要求号。不得仅因字数偏离预计退回。",
            ),
        )
        if scope.get("diagnose"):
            yield data(
                "修改边界",
                "本轮只核查待算原因，不得批准。使用条件指行动所依赖的前项结果上另写的条件。"
                "逐项核对哪些是前项已承诺的结果，哪些还要安排实际后果。"
                "若属可修的计划缺口，将相应行动判缺口，结论给定点改计划，"
                "受影响行动包括需补后果的前项和引用它的后项，指明如何保留依赖。"
                "涉及未知事实则待补证。不要把未来条件视为已发生。",
            )
        if turn.scope["mode"] == "replan":
            prior = turns[turn.scope["source"] - 1]
            if prior.decision["next"] == "pending":
                yield data(
                    "修改边界",
                    dict(
                        复核="按原前提逐项核对修订案。必须保留先后关系，原条件须由相应前项结果覆盖。遗漏或弱化判缺口。",
                        原前提=[
                            (a.行动.简称, d.引用, d.条件)
                            for a in prior.value.actions()
                            for route in a.前提
                            for d in route
                            if d.条件 != "无"
                        ],
                    ),
                    source=turn.scope["source"],
                )
        yield data("依赖试算", turn.decision["trial"], source=source)
        return
    if mode == "merge":
        for k, t in enumerate(turns, 1):
            yield data(
                "分段计划", dict(责任记录=t.scope["ids"], 分段稿=t.value.model_dump()), source=k
            )
    if mode == "replan":
        source = scope["source"]
        yield data("条件", turns[source - 1].value.model_dump(), source=source)
        if turns[source - 1].decision["next"] == "pending":
            yield data(
                "条件",
                "仅修复点名的未来前提。每个前提组及引用逐字保留。若是前一行动应实现的后果，"
                "把具体后果落实到被引用结果的完成标准，保留已有标准。已包含的无需重复。"
                "此时依靠结果引用保证先后，引用的条件字段填无。独立的实际使用限制必须照留。"
                "原定全书方向、分卷、起点、经历、交接、私有安排、未决项和要求落实表均照录。",
            )
        yield data(
            "条件",
            dict(
                修改界限=turns[-1].value.处理范围.model_dump(),
                保留=(
                    "交回完整方案。保留全部行动简称和原顺序，要求号、原句、公开范围及顺序不变。"
                    "只改点名的行动、落实行及对应行动，保留其余安排。"
                ),
                分卷=(
                    "确需重分章卷时，只能调整连续一段，段内每卷须有行动且所有行动号均在受影响行动中。"
                    "不得增删行动或挪动段外的卷章。按原要求核对准备位置和期限，卷章连续。"
                    "明确指定的总章数不变。"
                ),
            ),
            source=len(turns),
        )
    else:
        yield data(
            "条件",
            dict(
                全书要求目录=inputs.required,
                保持="明示设定、终点和先后关系不可更改。拟议不作事实。",
            ),
        )
    yield data(
        "责任清单",
        dict(
            要求与禁令=responsible,
            起止原话=[q.quote for n in ordered if n in anchors for q in inputs.proof[n]],
            落实="执行者、对象和交接方式不得替换。结果动作照录记录的action，明确对象的原称写入行动描述和完成标准，明确亲手、公开、亲见等限制写入行动描述和保留边界，固定场合写入对应结果。非交接结果的指定见证人列入受众，交接的受众只列收件人。",
            其余="留白可构思，未决条件单列。",
        ),
    )


def material(candidate, inputs):
    p = candidate.proposal
    lines = [p.全书方向]
    for v in p.分卷草案:
        lines.extend((v.起点, v.经历, v.交接))
        lines.extend(render_action(a) for a in v.关键行动)
    lines.extend(x.适用范围 + "。" + x.内容 for x in (*p.私有安排, *p.未决项))
    body = "\n".join(" ".join(x.splitlines()) for x in lines)
    quotes = tuple(dict.fromkeys(c.quote for cites in inputs.proof.values() for c in cites))
    return Material(
        inputs.snapshot.book_id,
        inputs.snapshot,
        "全书",
        candidate.graph.version,
        candidate.digest,
        body,
        p.actions(),
        quotes,
    )
