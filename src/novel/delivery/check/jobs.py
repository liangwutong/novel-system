"""Read only this edition, in the slot order bound by the F05 prompt registry."""

import json

from novel.core.material import RecordRef, Request
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .protocol import Report


def build(run, doc, n, turn, previous):
    s = doc.snapshot
    ref = RecordRef(s.book_id, "定稿核验", s.last_chapter, s.memory)

    def block(slot, data):
        return Block(slot, canonical(data), ref, "private", cutoff=s.last_chapter)

    display = doc.presentation
    titles = []
    for f in doc.frames:
        row = {"章": f.chapter}
        if display["volume_titles"]:
            row["卷名"] = f.volume_title
        if display["chapter_titles"]:
            row["章名"] = f.title
        titles.append(row)
    if not all(display.values()):
        titles = dict(
            说明="只列实际交付的题名。内部卷章号仅供定位。缺省的题名不显示，不能作引证。",
            题名=titles,
        )
    packet = (
        block(
            "要求原话",
            [
                dict(
                    要求编号=r.number,
                    原话=r.quotes,
                    类别=r.kind,
                    起章=r.start,
                    止章=r.stop,
                    前置章=r.preparation,
                    公开范围=r.disclosure,
                )
                for r in doc.requirements
            ],
        ),
        block(
            "候选清单",
            dict(
                版本=doc.digest,
                正文实数=json.loads(doc.manifest)["words"],
                核读尺度=doc.guidance,
                说明="核对范围及复核范围按序列出全部章号。核验号按相同次序交每章的收据字符串。每条引句须在所指段内唯一，题名按首次出现章号和第1段引用。",
            ),
        ),
        block("章序", [dict(章=f.chapter, 卷=f.volume, 核验号=f.receipt) for f in doc.frames]),
        block("题名", titles),
        block("定稿", [dict(章号=k, 段号=p, 正文=t) for (k, p), t in doc.pages.items()]),
        block(
            "公开与覆盖",
            dict(
                核读线索={str(r.number): r.evidence for r in doc.requirements},
                待定位=doc.missing,
                疑点=doc.flags,
                补读=previous.model_dump() if previous else None,
                说明="线索依次为章、事件、段、原句。缺映射请回到本件完整定稿独立核读，勿以缺线索推断漏写。",
            ),
        ),
    )
    key = RoundKey("F05")
    req = Request(s.book_id, "planning", n, f"整核{n}", s, dict(basis=doc.basis, turn=turn))
    schema = ReplySchema(key, Report, route=run.gateway.route_for(key, run.profile))
    return Job(
        req,
        schema,
        packet,
        run.receiver,
        "review",
        "内核",
        s.last_chapter,
        0,
        chapter=s.last_chapter,
        step=turn,
        profile=run.profile,
    )
