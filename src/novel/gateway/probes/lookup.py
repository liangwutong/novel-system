"""A closed Q02 protocol. Only matching committed tool calls can supply follow-up IDs."""

import json
from dataclasses import dataclass
from hashlib import sha256

from novel.core.material import RecordRef
from novel.gateway.providers import Wire
from novel.gateway.schema import Accepted
from novel.prompts import RoundKey, Route, Template
from novel.prompts.compile import Block, Compiled
from novel.prompts.compile.model import Usage
from novel.prompts.compile.render import display
from novel.prompts.routes import FLASH

from . import tools

KEY = RoundKey("Q02", "lookup")
ROUTE = Route("deepseek", FLASH, "off", 256, 32000, "text")
ENDPOINT = "https://api.deepseek.com"
PERMITTED = ("lookup_shelf",)


@dataclass(frozen=True, slots=True)
class Turn:
    scenario: str
    previous: tuple
    key = KEY
    route = ROUTE
    output_format = ""

    @property
    def body(self):
        return tools.body(self.scenario, self.previous)

    @property
    def template(self):
        return Template(
            KEY, ("Q02",), ROUTE, json.loads(self.body)["messages"][0]["content"], "", ""
        )

    def blocks(self, book):
        # The authority reviews the complete body, including the IDs and tool results.
        return (
            Block(
                "自拟工具请求",
                self.body.decode(),
                RecordRef(book, "工具", len(self.previous) + 1, 1),
            ),
        )


def eligible(key, route, purpose):
    return key == KEY and route == ROUTE and purpose == "probe"


def book(scenario):
    # Keep the first, rejected wider-enum protocol under its original identity.
    return "FlashTools_" + scenario + ("_v2" if scenario == "ok" else "")


def matches(job):
    t = job.schema
    return (
        type(t) is Turn
        and job.purpose == "probe"
        and job.tools == PERMITTED
        and job.request.book_id == book(t.scenario)
        and job.request.task_id == len(t.previous) + 1
        and job.blocks == t.blocks(job.request.book_id)
        and job.receiver.role == KEY.card
        and job.receiver.provider == ROUTE.provider
        and not job.stream
        and not job.reviewer
        and job.attempt == job.step == 1
        and not job.external
        and not job.focus
        and not job.addons
        and not job.scene
        and not job.chapter
        and not job.repair_of
        and not job.review_items
    )


def committed(service, scenario, count):
    from novel.gateway.dispatch import journal

    history = ()
    for n in range(1, count + 1):
        call = service.latest(n)
        if not call or call.state != "complete" or call.attempt != 1:
            raise ValueError("tool_predecessor")
        saved = journal.load(service.db, call)
        if (
            not saved
            or saved.status != "accepted"
            or saved.key != KEY
            or not service.db.read(
                lambda c, n=n, call=call: c.execute(
                    """SELECT 1 FROM tasks t JOIN receipts r USING(book_id,task_id)
                 WHERE t.book_id=? AND t.task_id=? AND t.state='done' AND t.result_ref=? AND r.operation='dispatch'""",
                    (service.book, n, call.result_ref),
                ).fetchone()
            )
        ):
            raise ValueError("tool_uncommitted")
        tools.validate(scenario, history, tools.body(scenario, history), saved.result)
        history += (saved.result,)
    return history


def compile_turn(service, job):
    t = job.schema
    if (
        not matches(job)
        or service.book != job.request.book_id
        or t.previous != committed(service, t.scenario, len(t.previous))
    ):
        raise ValueError("tool_scope")
    raw = t.body
    usage = Usage(ROUTE.window, 1600, ROUTE.max_output, 0, 64, 0, 0, (len(raw),))
    if not usage.fits:
        raise ValueError("tool_window")
    return Compiled(
        t.template,
        t.template.system,
        "\n".join(display(job.blocks)),
        job.blocks,
        None,
        PERMITTED,
        usage,
        job.receiver,
        "probe",
        0,
        0,
        job.request.fingerprint,
        "",
    )


def wire(config, job, compiled):
    if (
        not matches(job)
        or compiled.manifest != job.blocks
        or not any(
            e.provider == ROUTE.provider and e.base_url == ENDPOINT for e in config.endpoints
        )
    ):
        raise ValueError("tool_wire")
    return Wire(
        KEY,
        ROUTE,
        ENDPOINT + "/chat/completions",
        False,
        compiled.usage.input_tokens,
        job.schema.body,
    )


def decode(job, packet, result):
    t = job.schema
    tools.validate(t.scenario, t.previous, packet.wire.body, result)
    if result.reply.tool_calls:
        return Accepted("tool", sha256(result.reply.tool_calls[0]["id"].encode()).hexdigest())
    return Accepted("text", result.reply.content)


def failure(result):
    """Only static classifications, never external text or function arguments."""
    r = result.reply
    if not r or not r.tool_calls:
        return "tool_stop"
    if len(r.tool_calls) != 1:
        return "tool_count"
    a = r.tool_calls[0]
    if not isinstance(a, dict) or set(a) - {"id", "type", "index", "function"}:
        return "tool_fields"
    import re

    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", str(a.get("id", ""))):
        return "tool_identifier"
    f = a.get("function")
    if (
        not isinstance(f, dict)
        or set(f) != {"name", "arguments"}
        or f.get("name") != "lookup_shelf"
    ):
        return "tool_function"
    return "tool_arguments"
