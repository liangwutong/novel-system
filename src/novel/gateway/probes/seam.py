"""Q01. Fixed original phrases only. No business permissions or caller-supplied text."""

from dataclasses import dataclass, replace
from hashlib import sha256

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import ReplyError, ReplySchema
from novel.prompts import RoundKey, Route, load_registry
from novel.prompts.compile import Block, Compiled
from novel.prompts.compile.render import measure
from novel.prompts.routes import FLASH, flash

PREFIX = "FlashSeam_"
CASES = ("choice", "echo", "cut", "resume")
RESUMES = ("resume", "resume2")
CUT = RoundKey("Q01", "cut")
_LIMIT = Route("deepseek", FLASH, "off", 12, 40000, "text")
_ECHO = "“末班船停在芦花渡。认准船头那盏青灯。”"
_KEPT = "风停了。门开了。"
_TARGET = _KEPT + "刚把绳结咬开的小毛驴就驮着两筐还带着泥巴的青菜从篱笆后面偷偷溜了出来。"
_TAIL = "墙根下的小毛驴打了个喷嚏。"
_LINES = {
    "echo": (
        ("任务", "接着问句，只写小满刚才的两句答话原文，保留原有的一对中文引号和句号。"),
        ("叙述", "只写直接引语，不附人物动作或说明。"),
        ("现场", "渡口。"),
        ("本书原段", f"卖茶的说：“头班船停在南岸。认红灯。”小满说：{_ECHO}"),
        ("接缝", "老汉没听清，又问小满：“末班船停在哪儿？我怎么认？”"),
    ),
    "cut": (
        ("任务", "接着冒号只写抄在纸上的那三句原文。照原样保留句号，完整抄一遍。"),
        ("叙述", "只交纸面文字，连成一段，不加引号。"),
        ("现场", "学堂里，孩子们在听写。"),
        ("本书原段", f"先生念道：“{_TARGET}”"),
        ("接缝", "小满照原话一字不差地写了下来："),
    ),
    "resume": (
        ("任务", "只续先生改定的末句原文，照录标点，不重写前两句，不加引号。"),
        ("叙述", "只交小满接着写在纸上的文字。"),
        ("现场", f"先生把第三句改成了：“{_TAIL}”"),
        ("接缝", _KEPT),
    ),
    "resume2": (
        ("任务", "补齐小满纸上的听写。前两句已经写好，本次只写先生改定的第三句原文。"),
        ("叙述", "逐字照抄，保留最后一个句号。纸上没有引号、题号或旁白。"),
        ("现场", "先生念完第三句就收卷了。第三句的句号就是本场停笔处。"),
        ("本书原段", f"先生改定的第三句是：“{_TAIL}”"),
        ("接缝", _KEPT),
    ),
}


def book(case):
    if case not in CASES and case != "resume2":
        raise ValueError("seam_case")
    return PREFIX + ("dictation" if case == "cut" or case in RESUMES else case)


@dataclass(frozen=True, slots=True)
class _Cut:
    key = CUT
    route = _LIMIT
    output_format = ""

    def receive(self, *args, **kwargs):
        # A normal stop cannot demonstrate length termination. Never accept a draft.
        raise ReplyError("unexpected_stop", "semantic")


def sample(case, prior=None):
    from novel.gateway.dispatch import Job

    b = book(case)
    payload = dict(case=case)
    if case in RESUMES:
        from novel.core.material.model import digest

        digest(prior)
        payload["first"] = prior
    n = {"resume": 2, "resume2": 3}.get(case, 1)
    req = Request(b, "Q01", n, case, Versions(b, "object", 1, 0, 1, 1, 1, 1, 1), payload)
    if case == "choice":
        # Same uncorrupted W03 exercise as the separate B04 fixture.
        from .repair import _input

        return _input("Q01", req)[0]
    key = RoundKey("W04", "continue" if case in RESUMES else "main")
    schema = _Cut() if case == "cut" else ReplySchema(key, route=flash(key))
    receiver = Receiver(schema.key.card, "deepseek", "cn", 0, False, False)
    blocks = tuple(
        Block(k, v, RecordRef(b, "自拟", i, 1)) for i, (k, v) in enumerate(_LINES[case], 1)
    )
    return Job(req, schema, blocks, receiver, "probe", "当场", 0, 0, stream=True)


def matches(job):
    from novel.gateway.dispatch import Job

    if type(job) is not Job or job.request.request_id not in (*CASES, "resume2"):
        return False
    try:
        expected = sample(job.request.request_id, job.request.payload.get("first"))
    except (ValueError, TypeError, AttributeError):
        return False
    return (
        type(job.schema) is type(expected.schema)
        and job.schema.key == expected.schema.key
        and job.schema.route == expected.schema.route
        and job.schema.output_format == expected.schema.output_format
        and replace(job, schema=expected.schema, profile=None) == expected
    )


def cut_packet():
    """Use the registered W04 prose instruction, with an independent synthetic route."""
    j = sample("cut")
    template = replace(load_registry().resolve(RoundKey("W04")), key=CUT, route=_LIMIT)
    system, user, usage = measure(template, j.blocks, j.budget, "")
    return Compiled(
        template,
        system,
        user,
        j.blocks,
        None,
        (),
        usage,
        j.receiver,
        "probe",
        0,
        0,
        j.request.fingerprint,
        "",
    )


def is_cut(compiled):
    return compiled.template.key == CUT and compiled == cut_packet()


def eligible(profile):
    if profile.key != CUT:
        return False
    packet = cut_packet()
    return (
        profile.book_id == book("cut")
        and profile.purpose == "probe"
        and profile.stream
        and not profile.tools
        and profile.route == packet.template.route
        and profile.receiver == packet.receiver
        and profile.template == packet.template.digest
        and profile.contract == sha256(b"").hexdigest()
    )


def _scene():
    from novel.writing.receive import Scene, count

    size = count(_KEPT + _TAIL)
    return Scene(1, 1, 1, size, size, "风停", "小毛驴打喷嚏", "门开后小毛驴打喷嚏", "动作描写")


def retained(service, prior):
    from novel.gateway.dispatch import journal, require
    from novel.writing.draft.seam import _retained

    call = service.latest(1)
    require(
        service.book == book("cut")
        and call
        and call.attempt == 1
        and call.state == "fragment"
        and call.result_ref == prior,
        "seam_predecessor",
    )
    saved = journal.load(service.db, call)
    require(
        saved
        and saved.key == CUT
        and saved.fingerprint == cut_packet().fingerprint
        and saved.status == saved.result.status == "truncated",
        "seam_predecessor",
    )
    result = saved.result
    require(
        result.request_id
        and result.model == FLASH
        and result.usage
        and result.usage.completion_tokens == _LIMIT.max_output
        and result.reply
        and result.reply.finish_reason == "length",
        "seam_truncation",
    )
    text = result.reply.content
    require(
        _TARGET.startswith(text) and text != _TARGET and _retained(_scene(), text) == _KEPT,
        "seam_fragment",
    )
    return saved


def failed_resume(service):
    """Only one terminal, unaccepted reply can precede the revised fixed exercise."""
    from novel.gateway.dispatch import journal, require

    call = service.latest(2)
    require(
        service.book == book("resume") and call and call.attempt == 1 and call.state == "complete",
        "resume_predecessor",
    )
    saved = journal.load(service.db, call)
    require(
        saved
        and saved.result_ref == call.result_ref
        and saved.key == RoundKey("W04", "continue")
        and saved.status == "schema_error"
        and saved.result.status == "ok"
        and saved.result.model == FLASH
        and saved.result.request_id
        and saved.result.usage
        and saved.result.reply is None,
        "resume_predecessor",
    )
    return call, saved


def check(case, value):
    if case == "choice":
        from .repair import check as verify

        return verify("Q01", value)
    if case in RESUMES and value == _TAIL:
        from novel.writing.draft.seam import join

        return join(_scene(), _KEPT, value) == _KEPT + _TAIL
    return case == "echo" and value == _ECHO
