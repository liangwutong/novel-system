"""D04/D09. Index approved blocks only. Never suggest the review verdict."""

import json
from copy import deepcopy
from dataclasses import replace

from novel.book import STORY_UNIT
from novel.core.material import RecordRef

from . import require


def commission_index(job, follow):
    """Reference only the assigned candidates, never the wider relationship context."""
    *records, scope = job.blocks
    require(scope.slot == "范围", "reread_source")
    note = "按本轮原段与候选重新独立核对。不要沿用上次判断。" if follow.attempt >= 2 else ""
    if follow.attempt == 1 or not job.request.payload.get("evidence_index"):
        (claims,) = (b for b in records if b.slot == "候选与归并")
        (owned,) = (b for b in records if b.slot == "待核项")
        ids = json.loads(owned.text)["候选号"]
        table = {v["候选号"]: v["条目"] for v in json.loads(claims.text)["候选"]}
        pairs = [(str(n), q["段号"], q["原句"]) for n in ids for q in table[n]["段号与原句"]]
        bare = sorted(
            {
                b.source.local_id
                for b in records
                if b.slot == "委托原段"
                and isinstance(b.source, RecordRef)
                and b.source.category == "段标"
            }
            - {p for _, p, _ in pairs}
        )
        note += (
            "逐证目录（候选号或漏项、来源段号、原句），前三个定位值逐行对应，不得合并同句的不同要求。"
            + json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
            + "。无候选段"
            + json.dumps(bare, separators=(",", ":"))
            + "。各段均须核对。漏提另列漏项。被影响事项限本轮候选号。判定及理由依据原文独立填写。"
        )
    return replace(follow, blocks=(*records, replace(scope, text=scope.text + "。" + note)))


def anchors(requirements, actions, pending):
    rows = {("要求", number): (quote, name) for number, quote, name in requirements}
    rows.update({("行动", n): pair for n, pair in enumerate(actions, 1)})
    rows.update({("待决项", n): pair for n, pair in enumerate(pending, 1)})
    return rows


def transferred(plan):
    """A lossless representation, proposed only for a single route of local results."""
    data = deepcopy(plan)
    actions = [a for v in data["分卷草案"] for a in v["关键行动"]]
    results = {
        f"结果:{a['行动']['简称']}:{n}": r for a in actions for n, r in enumerate(a["预期结果"], 1)
    }
    moved = set()
    for a in actions:
        if len(a["前提"]) > 1:
            return None
        for route in a["前提"]:
            for dep in route:
                key, condition = dep["引用"], dep["条件"]
                if condition == "无":
                    continue
                if key not in results:
                    return None
                if (key, condition) not in moved:
                    results[key]["完成标准"] += " 同时须满足：" + condition
                    moved.add((key, condition))
                dep["条件"] = "无"
    return data if moved else None


def _future_index(job, follow):
    (source, _) = (b for b in job.blocks if b.slot == "条件" and b.scope == "proposal")
    baseline = transferred(json.loads(source.text))
    require(baseline is not None, "reread_source")
    entries = [
        dict(
            简称=a["行动"]["简称"],
            原样保留依赖组和引用=a["前提"],
            逐项完成标准=[r["完成标准"] for r in a["预期结果"]],
        )
        for v in baseline["分卷草案"]
        for a in v["关键行动"]
    ]
    text = (
        "上一次结构或对应关系未通过，独立对照原案。本轮仍只提交一份完整修订方案。"
        "每组前提、每条引用及其顺序不可删除或改动，即便建议改由后项探索。"
        "逐条审视原使用条件。若全部都是前项须实现的直接后果，且下表能解决已指出的缺口，"
        "可等义转列。此时严格照录下表每项完成标准和前提，其他所有字段保持原案不变，"
        "包括原顺序、各卷经历、所有简称、行动描述及未决项。转列只是把原有条件逐字挂到相应前项，"
        "不代表任何事已经发生。若有到使用时仍需核实的独立限制，不能转列，保留该限制，"
        "只在审查点名范围内修订。"
    )
    return replace(
        follow,
        blocks=(
            *job.blocks,
            replace(
                source, text=text + json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
            ),
        ),
    )


def _window_index(job, follow):
    # The previously frozen window determines every allowed reservation. Never infer
    # an outcome, assign a duty or read the rejected reply here.
    if job.schema.key.card == "P02":
        (source,) = (
            b
            for b in job.blocks
            if b.slot == "修改边界" and b.scope == "proposal" and "本卷核对清单" in b.text
        )
        text = (
            "本轮逐项重核。照本卷核对清单原样填类别、编号、原句和计划落点。"
            "责任N和行动简称不同，勿将远期责任改写为已执行的行动。判定和理由独立重做。"
        )
    else:

        def data(slot):
            (part,) = (b for b in job.blocks if b.slot == slot)
            return json.loads(part.text)

        (source,) = (
            b
            for b in job.blocks
            if b.slot == "保留项"
            and b.scope == "private"
            and isinstance(b.source, RecordRef)
            and b.source.category == "全书计划"
            and "承接依据目录" in b.text
        )
        opening = data("开篇或交接")
        slots = data("范围")["细化章位"]
        limits = []
        for d in data("期限")["责任"]:
            low, high = d["章位"]
            limits.append(
                dict(
                    责任号=d["责任号"],
                    类别=d["类别"],
                    近期可选章=[n for n in slots if low <= n <= high],
                    远期可选区间=[max(low, slots[-1] + 1), high] if high > slots[-1] else [],
                )
            )
        quotes = [(int(n), line) for n, lines in opening["依据"].items() for line in lines]
        text = (
            "本轮逐项重核。独立重做本卷完整六栏。开篇可用原句列的是记录号与引句，不是实体号。"
            "有开篇依据时选与起点相关的记录各一次，依据记录和依据原句同序等长，逐字照录不加引号或说明。"
            "各方主体须用实体N，或在近期行动执行者、对象或受众中实际出现的相同拟议标识。"
            "每个近期章号恰一行，至少一项具体可写行动，各章之间简称也不重复，最迟核对处可用该章的第N章。"
            "每个责任号选近期或远期一次。若近期只描写开端、试探和阻力，尚未真正达成上案全部结果，且可留远期，"
            "请安排独立的近期行动，依据用拟议或真实记录N，承接填空列表，勿在其依据里使用上案结果。"
            "把这项责任放在远期条件，最迟核对章只填区间内数字。近期若确实兑现，逐项继承原来全部约束及上案依据。"
            "前提只列确需的已核记录或先行本地结果，无额外使用限制填无。动作名不是证据。"
            + json.dumps(
                dict(
                    来源=opening["来源"],
                    收据=opening["收据"],
                    开篇可用原句=quotes,
                    近期章号=slots,
                    责任定位=limits,
                ),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    return replace(follow, blocks=(*job.blocks, replace(source, text=text)))


def indexed(job, follow):
    if job.request.request_id.startswith("chapter_"):
        review = job.schema.key.card == "P02"
        slot = "待决项核验别号" if review else "修改范围"
        (source,) = (b for b in job.blocks if b.slot == slot)
        note = (
            "照本章核对清单分别核要求正式号、行动号与待决项编号。"
            "逐项核原句和落点，不得把本章别号或计划内容当作原始要求。"
            if review
            else "起点原句使用起点中的完整列表。按分卷行动原顺序，每个A号仅出现于一个场次。"
            "对应行动沿用原简称、结果、保留边界和所有不可变条件，依据逐项核对必引号。"
            "M、R、A是不同材料号，视角是实际人物的实体N或已获准的视角。"
            "场次可自由安排。新消息仅列有证据且已获准披露的原句或完成标准，"
            "不得自行概括代替引句。承接上章时首场沿用Z1，其他场不得重复使用。"
        )
        if job.request.payload["scope"].get("entrance") and not review:
            note += (
                "核对消息的来源和听者。新消息专供本场新披露的消息，不列在场看得见的动作、"
                "开场已知、人物来意、对话内容或仅供逐句复核的前提。没有单独获准的新消息给空列表，"
                "不妨碍人物交谈或在场目睹。若确有必要，来源只填本场候选材料号列表中的一个原号，"
                "不能填人名、实体号或来历描述。用A号时，可说范围须为该行动的一项完整完成标准原文，"
                "听者只能是该结果的受众实体号或读者。"
                "所有场次写同一行动时，A号只放在兑现该结果的场；起点和执行场带齐本场引用及同句M号。"
            )
        return replace(
            follow,
            blocks=tuple(
                replace(b, text="本章重新核对。" + note + b.text) if b is source else b
                for b in job.blocks
            ),
        )
    if job.request.request_id.startswith("volume_"):
        return _window_index(job, follow)
    if job.schema.key.mode == "replan":
        return _future_index(job, follow)
    first = job.request.payload["scope"].get("indexed")
    if first and follow.attempt == 2:
        # Keep the frozen index. Reconsider the original material without the rejected reply.
        last = job.blocks[-1]
        reminder = "上次回复未通过结构或对应关系校验。请据原始材料逐行重核，不沿用上次判断。"
        if job.schema.key.card == "P01":
            rules = json.loads(last.text)
            rules["补读"] = reminder
            body = json.dumps(rules, ensure_ascii=False, separators=(",", ":"))
        else:
            body = reminder + last.text
        return replace(follow, blocks=(*job.blocks[:-1], replace(last, text=body)))
    if job.schema.key.card == "P02":
        (candidate,) = (b for b in job.blocks if b.slot == "候选")
        require(candidate.scope == "proposal", "reread_source")
        plan = json.loads(candidate.text)
        actions = (a["行动"] for v in plan["分卷草案"] for a in v["关键行动"])
        rows = anchors(
            ((r["要求号"], r["原句"], r["行动"]) for r in plan["要求落实表"]),
            ((a["描述"], a["简称"]) for a in actions),
            ((x["内容"], x["适用范围"]) for x in plan["未决项"]),
        )
        fields = [
            dict(类别=kind, 编号=n, 原句=quote, 计划落点=title)
            for (kind, n), (quote, title) in rows.items()
        ]
        instruction = (
            "逐条核对清单。下列每一行对应且仅对应一个核对项，四个定位字段逐字照录，不增删条目。"
            "按本轮核验边界独立填写其余各项。要求、行动和待决项各自编号。"
            "私有安排不单列。处理范围列全受影响的行动和要求。"
        )
        if "review_parent" in job.request.payload["scope"]:
            for field in fields:
                field["引证"] = f"引证{field['类别']}{field['编号']}"
            instruction = (
                "逐条对读候选和下列定位表，每行对应一个核对项。类别、编号、计划落点逐字照录。"
                "原句字段可直接填同一行的引证编号，程序按本案表还原原句。不得串行、合并、漏行。"
                "判定、理由、前提和影响须独立逐项填写。只诊断，未证实的条件不能算作已发生。"
                "可由修订前项补足的未来条件，后项须指出缺口。若需修订，列齐前后项行动号，"
                "待决项仅用可选、已解决、无效、硬缺口，切勿把计划留白当成待查记录。"
            )
        block = replace(
            candidate,
            slot="修改边界",
            text=instruction + json.dumps(fields, ensure_ascii=False, separators=(",", ":")),
        )
        if first:
            categories = replace(
                block,
                text=(
                    "要求和行动的判定仅用成立、缺口、待查、互斥。待决项仅用可选、已解决、无效、硬缺口。"
                    "缺口、互斥、待查涉及的要求号和行动号在处理范围对应列表列全。"
                    "待补证须指向已有待查记录，定点改计划须指出具体改处及对应编号。"
                ),
            )
            return replace(follow, blocks=(*job.blocks, categories, block))
        return replace(follow, blocks=(*job.blocks, block))
    # Reuse the private approved record list. A preference is not a
    # duty and an intended future action is not evidence of its result.
    *records, rules = job.blocks
    require(rules.slot == "责任清单" and rules.scope == "private", "reread_source")
    items = json.loads(rules.text)
    (opening,) = (b for b in records if b.slot == "开场")
    table = json.loads(opening.text)["正式记录"]
    ids = items["要求与禁令"]
    items["逐项重核"] = [
        dict(
            要求号=r["id"],
            行动依据=f"要求{r['id']}",
            执行者=f"实体{r['subject']}" if r["subject"] else r["name"],
            动作=r["action"],
            所涉内容=r["content"],
            公开范围=r["disclosure"],
        )
        for r in table
        if r["id"] in ids
    ]
    form = next(
        (json.loads(b.text).get("规格", {}).get("form") for b in records if b.slot == "范围"),
        None,
    )
    horizon = "在单元内写完关键选择及其后果" if form == STORY_UNIT else "保留长篇发展空间"
    items["填表约定"] = (
        "只为全部要求与禁令各填一行，原句逐字取对应委托证据，公开范围照录。禁令填无和0。"
        "要求写明的执行者和对象其可改范围对应开关为false。行动简称全书唯一，落实行照录简称。"
        "结果项从1计，动作照录，不要把完成标准替代动作。原句中的指定内容也须在描述和完成标准中出现。"
        "各卷章号从1起连续，要求落在行动所在卷，后卷要求列出更早卷内的准备章位。"
        "执行者、对象、受众各项只用实体N或拟议人物:称呼等合规标识，不凭重名互换编号。"
        "依据用记录N、要求N或拟议。无前提填[]，先行结果在前提用结果:行动简称:项号。"
        f"最迟核对处只填第N章、先于:行动简称或未定。{horizon}，不把愿望当作已发生的经历。"
    )
    if first:
        items["前提写法"] = (
            "前项的实际后果写入该项完成标准。需要先后关系时用结果:行动简称:项号引用，"
            "若无附加条件，条件填无，不重复解释前项结果。独立的使用条件必须保留。"
        )
    follow = replace(
        follow,
        blocks=(
            *records,
            replace(rules, text=json.dumps(items, ensure_ascii=False, separators=(",", ":"))),
        ),
    )
    return follow
