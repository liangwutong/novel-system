"""Safe narrative context. Only book-wide scale and approved structural facts cross roles."""

from __future__ import annotations

from novel.book import STORY_UNIT


def preference(r):
    """Only normalized, unconditional work-scale metadata, never narrative facts."""
    from novel.book.verify.lengths import FREE, whole_preference

    if (
        r.kind != "偏好"
        or r.state != "参考"
        or r.replaced_by is not None
        or r.action != "预期篇幅"
        or r.activation not in FREE
        or r.nature in ("人物说法", "假想", "例子")
        or r.negative == "是"
    ):
        return None, None
    return whole_preference(r.name, r.content)


def from_memory(spec, memory):
    """Fill each missing choice from a unique verified preference in this book."""
    forms, sizes = set(), set()
    for r in memory.records:
        form, size = preference(r)
        if form:
            forms.add(form)
        if size:
            sizes.add(size)

    result = dict(spec)
    choices = dict(spec.get("choices", {}))
    if len(forms) == 1 and not spec.get("form"):
        result["form"] = forms.pop()
        choices["form"] = "memory"
    if len(sizes) == 1 and (
        not spec.get("target_chars") or choices.get("target_chars") == "config"
    ):
        size = sizes.pop()
        if isinstance(size, int):
            result["target_chars"] = size
            choices["target_chars"] = "memory"
        else:
            result.update(target_chars=None, scale_hint=size)
            choices.pop("target_chars", None)
            choices["scale_hint"] = "memory"
    if choices:
        result["choices"] = choices
    return result


def read_spec(c, book):
    from novel.memory import opening
    from novel.planning.book.materials import specification
    from novel.workflow.graph import head

    row = c.execute(
        "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (book,)
    ).fetchone()
    if not row:
        return {}
    spec = specification(row)
    current = head(c, book)
    if (
        current
        and c.execute(
            "SELECT 1 FROM memory_publications WHERE book_id=? AND commission=? AND revision<=?",
            (book, current.commission, current.memory),
        ).fetchone()
    ):
        return from_memory(spec, opening.planning(c, current))
    return spec


def guidance(spec, *, stage="", layout=None):
    """Do not project private plans, future facts, file names or a numerical balance."""
    form = spec.get("form")
    n = spec.get("target_chars")
    hint = spec.get("scale_hint")
    if stage == "学习":
        n = hint = None
    elif not n and not hint and layout is not None:
        n = layout.target
    kind = form or "作品"
    # Size alone never imposes a form, chapter count, or pace.
    size = f"全篇预期约{n}字" if n else "按委托中的整体规模"
    if hint and not n:
        size = f"全书篇幅偏好为{hint}"
    scope = (
        "眼前经历要有自身的意味，给日后的相处、试错和后果留出空间。"
        "根据全书规模取舍哪些人和哪条线值得多次相遇、分阶段发展，不为拉长篇幅重演同一难题。"
    )
    if form == STORY_UNIT:
        scope = (
            "读者应能独立读完整个故事。让关键选择有充分来由，让选择带来的后果在单元内落地。"
            "允许人物的生活继续，别把理解这段故事必需的答案推到续篇。"
        )
    if stage == "主笔":
        task = "依本场作用选择实写、概述、跳时或留白。让对白、心理和生活细节落在人物处境上。让旧经历在此刻的称呼、默契或犹豫中起作用，只写视角人物有理由知道的部分。已写充分就停，关键选择别一笔带过。"
    elif stage in ("审校", "返修"):
        task = "据原段判断重复铺陈是否挤掉关键经历，转折是否缺少过程。闲谈、余波和关系的细小变化即使未推进主线也可保留。只因具体阅读问题提出修改。"
    elif stage == "终局核验":
        task = "核对必要经历、人物选择的结果和应兑现之事，尊重约定留白。已自然完结可收束，仍缺关键经历须指出。"
    elif stage == "学习" and form == STORY_UNIT:
        task = (
            "优先读起因、转折和后果相连的片段。长篇中的独立事件也可参照，辨清哪些效果依赖此前积累。"
        )
    elif stage == "学习":
        task = "比较相近作用的连续过程。分清当场变化、跨章后果和久后回响。找出此前积累与后来回应之间真正改变选择的经历。"
    elif form == STORY_UNIT:
        task = (
            "把起因、选择、转折和余波放在同一条故事线上通盘安排。通常一卷即可，章数和换场随故事需要。"
            "让次要人物和背景在影响当事人时展开。承接定稿，只调整未写部分，给收束留足经历。"
        )
    else:
        task = "按当下作用安排详略、时间跨越与信息披露。让眼前的选择改变后续处境，区分本卷应兑现的期待和仍有发展余地的疑问。依实际经历调整待写部分，远期只定必要方向，避免只换地方或对手。"
    return f"{kind}，{size}。{scope}{task}字数只供估计，不据此凑字、删节或判定完成。"


def scene_context(spec, layout, chapter, first, last, total, closing):
    """Position uses current approvals, not a guess about how far the plot has advanced."""
    where = "开篇" if chapter == 1 else "承接定稿"
    if closing:
        where = "完整一篇" if chapter == 1 else "获准终章"
    if last < total:
        where += "，本段之后本章还有场景，写到局部停点"
    elif first > 1:
        where += "，承接本章前场，勿重演"
    return guidance(spec, stage="主笔", layout=layout) + f"当前为{where}。"


def scene_focus(spec, *, opening, closing, more):
    """Writer-facing treatment of this span. Never infer a private plot or a quota."""
    if closing and not more:
        work = "给这次选择造成的结果留出现场，兑现到此该兑现的事，约定的留白可以保留。"
    elif opening and spec.get("form") == STORY_UNIT:
        work = "从眼前的处境引出人物真正要解决的难题。让读者通过他的行动看懂必要的规矩和代价。"
    elif opening:
        work = "眼前这件事值得单独写出趣味和代价。让读者亲眼见到此处独有的生活或规矩怎样给人出难题，远处的来龙去脉慢慢再见。"
    else:
        work = "从已发生的变化往下写。相似的过程可以跨过，改变处境或关系的关节要让读者跟得上。"
    return (
        work + "详略跟着人物此刻想办的事走。守住设定和物件的来去，分清谁在场、谁知道、谁还没得手。"
        "让停点在人物的言行里发生，不照录任务句，也不用随后替人总结。"
    )


SCENE_STATE = (
    "接缝里的动作已经发生，接住由此改变的处境、话意或余韵。物件按最后状态来写。"
    "别人怎么想，留给视角人物凭眼前的言行去猜。让本场该发生的事真正发生，停在哪里要看人实际走到了哪一步。"
    "任务措辞无需照抄，章尾写法自定。"
)


# The seam is already in the book. A hook or a quoted line isn't an instruction to echo it.
CONTINUATION = (
    "从接缝之后发生的事落笔，接缝已写过，别再抄一遍。"
    "人物若肯付很大的代价，想想他为什么不选眼前更容易的办法。让读者从他已知的处境、牵挂或误会中体会这个选择，"
    "可以留疑，不用人物轮流解释。对方因此改变主意时，给她或他一个自己的理由。"
)
