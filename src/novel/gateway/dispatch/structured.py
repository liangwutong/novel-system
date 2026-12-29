"""One structured task, one optional correction. Only acknowledged refusals advance transport."""

from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial

from novel.gateway.budget import Wait
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.workflow import graph

from . import DispatchError, _commission_review, can_reread, journal, require


def submit(
    gateway, job, claim, *, expected, check, write, reread_length=False, reread_resolution=False
):
    service = gateway.service
    req = job.request
    book, task = req.book_id, req.task_id
    require(
        job.attempt == 1
        and (
            job.purpose == "summary"
            or (job.purpose == "planning" and job.schema.key.card == "B03")
            or (
                job.purpose == "review"
                and job.schema.key.card == "B03"
                and job.schema.key.mode in ("V03", "V06")
            )
            or (
                job.purpose == "review"
                and job.schema.key.card == "W01"
                and job.review_items
                and not job.tools
            )
            or (
                job.schema.key.card
                in {
                    "L04",
                    "W01",
                    "L07",
                    "P01",
                    "P02",
                    "P03",
                    "P04",
                    "P05",
                    "P06",
                    "P09",
                    "A01",
                    "A02",
                    "P07",
                    "P08",
                    "F01",
                    "F02",
                    "F03",
                    "F04",
                    "F05",
                    "V02",
                    "V03",
                    "V06",
                    "W05",
                    "W06",
                }
                and not job.review_items
                and not job.tools
            )
        ),
        "structured_scope",
    )
    base = gateway.prepare(job)
    require(base.frozen.fingerprint == expected, "request_changed")

    def state(c):
        current = graph.current(c, book, task)
        if current["retry_utc"]:
            delay = (
                datetime.fromisoformat(current["retry_utc"]) - service.runtime.clock.utc_now()
            ).total_seconds()
            if delay > 0:
                raise Wait("backoff", delay)
        first = c.execute(
            """SELECT a.attempt,a.input_sha256,r.status FROM task_calls a
            JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
            WHERE a.book_id=? AND a.task_id=? AND a.state='complete'
            ORDER BY a.attempt LIMIT 1""",
            (book, task),
        ).fetchone()
        return current, first

    # A changed packet needs its own W01 approval. Never re-send it through plain repair.
    allowed = {} if job.reviewer else {"repair_required": "repair"}
    if can_reread(job):
        allowed["schema_error"] = "rebuild"
    if reread_resolution:
        _, rejected = service.db.read(state)
        require(
            not reread_length
            and (job.schema.key.card == "I02" or job.schema.key == EXTENDED_EXTRACT)
            and rejected
            and rejected["attempt"] == 1
            and rejected["input_sha256"] == expected
            and rejected["status"] == "schema_error",
            "reread_source",
        )
        allowed["schema_error"] = "rebuild"
    if not reread_length and job.schema.key.card == "B03" and _commission_review(job):
        # Only an empty, truncated *second* decision can require this special
        # recovery. A visible stop, rejection or saved answer keeps its own path.
        second = service.attempt(task, 2)
        stopped = (
            journal.load(service.db, second)
            if second and second.state in ("fragment", "complete")
            else None
        )
        if (
            stopped
            and stopped.status == "truncated"
            and stopped.result.reply
            and not stopped.result.reply.content
        ):
            deliver = gateway.recover_read(job, expected, claim)
            current, _ = service.db.read(state)
            if current["state"] == "blocked":
                require(current["reason"] == "truncated", "extraction_rejected")
                service.db.write(lambda c: graph.resume(c, book, task, "rebuild"))
            lease = claim(task)
            try:
                with service.heartbeat(lease):
                    return deliver(lease, check, write)
            except Wait as wait:
                until = service.runtime.clock.utc_now() + timedelta(seconds=wait.seconds)
                service.wait(lease, str(wait), until)
                raise
        # Only a subsequent resume may re-evaluate a stopped intake decision.
        first = service.attempt(task, 1)
        if first and first.state in ("fragment", "complete"):
            saved = journal.load(service.db, first)
            reread_length = bool(saved and saved.status == "truncated")
    if reread_length:
        # Explicit recovery of a known final length response. Never promote
        # partial JSON to a business result or settle an unconfirmed transport.
        gateway.finish_length(job, expected, claim)
        allowed["truncated"] = "rebuild"
    for turn in range(2):
        current, first = service.db.read(state)
        last = service.latest(task)
        following = first and first["status"] in allowed
        if following:
            logical = replace(job, attempt=first["attempt"])
            approval = first["input_sha256"]
            condition = allowed[first["status"]]
            if current["state"] == "blocked":
                require(last.attempt == first["attempt"], "extraction_rejected")
                service.db.write(lambda c, why=condition: graph.resume(c, book, task, why))
            send = gateway.repair if condition == "repair" else gateway.reread
            if reread_resolution:
                send = partial(gateway.reread, resolution=True)
            elif first["status"] == "truncated":
                send = partial(gateway.reread, length=True)
        else:
            number = last.attempt + int(last.state == "rejected") if last else 1
            logical = replace(job, attempt=number)
            approval = expected if number == 1 else gateway.prepare(logical).frozen.fingerprint
            send = gateway.dispatch
        lease = claim(task)
        try:
            with service.heartbeat(lease):
                return send(logical, lease, expected=approval, check=check, write=write)
        except Wait as wait:
            until = service.runtime.clock.utc_now() + timedelta(seconds=wait.seconds)
            service.wait(lease, str(wait), until)
            raise
        except DispatchError as error:
            # Return a rejected plan or commission audit to the caller first.
            # Only a subsequent resume may spend the one re-reading attempt.
            if (
                turn
                or following
                or str(error) not in allowed
                or (
                    (job.purpose == "planning" or _commission_review(job))
                    and str(error) == "schema_error"
                )
            ):
                raise
            # Re-enter only after the journal and graph recorded a correctable response.
            require(service.db.read(state)[1] is not None, "repair_source")
