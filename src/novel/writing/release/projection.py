"""D13. Rebuild the P08 and W04 inputs in one read snapshot; neither grants permission to send."""

import json
import re
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import Literal

from pydantic import Field

from novel.book import intent
from novel.book.extract.protocol import Text
from novel.book.resolve.protocol import normalized
from novel.core.material import RecordRef
from novel.core.material.model import check, number
from novel.gateway.schema import StrictModel
from novel.memory import opening
from novel.memory.opening.model import UNKNOWN
from novel.memory.opening.query import _visible_lines, readable
from novel.planning import bounds, scale
from novel.planning.actions.routes import select
from novel.planning.actions.terms import UNSET, compatible_method
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.workflow import graph


class Assignment(StrictModel):
    给主笔的任务: Text = Field(
        description="保留起点原句、视角称呼、必要动作与每项完成标准、消息对象和停点。根据本场作用和作品规模，用一两句说清最值得展开的选择及可略过的经历，写清物件的去向、谁能知道什么。只用获准事实，给行文留余地，勿规定正文字数或按进度催写。"
    )


class Missing(StrictModel):
    材料不足: Literal[True]
    缺项: list[Text]


_INTERNAL = re.compile(
    r"[\x00-\x08]|(?:实体|记录|要求号|任务号|材料号|附件|上案|拟议人物|候选|[amr]|p0|w0)\s*[:：]?\s*\d|待决项|私有披露|私有依据|[a-z]:[\\/]|(?:\.txt|\.docx?|\.pdf)\b"
)
_QUOTA = re.compile(
    r"(?:正文|本场|本章|篇幅|字数)(?:必须|限|控制在|至少|至多|正好|不得超过|不得少于|写满|写足)+[零〇一二三四五六七八九两十百千万亿\d,至到-]+字"
)
_COMPACT = re.compile(r"[\s，。,.！!？?：:、；;‘’“”\"'（）()【】_\-]+")


def _key(s):
    return _COMPACT.sub("", normalized(s))


def _safe(s, hidden):
    text = _key(s)
    return bool(text) and not _INTERNAL.search(normalized(s)) and not any(w in text for w in hidden)


@dataclass(frozen=True, repr=False)
class Projection:
    blocks: tuple[Block, ...]
    writer_blocks: tuple[Block, ...]
    viewpoint: str
    minimum: int
    maximum: int
    start: str
    stop: str
    freedom: str
    basis: str
    limits: str
    anchors: tuple[str, ...]
    hidden: tuple[str, ...]
    mandatory: tuple[str, ...]
    viewpoint_changed: bool = False

    def accept(self, value):
        if isinstance(value, Missing):
            return bool(value.缺项) and all(_safe(x, self.hidden) for x in value.缺项)
        if not isinstance(value, Assignment):
            return False
        s = value.给主笔的任务
        text = _key(s)
        if (
            not compatible_method(self.limits, s)
            or not _safe(s, self.hidden)
            or not all(a in text for a in self.anchors)
        ):
            return False
        if text.find(_key(self.start)) > text.rfind(_key(self.stop)):
            return False
        if any(
            prefix + word in text
            for word in self.mandatory
            for prefix in "不要 不许 不得 未能 没有 不能 无需 不必 避免 不要让 不让 不能让 禁止".split()
        ):
            return False
        return not _QUOTA.search(text)


def _switched(previous, current, chain=None):
    """Use verified viewpoint keys locally, never a change of spelling or a private quote."""
    if previous == current:
        return False
    modes = ("旁观", "全知")
    if previous in modes or current in modes:
        return True
    if chain is not None:
        before, after = chain.entity(previous), chain.entity(current)
        return before in chain._people and after in chain._people and before != after
    # Proposals in a still-unlocked branch can refer to the same person.
    return previous.startswith("实体") and current.startswith("实体")


def _speaker_names(records, visible, carried=()):
    """Record.name denotes the present spelling, never a canonical entity name."""
    spellings = {}
    for entity, label in carried:
        spellings.setdefault(entity, set()).add(label)
    for i, q in visible.items():
        r = records[i]
        for entity, label in ((r.subject, r.name), (r.target, r.content)):
            if entity and label != UNKNOWN and label in q.quote:
                spellings.setdefault(f"实体{entity}", set()).add(label)
    return {key: next(iter(labels)) for key, labels in spellings.items() if len(labels) == 1}


def _names(people, key):
    if key in ("读者", "旁观", "全知"):
        return key
    if key.startswith("拟议") and ":" in key:
        return key.partition(":")[2]
    check(key in people and list(people.values()).count(people[key]) == 1, "unresolved_address")
    return people[key]


def _messages(scene, approved, people, context, records, proofs, c, snapshot, task, known=()):
    names = []
    for msg in scene.新消息:
        recipients = tuple(_names(people, t) for t in msg.听者)
        check(recipients and msg.来源 in scene.候选材料号, "recipient_required")
        check(
            context.listener == UNKNOWN or set(recipients) - {"读者"} <= {context.listener},
            "wrong_listener",
        )
        if msg.来源 in approved.records:
            n = approved.records[msg.来源]
            r = records[n]
            check(
                msg.来源.startswith("M")
                and len(proofs[n]) == 1
                and proofs[n][0].quote == msg.可说范围,
                "message_not_evidenced",
            )
            for target in recipients:
                target_scene = replace(context, records=(n,), listener=target)
                allowed = _visible_lines(
                    c, snapshot, target_scene, task, first=r.visible_at == approved.chapter
                )
                check(
                    any(row.text == msg.可说范围 and row.name == r.name for row in allowed),
                    "message_forbidden",
                )
            source = r.speaker_name if r.speaker_name != UNKNOWN else "现场所见"
            occasion = context.occasion if context.occasion != UNKNOWN else "本场"
        else:
            a = approved.graph.actions[int(msg.来源[1:])]
            matched = [
                item
                for item in a.预期结果
                if msg.可说范围 == item.完成标准 and set(msg.听者) - {"读者"} <= set(item.受众)
            ]
            check(len(matched) == 1, "wrong_listener")
            source = "、".join(_names(people, x) for x in a.执行者)
            occasion = matched[0].场合
            check(
                context.speaker in (UNKNOWN, source) and context.occasion in (UNKNOWN, occasion),
                "wrong_announcement",
            )
        for repeat in (False, True):
            labels = "、".join(x for x in recipients if ((x, msg.可说范围) in known) == repeat)
            if labels:
                names.append((source, labels, occasion, msg.可说范围, repeat))
    return names


def _surface(records, visible, plan, approved, manifest, public, *, trial, carried=()):
    # Never hand private constraints to the writer as a list of things not to mention.
    hidden = {item["name"] for item in manifest["files"]}
    scale_terms = set()
    restricted = []
    for r in records.values():
        if r.id in visible or r.id in approved.position.requirements or r.state == "已替代":
            continue
        restricted.append((r.name, r.action, r.content, r.disclosure))
        # Keep matching words from other records private, even for identical spellings.
        terms = scale_terms if any(scale.preference(r)) else hidden
        for part, guard in ((r.name, terms), (r.content, terms), (r.speaker_name, hidden)):
            if part != UNKNOWN and part not in public and part not in carried:
                guard.add(part)
        # Reusing a spelling does not make the opening ownership claim current.
        if r.action == "持有" and (r.name in carried or r.content in carried):
            hidden.add(r.name + r.action + r.content)
    private = [d.model_dump() for d in approved.position.volume.proposal.私有披露安排]
    hidden.update(item["命题"] for item in private)
    projected = approved.position.volume.proposal.预期卷末
    future = (*projected.阶段结果, *projected.未完目标, *projected.后续可用条件)
    assigned = {r.完成标准 for a in approved.graph.actions.values() for r in a.预期结果}
    hidden.update(
        t for t in future if t not in assigned and t not in public and t not in ("无", UNKNOWN)
    )
    hidden.update(
        x.待写项 for x in approved.proposal.后续保留事项 if x.待写项 not in ("无", UNKNOWN)
    )
    hidden.update(q.question for q in approved.questions)
    # Short preferences have their own visibility grant. Internal interpretations do not.
    duty = [a.行动.描述 for a in approved.position.actions]
    basis = canonical(
        dict(
            私有披露=private,
            未证实的卷末=projected.model_dump(),
            当前卷行动=duty,
            当前章的原始构想=[a.行动.描述 for a in approved.graph.actions.values()],
            未放行原称与命题=restricted,
            记忆版=plan.receipt,
            章计划摘要=approved.digest,
            **({"试写许可": approved.receipt} if trial else {"章采用收据": approved.receipt}),
        )
    )
    return tuple(sorted({_key(t) for t in hidden if _key(t)})), basis, scale_terms


def _actions(
    approved, scene_data, people, records, proofs, visible, *, grouped=False, selected=None
):
    # A standalone projection uses the same guard as a full release.
    if selected is None:
        selected = select(approved, scene_data.候选材料号, visible)
    mandatory = []
    actions = []
    changes = []
    places = []
    limits = []
    glossary = []
    anchors = []
    for i, a in approved.graph.actions.items():
        if grouped and f"A{i}" not in scene_data.候选材料号:
            continue
        check(f"A{i}" in scene_data.候选材料号, "wrong_action")
        check(not approved.graph.routes[i] or i in selected, "missing_premise")
        actors = [_names(people, k) for k in a.执行者]
        glossary.extend(actors)
        anchors.extend(actors)
        who = "、".join(actors)
        if not a.可改范围.办法:
            quoted = any(
                a.行动.描述 == q.quote
                for n, items in proofs.items()
                if n in visible or n in approved.position.requirements
                for q in items
            )
            # A binding method may already be this scene's public rule. Never
            # expose a private rationale or use a plan to rewrite a user duty.
            rule = a.可改范围.保留边界
            in_rule = _key(rule) not in UNSET and rule == a.行动.描述
            self_planned = not any(ref.startswith("要求") for ref in a.依据)
            check(quoted or (self_planned and in_rule), "method_needs_evidence")
            if not in_rule:
                actions.append(a.行动.描述)
        for out in a.预期结果:
            objects = out.对象 or a.对象
            names = [_names(people, k) for k in (*objects, *out.受众)]
            glossary.extend(names)
            anchors.extend([*names, out.动作, out.完成标准])
            targets = "、".join(names[: len(objects)])
            audience = "、".join(names[len(objects) :])
            involving = "，对象为" + targets if targets else ""
            if audience:
                label = "接收方" if out.动作 in ("交给", "交付", "交出", "归还") else "受众"
                involving += f"，{label}为{audience}"
            site = "" if out.场合 in UNSET else f"在{out.场合}"
            actions.append(
                f"{who}{site}完成“{out.动作}”{involving}，实际结果须达到“{out.完成标准}”"
            )
            mandatory.append(_key(out.完成标准))
            if site:
                places.append(out.场合)
        changes.append(a.可改范围.可变处 if a.可改范围.办法 else "动作细节和叙述节奏")
        if a.可改范围.保留边界 not in (UNKNOWN, "无"):
            limits.append(a.可改范围.保留边界)
    for n in approved.position.requirements:
        if grouped and not any(
            f"A{i}" in scene_data.候选材料号 and f"要求{n}" in a.依据
            for i, a in approved.graph.actions.items()
        ):
            continue
        r = records[n]
        check(
            n in proofs
            and (
                r.disclosure == UNKNOWN
                or r.visible_at is not None
                and r.visible_at <= approved.chapter
            ),
            "unreleased_result",
        )
        for q in proofs[n]:
            anchors.extend(x for x in ("亲手", "本人", "亲自") if x in q.quote)
    for n in approved.position.bans:
        check(n in proofs and records[n].visible_at in (0, 1), "private_rule")
        limits.extend(q.quote for q in proofs[n])
    required = "；".join(actions) or "只接住起点，写至停点。"
    rule = "；".join(dict.fromkeys(limits))
    return required, rule, places, glossary, changes, anchors, mandatory


def project(c, store, snapshot, approved, **context):
    return _project(c, store, snapshot, approved, None, **context)


def _project(
    c,
    store,
    snapshot,
    approved,
    completed,
    /,
    *,
    scene=1,
    moment=0,
    speaker=UNKNOWN,
    listener=UNKNOWN,
    occasion=UNKNOWN,
    term=UNKNOWN,
    _questions=False,
    seam_authority=None,
    segment=None,
):
    number(moment)
    number(scene, 1)
    b = snapshot.book_id
    parts = approved.proposal.场次与候选材料编号
    if segment:
        from novel.writing.scenes import visible as scenes

        check(segment.first == scene and bool(segment.prior) == (scene > 1), "wrong_scene_prefix")
        scene_data = scenes.group(approved, segment)
        parent = segment.parent
    else:
        check(scene == 1 and len(parts) == 1, "scene_not_available")
        scene_data = parts[0]
    check(
        snapshot == graph.head(c, b)
        and approved.chapter == graph.next_chapter(c, b)
        and (not approved.pending or _questions),
        "scene_not_available",
    )
    row = c.execute(
        """SELECT next_task,digest FROM chapter_plan_adoptions
              WHERE book_id=? AND snapshot_id=? AND version=?""",
        (b, snapshot.snapshot_id, approved.version),
    ).fetchone()
    check(row and row["digest"] == approved.digest, "unapproved_scene")
    if segment:
        stage = graph.current(c, b, parent)
        check(
            stage["parent"] == segment.root == row["next_task"]
            and stage["chapter"] == approved.chapter
            and stage["kind"] == "prepare"
            and stage["acceptance"] == "P08"
            and graph.valid(c, stage),
            "unapproved_stage",
        )
    else:
        parent = row["next_task"]
    return _render(
        c,
        store,
        snapshot,
        approved,
        scene_data,
        parent,
        completed,
        scene=scene,
        moment=moment,
        speaker=speaker,
        listener=listener,
        occasion=occasion,
        term=term,
        seam_authority=seam_authority,
        segment=segment,
    )


def _render(
    c,
    store,
    snapshot,
    approved,
    scene_data,
    parent,
    completed,
    /,
    *,
    scene=1,
    moment=0,
    speaker=UNKNOWN,
    listener=UNKNOWN,
    occasion=UNKNOWN,
    term=UNKNOWN,
    segment=None,
    trial=False,
    seam_authority=None,
):
    """Render one authorized range. The caller proves adoption or a live trial permit."""
    b = snapshot.book_id
    parts = approved.proposal.场次与候选材料编号
    task = graph.current(c, b, approved.task)
    check(
        parent in (approved.task, task["parent"])
        and task["kind"] == "prepare"
        and task["acceptance"] == "P08"
        and (
            readable(task)
            if completed is None
            else task["state"] == "done" and task["task_id"] == completed == parent
        )
        and task["snapshot_id"] == snapshot.snapshot_id
        and graph.valid(c, task),
        "unapproved_scene",
    )
    header = c.execute(
        "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (b,)
    ).fetchone()
    check(sha256(header[0]).hexdigest() == header[1], "changed_commission")
    manifest = json.loads(header[0])
    p = approved.proposal
    cue = None
    tail = None
    check(seam_authority is None or (snapshot.last_chapter and scene == 1), "wrong_seam_view")
    if snapshot.last_chapter:
        from novel.planning.chapter.continuation import read

        v = approved.position.volume
        if trial:
            check(not approved.position.ending and v.index == 1, "continuation_scope")
        else:
            check(
                (not approved.pending or len(parts) == 1)
                and (approved.chapter < v.book.layout.ends[-1] or approved.permit),
                "continuation_scope",
            )
        if scene == 1:
            from novel.memory import continuity

            from .seam import excerpt

            chain = continuity.read(c, store, snapshot, receipt=approved.start_receipt)
            cue = read(
                c,
                store,
                snapshot,
                approved.start_receipt,
                actions=approved.position.actions,
                chain=chain,
                target=scene_data.视角,
                moment=None if parts[scene - 1].time_cut else moment,
                occasion=occasion,
            )
            check(
                (
                    cue.viewpoint in ("旁观", "全知")
                    or cue.viewpoint.startswith("拟议")
                    or cue.viewpoint in {f"实体{n}" for n in chain._people}
                )
                and "Z1" in scene_data.候选材料号
                and [(x.材料号, x.原句) for x in p.起点原句] == [("Z1", cue.pin.quote)],
                "wrong_chapter_start",
            )
            scope = None
            if seam_authority is not None:
                scope = seam_authority(c, graph.current(c, b, parent))
                check(scope is not None, "missing_visible_seam")
            if cue.viewpoint == scene_data.视角 and cue.direct and not parts[scene - 1].time_cut:
                tail = excerpt(chain, cue, snapshot, parent, moment, scope)
            else:
                # Never reuse a previous viewpoint's H01 grant or a private locator.
                check(scope is None, "wrong_seam_view")
        else:
            check(
                segment and segment.prior and "Z1" not in scene_data.候选材料号,
                "wrong_scene_prefix",
            )
    plan = opening.planning(c, snapshot)
    records = {r.id: r for r in plan.records}
    ids = tuple(approved.records[k] for k in scene_data.候选材料号 if k in approved.records)
    context = opening.Scene(
        approved.task,
        ids,
        day=moment or None,
        speaker=speaker,
        listener=listener,
        occasion=occasion,
        term=term,
        cutoff=snapshot.last_chapter,
    )
    versions = {}
    proofs = {n: opening.evidence(c, store, snapshot, n, versions=versions) for n in ids}
    visible = {}
    for n, items in proofs.items():
        if records[n].access != "限场" or len(items) != 1:
            continue
        lines = _visible_lines(c, snapshot, replace(context, records=(n,)), task, first=False)
        if any(x.name == records[n].name and x.text == items[0].quote for x in lines):
            visible[n] = items[0]
    from novel.planning.chapter.entrance import approved_records

    scoped = approved_records(approved, scene, segment.last if segment else scene)
    if scoped and occasion != UNKNOWN:
        check(
            all(m.occasion in (UNKNOWN, occasion) for m in plan.mentions if m.record_id in scoped),
            "wrong_scene_occasion",
        )
    for n in scoped:
        check(
            n in proofs and len(proofs[n]) == 1 and records[n].state == "已核",
            "missing_scene_proof",
        )
        visible[n] = proofs[n][0]
    starts = []
    for s in p.起点原句 if scene == 1 else ():
        if cue:
            if tail:
                starts.append(cue.pin)
            continue
        if s.材料号 == "拟议":
            check(
                s.原句 == approved.position.volume.book.proposal.分卷草案[0].起点, "unknown_opening"
            )
            continue
        q = visible.get(approved.records.get(s.材料号))
        check(q and q.quote == s.原句, "opening_not_visible")
        if not scoped or q not in starts:
            starts.append(q)
    stop = scene_data.停点
    spellings = cue.spellings if cue and tail else ()
    people = _speaker_names(records, visible, spellings)
    viewpoint = _names(people, scene_data.视角)
    prior = None
    switched = False
    if cue:
        switched = _switched(cue.viewpoint, scene_data.视角, chain)
    if scene > 1:
        from novel.writing.scenes import visible as scenes

        prior = scenes.carry(c, snapshot, approved, segment, viewpoint, moment)
        # The verified active prefix ends immediately before this writing unit.
        switched = _switched(parts[scene - 2].视角, scene_data.视角)
    if prior:
        start = prior.start
    elif cue and not tail:
        from .seam import transition

        start = transition(viewpoint)
    else:
        start = "".join(q.quote for q in starts) or "拟议开场：" + p.起点原句[0].原句
    new = {approved.records[m.来源] for m in scene_data.新消息 if m.来源 in approved.records}
    routes = approved.graph.routes
    selected = {}
    if any(paths and f"A{i}" in scene_data.候选材料号 for i, paths in routes.items()):
        # A visible name is not a receipt for an event or a still-current holding.
        effective = {r.id for r in opening.happened(c, snapshot, day=moment or None)} | scoped
        available = {
            n
            for n in visible.keys() & effective - new
            if not (prior and records[n].action == "持有" and records[n].content in prior.moved)
        }
        selected = select(approved, scene_data.候选材料号, available)
        used = {d.source for i, k in selected.items() for d in routes[i][k - 1]}
        alternatives = {d.source for i in selected for group in routes[i] for d in group}
        for n in alternatives - used - new:
            if n in visible and visible[n] not in starts:
                del visible[n]
        people = _speaker_names(records, visible, spellings)
        check(_names(people, scene_data.视角) == viewpoint, "unresolved_address")
    public = "".join(q.quote for q in visible.values())
    observed = _messages(
        scene_data,
        approved,
        people,
        context,
        records,
        proofs,
        c,
        snapshot,
        task,
        prior.known if prior else (),
    )
    hidden, basis, scale_terms = _surface(
        records,
        visible.keys() | new,
        plan,
        approved,
        manifest,
        public,
        trial=trial,
        carried={label for key, label in spellings if people.get(key) == label},
    )
    if selected:
        # Included in D13's context digest, rebuilt before E08. Never a W04 instruction.
        basis = canonical(
            dict(
                依据=json.loads(basis),
                前提见证=[
                    (
                        approved.graph.version,
                        i,
                        k,
                        [
                            (
                                d.source,
                                visible[d.source].sha256
                                if isinstance(d.source, int)
                                else "须核实收",
                            )
                            for d in routes[i][k - 1]
                        ],
                    )
                    for i, k in selected.items()
                ],
            )
        )
    if segment:
        # Prevent a plausible but unauthorized P08 completion from undoing the projection.
        withheld = {
            r.完成标准
            for i, a in approved.graph.actions.items()
            if f"A{i}" not in scene_data.候选材料号
            for r in a.预期结果
        }
        if trial and segment.last < len(parts):
            withheld.update(s.停点 for s in parts[segment.last :])
            withheld.update(
                a.行动.描述
                for i, a in approved.graph.actions.items()
                if f"A{i}" not in scene_data.候选材料号
            )
        disclosed = public + "".join(m.可说范围 for m in scene_data.新消息)
        if prior:
            # Only an independent source or a permitted announcement can
            # disclose an earlier private statement to the new viewpoint.
            authorized = _key(disclosed)
            hidden = tuple(
                sorted(set(hidden) | {_key(t) for t in prior.unheard if _key(t) not in authorized})
            )
        local = disclosed + start + ("".join(prior.lines) if prior else "")
        local += "".join(
            r.完成标准
            for i, a in approved.graph.actions.items()
            if f"A{i}" in scene_data.候选材料号
            for r in a.预期结果
        )
        normalized_public = _key(local)
        hidden = tuple(
            sorted(set(hidden) | {_key(t) for t in withheld if _key(t) not in normalized_public})
        )
        basis = canonical(
            dict(依据=json.loads(basis), 前场链=segment.chain, 场次=[scene, segment.last])
        )
    if cue:
        # A private locator must not re-enter via a proposed option, stop or task.
        available = [public, start, *(b.text for b in cue.heard)]
        if tail:
            available.append(tail.quote)
        private = {
            _key(q.quote)
            for q in (cue.pin, cue.tail[-1])
            if q.quote and not any(q.quote in permitted for permitted in available)
        }
        hidden = tuple(sorted(set(hidden) | (private - {""})))
    # A scale hint belongs only in the two program-rendered guidance fields.
    guidance_hidden = hidden
    if scale_terms:
        hidden = tuple(sorted(set(hidden) | {_key(t) for t in scale_terms if _key(t)}))
    facts = tuple(
        q
        for n, q in visible.items()
        if q not in starts
        and n not in new
        and not (prior and records[n].action == "持有" and records[n].content in prior.moved)
    )
    anchors = [viewpoint, start, stop]
    required, rule, places, glossary, changes, required_anchors, mandatory = _actions(
        approved,
        scene_data,
        people,
        records,
        proofs,
        visible,
        grouped=bool(segment),
        selected=selected,
    )
    if segment and segment.last > scene:
        stops = [s.停点 for s in parts[scene - 1 : segment.last - 1]]
        required += "；按顺序经过" + "、".join(stops)
        anchors.extend(stops)
    anchors.extend(required_anchors)
    glossary.insert(0, viewpoint)
    notes = []
    for source, labels, at, text, repeat in observed:
        again = "，是再次传达，不作初闻" if repeat else ""
        notes.append(f"{at}，{source}仅可向{labels}传达“{text}”{again}")
        anchors.extend([source, labels, at, text])
    for opt in p.可选行动 if not segment or (scene == 1 and segment.last == len(parts)) else ():
        if _safe(opt.选择, hidden) and _safe(opt.适用条件, hidden):
            changes.append(f"仅当{opt.适用条件}时可选“{opt.选择}”")
    if trial:
        # Keep the branch's concrete method. Neither a P02 rationale nor a question is public.
        methods = [
            a.行动.描述
            for i, a in approved.graph.actions.items()
            if a.可改范围.办法
            and (not segment or segment.last == len(parts) or f"A{i}" in scene_data.候选材料号)
        ]
        if methods:
            changes.append("按此做法展开：" + "；".join(methods))
    messages = "；".join(notes) or "没有本场获准新增的消息。"
    heard = ()
    if cue:
        heard = tuple(
            b.source
            for b in cue.heard
            if _safe(b.text, hidden) and (not tail or not continuity._inside(b.source, (tail,)))
        )
    if heard:
        messages += " 以下是视角人物先前实际听见或读到的片段，仅证接收，不能当作事实、采信或本场新增披露。按先后辨认改口与更正，保留只听清半句时的误听可能。"
        basis = canonical(dict(依据=json.loads(basis), 已接收=[asdict(q) for q in heard]))
    freedom = "；".join(dict.fromkeys(changes)) or "现场反应和叙述节奏"
    from novel.book.viewpoint import parse as parse_viewpoint

    specified = manifest["viewpoint"]
    policy = parse_viewpoint(specified)
    if specified:
        policy.check_chapter(
            tuple(part.视角 for part in parts),
            plan.records,
            previous=cue.viewpoint if cue else None,
        )
    narration = policy.narration(viewpoint)
    names = "、".join(dict.fromkeys(glossary))
    voice = "；".join(item.text for item in intent.public(c, b))
    voice = narration + voice if specified else voice or narration
    site = "；".join(dict.fromkeys(places))
    layout = approved.position.volume.book.layout
    minimum = maximum = bounds.lengths(layout).witness[approved.chapter - 1]
    if segment:
        minimum, maximum = segment.minimum, segment.maximum
    extent = scale.from_memory(manifest, approved.position.volume.book.graph.memory)
    width = scale.scene_context(
        extent,
        layout,
        approved.chapter,
        scene,
        segment.last if segment else scene,
        len(parts),
        bool(approved.permit),
    )
    width += scale.scene_focus(
        extent,
        opening=approved.chapter == 1 and scene == 1,
        closing=bool(approved.permit),
        more=(segment.last if segment else scene) < len(parts),
    )
    if snapshot.last_chapter or prior:
        width += scale.CONTINUATION
    narration += width
    if parts[scene - 1].time_cut:
        narration += "本场另起时段。以本场可见材料为据，让读者自然辨认时间变化，不沿用上一时段的现场、持物或私知。"
    if cue:
        narration += scale.SCENE_STATE
        if not tail:
            narration += "另起现场，先前视角的私知不可沿用。"
    limits = "；".join(x for x in (required, rule, messages) if x)
    source = RecordRef(b, "试写分支" if trial else "章计划", approved.chapter, approved.version)

    ref_state = RecordRef(b, "场接续", segment.parent, segment.epoch) if prior else None

    def block(title, text, ref=None):
        guard = guidance_hidden if title in ("篇幅", "叙述") else hidden
        check(_safe(text, guard), "unsafe_projection")
        return Block(
            title,
            text,
            ref or source,
            cutoff=snapshot.last_chapter,
            moment=moment,
            reason=segment.chain if prior and ref == ref_state else None,
        )

    seam = starts[0] if len(starts) == 1 else ref_state
    wording = ()
    if tail and tail != seam:
        # P08 keeps the short result as a task anchor. W04 sees the actual
        # action and any still unanswered question last, without a new fact.
        wording = (block("声音", tail.quote, tail),)
        basis = canonical(dict(依据=json.loads(basis), 接缝=asdict(tail)))

    premise = start
    if prior and prior.lines:
        premise += " 已有前情：" + "；".join(prior.lines)
    blocks = (
        block("起点", premise, seam),
        block("声音", voice),
        *wording,
        block("称谓", names),
        block("视角", viewpoint),
        block("必要行动", required + "；" + rule if rule else required),
        block("新消息与来源", messages),
        *(block("新消息与来源", q.quote, q) for q in heard),
        block("可变处", freedom),
        block("篇幅", width),
        block("停点", stop),
    )
    where = f"现场为{site}。" if site else ""
    writer = [block("叙述", narration), block("现场", f"{where}称呼用{names}。{messages}")]
    writer.extend(block("本书原段", q.quote, q) for q in heard)
    # Repeat the approved scene contract independently of P08's free-form assignment.
    # Do not include the private upstream record, plan rationale or another scene.
    writer.append(block("规则", "；".join(x for x in (required, rule) if x)))
    writer.extend(block("本书原段", q.quote, q) for q in facts)
    if prior:
        writer.extend(block("本书原段", x, ref_state) for x in prior.lines)
    if scoped and len(starts) > 1:
        # Keep the opening in order. A concatenated record cannot prove which
        # individual evidence spans the writer received when V01 reopens it.
        writer.extend(block("本书原段", q.quote, q) for q in starts[:-1])
        writer.append(block("接缝", starts[-1].quote, starts[-1]))
    else:
        writer.append(block("接缝", tail.quote, tail) if tail else block("接缝", start, seam))
    return Projection(
        blocks,
        tuple(writer),
        viewpoint,
        minimum,
        maximum,
        start,
        stop,
        freedom,
        basis,
        limits,
        tuple(dict.fromkeys(_key(a) for a in anchors)),
        hidden,
        tuple(mandatory),
        viewpoint_changed=switched,
    )
