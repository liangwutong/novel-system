"""Three fixed B04 exercises, each a first request with locally authored input."""

from dataclasses import replace

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.dispatch import Job
from novel.gateway.schema import Repair, Reply, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, compile_prompt
from novel.prompts.compile.model import canonical
from novel.prompts.routes import flash

from . import objects

PREFIX = "FlashFormat_"
CASES = ("Q01", "Q02", "Q03")


def _recall():
    return dict(
        决定="补查前情",
        目标问题号="待办-1",
        对象="船票",
        旧事="船票交给了谁",
        用途="确认谁能验票上船",
    )


def _input(case, request):
    if case == "Q01":
        from novel.writing.questions.protocol import ANSWERS

        key = RoundKey("W03")
        slots = (
            ("公开任务", "写明由持票人验票上船。"),
            ("视角", "沈禾"),
            ("接缝", "船靠了岸，沈禾走到检票口。"),
            (
                "问题别号与动作",
                "待办-1　第1场　船票在谁手里？　焦点：船票交给了谁　影响：确认谁能验票上船　对象：船票　依据：原句1　允许：补查前情",
            ),
            ("原句", "船票昨晚便已交出。"),
            ("回执", "无相关回执。"),
            ("余额", "补查前情余1次。"),
            ("全局决定", "选补查前情时，对象、旧事、用途依次照抄本题的对象、焦点、影响。"),
        )
        blocks = tuple(
            Block(k, v, RecordRef(request.book_id, "自拟", i, 1))
            for i, (k, v) in enumerate(slots, 1)
        )
        job = Job(
            request,
            ReplySchema(key, ANSWERS, route=flash(key)),
            blocks,
            Receiver("W03", "deepseek", "cn", 0, False, False),
            "probe",
            "沈禾",
            0,
            0,
        )
        return job, _recall()
    if case == "Q02":
        return objects.job("choice", request), dict(
            决定="先查本书", 对象="钥匙", 问题="钥匙在谁手里？"
        )
    item = dict(
        项号=1,
        判定="返修正文",
        范围=[1],
        原句=[
            dict(材料别号="本稿", 段号=1, 引句="沈禾请陆七代交原账册，许川从陆七手中接过原账册。")
        ],
        依据=[
            dict(类型="依据", 编号=1),
            dict(类型="引句", 材料别号="委托1", 段号=1, 引句="沈禾须亲手将原账册交给许川。"),
        ],
        理由="陆七代交，沈禾未亲手交付。",
        待查处=[],
        失效前提=[],
        已查范围=[1],
        最小范围=[1],
        欠缺条件="沈禾亲手交付",
        通过条件="沈禾亲手将原账册交给许川。",
    )
    return objects.job("audit_b", request), dict(覆盖=[1], 逐项裁定=[item], 重大首次披露=False)


def sample(case):
    """Construct a local formatting exercise. No service call, reply journal or failed attempt."""
    if case not in CASES:
        raise ValueError("format_scope")
    book = PREFIX + case
    # V02's output contract and synthetic comparison evolve together. Never
    # reuse a successful format receipt for a different comparison version.
    if case == "Q03":
        book += "_" + objects.book("audit_b").rsplit("_", 1)[-1]
    snapshot = Versions(book, "object", 1, 0, 1, 1, 1, 1, 1)
    req = Request(book, case, 1, "format", snapshot, dict(origin="synthetic", format="fence"))
    job, value = _input(case, req)
    schema = job.schema
    original = compile_prompt(
        req,
        schema.key,
        job.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=0,
        moment=0,
        route=schema.route,
        output_format=schema.output_format,
    )
    # This is a fixed teaching input to T03, never a provider result.
    local = Reply("```json\n" + canonical(value) + "\n```", "stop")
    fix = schema.receive(original, local, check=lambda v: check(case, v))
    if not isinstance(fix, Repair):
        raise ValueError("not_format_only")
    return replace(job, blocks=fix.prompt.manifest), fix


def check(case, value):
    if case == "Q01":
        return value.model_dump() == _recall()
    return objects.check({"Q02": "choice", "Q03": "audit_b"}[case], value)


def _bound(job):
    if type(job) is Job and type(job.schema) is ReplySchema and job.request.run_id in CASES:
        expected, fix = sample(job.request.run_id)
        if (
            job.schema.key == expected.schema.key
            and job.schema.route == expected.schema.route
            and job.schema.output_format == expected.schema.output_format
            and replace(job, schema=expected.schema, profile=None) == expected
        ):
            return fix
    return None


def matches(job):
    return _bound(job) is not None


def correction(job):
    fix = _bound(job)
    if fix is None:
        raise ValueError("format_scope")
    return fix
