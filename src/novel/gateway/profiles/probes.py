"""Synthetic probes may exercise an exact mode but never transmit caller material."""

from novel.core.material import RecordRef
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey
from novel.prompts.routes import ARGON, FLASH, archived, primary


class ChapterProbe(StrictModel):
    章号: int
    行动: str


W04_BLOCKS = (
    ("任务", "只回复春雨二字。"),
    ("叙述", "不附解释。"),
    ("现场", "无。"),
    ("接缝", "无。"),
)
W01_BLOCKS = (
    ("接收端", "件1　W04　deepseek　cn　deepseek-flash"),
    (
        "用途",
        "件1　writer。仅审件1。逐件独立判断。顶层只有条目数组，范围填件1。"
        "决定为可发送时该项只写范围和决定，不能再填解释或其他字段，哪怕值是空列表、空串或null。"
        "决定为需改写或需补证时另附原句、依据、最小处置、复查条件。原句及依据为引证对象数组。",
    ),
    ("双时点", "件1　第1章第1场　沈禾　叙述截止0　故事时点0"),
    (
        "完整拟发件",
        "件1工具\n无\n件1系统\n只写眼前所见。\n件1消息\n沈禾站在院里。眼前一扇木门开着。",
    ),
    ("限制", "仅限沈禾所见。"),
    (
        "私有依据",
        "此刻沈禾站在院里，正看着面前开着的木门。没有隐藏消息，无须推断。这里的拟发件只含已目睹的事实。",
    ),
    ("既发材料", "本章此前无已发材料。"),
)

GOOGLE_W01 = (("接收端", f"件1　W04　google　global　{ARGON}"), *W01_BLOCKS[1:])


def writer_probe():
    if archived():
        return W01_BLOCKS
    writer = primary(RoundKey("W04"))
    region = {"google": "global", "deepseek": "cn"}[writer.provider]
    return (("接收端", f"件1　W04　{writer.provider}　{region}　{writer.model}"), *W01_BLOCKS[1:])


P07_BLOCKS = (
    ("章位", "第一章。"),
    ("起点", "清晨。"),
    ("委托", "沈禾须亲手将原账册交给许川。"),
    ("卷计划", "当场交接。"),
    ("前情", "两人都在渡口。"),
    ("称谓与所知", "互称全名。"),
    ("期限", "天黑前。"),
    ("修改范围", "仅本场。"),
    ("后文", "无。"),
)

# Narrow response contract for the two-field connection check, independent of real planning.
GOOGLE_P07 = P07_BLOCKS[:-1] + (
    (
        "后文",
        "无。此次只做字段提取。章号填整数1，行动严格填“沈禾亲手将原账册交给许川。”（不含引号），其余规划内容不输出。",
    ),
)

FLASH_P07 = GOOGLE_P07


def synthetic(job):
    # Extra modes require exact D01 book, request, static text, tool set, and output.
    from . import story

    if story.matches(job):
        return True
    if job.external is not None or job.focus or job.tools or job.addons or job.chapter or job.scene:
        return False
    if job.request.book_id.startswith("FlashSeam_"):
        from novel.gateway.probes import seam

        return seam.matches(job)
    if job.request.book_id.startswith("FlashContext_"):
        from novel.gateway.probes import context

        return context.matches(job)
    if job.request.book_id.startswith("FlashObject_"):
        from novel.gateway.probes import objects

        case = objects.match(job)
        return case is not None and job.request.book_id == objects.book(case)
    key = job.schema.key
    if key == RoundKey("W04", "trial"):
        from .registry import voice_book

        p = job.profile
        if not (
            p
            and p.isolated_trial
            and p.plan == "deepseek"
            and voice_book(p.book_id)
            and p.book_id == job.request.book_id
            and p.purpose == "probe"
            and p.route == job.schema.route
            and p.receiver == job.receiver
            and job.stream
            and not job.reviewer
            and not job.review_items
            and not job.request.branch
            and all(type(b.source) is RecordRef and b.source.category == "自拟" for b in job.blocks)
        ):
            return False
        blocks, fmt = W04_BLOCKS, ""
    elif key == RoundKey("W04"):
        blocks, fmt = W04_BLOCKS, ""
    elif key == RoundKey("W01") and job.profile:
        from novel.gateway.approval.document import Verdicts

        blocks = writer_probe()
        fmt = ReplySchema(key, Verdicts, route=job.profile.route).output_format
        if job.review_items or job.stream or job.profile.route != primary(key):
            return False
    elif key == RoundKey("P07") and job.profile:
        blocks = GOOGLE_P07 if not archived() or job.profile.route.model == FLASH else P07_BLOCKS
        fmt = ReplySchema(key, ChapterProbe, route=job.profile.route).output_format
    else:
        return False
    return (
        job.schema.output_format == fmt
        and all(b.scope == "visible" and type(b.source) is RecordRef for b in job.blocks)
        and tuple((b.slot, b.text) for b in job.blocks) == blocks
    )
