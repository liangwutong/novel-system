"""A-group ROAD long serial. D01 locally by default. Explicit --send stops at or before D06."""

import argparse
import json
from dataclasses import replace
from hashlib import sha256

from novel.book import extract
from novel.bootstrap.config import checked_path
from novel.bootstrap.flash import require
from novel.bootstrap.flash_session import session, settled
from novel.core.material import Citation, RecordRef
from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError, journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.tools import Broker
from novel.gateway.tools.protocol import decision_profile
from novel.memory.opening import planning
from novel.prompts import RoundKey
from novel.workflow import graph

from .reading_cases import Commission
from .story_gateway import assemble, standard_roles
from .story_intake import Originals, opening, submission

REQUEST = "ROAD_LONG_A_01"
SERIAL_REQUEST = "ROAD_LONG_DUAL_A"
SINGLE_REQUEST = "ROAD_LONG_A_SINGLE"
GUIDED_REQUEST = "ROAD_LONG_A_GUIDED"
# Frozen single-paragraph experiments only. Named books use the D02 layout.
SINGLE_BUDGET = 740
ROAD_VIEWPOINT = "第三人称限知，跟随罗峥"
ROAD = Commission(
    ROAD_VIEWPOINT,
    """我想看一个跑山送信的小伙子从替人背包袱起家，一路把生意做到九州的男频玄幻故事。山路一到雨季就换地方，走错一步，隔壁村的鸡鸣能把人引到千里外。
罗峥跟着杜师父跑了五年，客人管他叫小杜，连打赏也记在杜家的账上。他天生听得出脚下哪一段路是从别处借来的，至今还没见谁肯为这本事多付一个铜板。
青崖村断邮，正等人把救命的药材运出山。谁先把信交给村里郎中，带回他按过指印的回执，谁就领赏，往后还能挂自己的招牌跑这条线。""",
    """杜柳和罗峥争这趟活，她想保住父亲的驿铺，许给师弟一半进账。上次听她这句话，罗峥白干了两年。
罗峥先送到了，拿到真回执却当着杜柳的面撕了它。杜柳查清缘故，拿赎铺的钱做了件让罗峥很久都忘不掉的事。
青崖村的药最终要运出去，罗峥从这桩赔本买卖里挣到头一位肯认他的老主顾。撕掉的回执不能再拿去领钱。
借路有代价，山口多通一日，路那头就有别处要断一日，讨债的人往往隔几年才找来。罗峥日后靠替人寻路、偿路、养路长本事，渐渐有了自己的跑山班底。
杜柳另起炉灶，替那些被借走了路的村镇追债，手下也带出一批能人。两人的买卖越做越大，有时要拿身家替对方作保，有时非得亲手砸了对方一单大生意。
罗峥把几条商路接成一线以后，青崖村那趟旧账找上门来，他最得意的一条路也得赔出去。顺着这笔债，他发现九州第一大驿道的尽头，有一群活人已经替天下人还了三百年路债。
到全书收尾，罗峥和杜柳得让那群人有路回家，还要让靠这条驿道吃饭的人有活路。两人最终怎么分这笔账，谁留下掌柜的印，谁还肯背着信囊出门，都留给故事去定。""",
)
ORIGINAL = "6c937d2331460c3b085154a7da425c5e8f1f68574f7963029d11a6f41af95ef5"
TARGET = 1_500_000
# Reserve most of I01's output tokens for deliberation. The D02 planner still packs
# whole items and includes adjacent context without assigning it twice.
BATCH_BUDGET = 1400
RECEIVER = Receiver("I01", "deepseek", "cn", None, True, True)
ROLES = {"I01", "I02", "I03", "I04", "B03"}
LAYOUT = {"volume_titles": True, "chapter_titles": True}


def _request(single, guided, serial=False):
    require(type(single) is type(guided) is bool and not (single and guided), "recovery_scope")
    if serial:
        return SERIAL_REQUEST + ("_UNIT" if single else "")
    return GUIDED_REQUEST if guided else SINGLE_REQUEST if single else REQUEST


def study_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--single", action="store_true", help="单段分批的自拟委托")
    group.add_argument(
        "--guided", action="store_true", help="同一自拟委托，单段分批，附引证与覆盖指引"
    )


def _files(cfg, *, single=False, guided=False, serial=False):
    require(
        ROAD.digest() == ORIGINAL and ROAD.viewpoint == ROAD_VIEWPOINT and TARGET == 1_500_000,
        "changed_road",
    )
    root = checked_path(cfg.workspace.parent, cfg.run_dir / (_request(single, guided, serial)))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, data in (("大纲.txt", ROAD.text().encode()), ("清单.json", b"[]")):
        path = checked_path(cfg.workspace.parent, root / name, file=True)
        if not path.exists():
            with path.open("xb") as dst:
                dst.write(data)
        require(path.read_bytes() == data, "changed_road")
    return root


def _source(service, store, *, single=False, guided=False, serial=False):
    def inspect(c):
        row = c.execute(
            "SELECT input_sha256,manifest FROM submissions WHERE book_id=? AND request_id=?",
            (service.book, _request(single, guided, serial)),
        ).fetchone()
        require(row and sha256(row["manifest"]).hexdigest() == row["input_sha256"], "changed_road")
        metadata = json.loads(row["manifest"])
        require(
            len(metadata["files"]) == 1
            and metadata["files"][0]["original_sha256"] == ORIGINAL
            and metadata["target_chars"] == TARGET
            and metadata["form"] == "长篇"
            and metadata["chapters"] is None
            and metadata["viewpoint"] == ROAD.viewpoint
            and metadata["presentation"] == LAYOUT,
            "changed_road",
        )
        rows = extract.read(c, service.book, store)
        version = rows[1].version
        require(
            version.original.sha256 == version.text.sha256 == ORIGINAL
            and [z.citation.quote for z in rows.values()] == ROAD.text().splitlines(),
            "changed_road",
        )
        return version, row["input_sha256"], graph.head(c, service.book)

    return service.db.read(inspect)


def _rights(
    service, store, source, pin, head, *, subdivide=None, compact_extract=None, extend_extract=None
):
    count = source.count if isinstance(source, Originals) else len(source.paragraphs)

    # Lookup is also called inside the commit transaction. Bind registered I02 tasks
    # here, without opening another book transaction while verifying a permission pin.
    def scope(c):
        rows = c.execute(
            """SELECT t.*,b.part FROM tasks t JOIN resolve_batches b USING(book_id,task_id)
            WHERE t.book_id=? AND t.run_id='intake' AND t.root=1 AND t.kind='resolve'
            AND t.acceptance='I02' AND t.snapshot_id=?""",
            (service.book, head.snapshot_id),
        )
        tasks = {r["task_id"]: r for r in rows if graph.valid(c, r)}
        roots = {task for task, r in tasks.items() if r["parent"] == 1}
        parents = {
            task: r["part"] for task, r in tasks.items() if task in roots or r["parent"] in roots
        }
        # A v1 leaf may have a single v2 replacement with the same membership.
        old_leaves = {
            task: r["part"]
            for task, r in tasks.items()
            if r["parent"] in parents and r["revision"] == 1
        }
        issued = {
            task: (r["parent"], r["part"])
            for task, r in tasks.items()
            if r["parent"] in parents or (r["parent"] in old_leaves and r["revision"] == 2)
        }
        parents.update(old_leaves)
        last = c.execute(
            "SELECT max(task_id) FROM tasks WHERE book_id=?", (service.book,)
        ).fetchone()[0]
        # A failed quote review can be replaced by one indexed child. Pin its
        # independent reading, identity and basis before any outbound request.
        review = c.execute(
            """SELECT t.*,s.scope AS review_scope,o.result_ref AS independent
            FROM intent_steps s JOIN tasks t USING(book_id,task_id)
            JOIN intent_outputs o ON o.book_id=s.book_id AND o.step=s.step-1
            JOIN intent_steps p ON p.book_id=o.book_id AND p.step=o.step
            WHERE s.book_id=? AND s.mode='compare' AND p.mode='independent'
            AND t.kind='intent' AND t.snapshot_id=? AND t.acceptance='compare'
            AND NOT EXISTS(SELECT 1 FROM intent_outputs x WHERE x.book_id=s.book_id AND x.step=s.step)""",
            (service.book, head.snapshot_id),
        ).fetchone()
        binding = None
        if review and graph.valid(c, review):
            state = json.loads(review["review_scope"])
            parent = state.get("review_parent")
            if parent and parent == review["parent"]:
                binding = (parent, review["task_id"], state["basis"], review["independent"])
            elif not state.get("indexed") and review["parent"] == 1:
                failed = c.execute(
                    """SELECT count(*) FROM dispatch_replies
                   WHERE book_id=? AND task_id=? AND attempt IN (1,2) AND status='schema_error'""",
                    (service.book, review["task_id"]),
                ).fetchone()[0]
                if failed == 2:
                    binding = (review["task_id"], last + 1, state["basis"], review["independent"])
        children = extract.compact.bindings(
            c, service.book, head.snapshot_id, last, compact_extract, extend_extract
        )
        from novel.book.intent.recovery import binding as intent_binding

        before_intent = not c.execute(
            "SELECT 1 FROM intent_steps WHERE book_id=? LIMIT 1", (service.book,)
        ).fetchone()
        return (
            parents,
            issued,
            last,
            binding,
            children,
            intent_binding(c, service.book, head.snapshot_id, last),
            before_intent,
        )

    parents, issued, last, binding, children, recovery, before_intent = service.db.read(scope)

    def belongs(req, who):
        if req.payload.get("semantic") or (who.role == "I04" and req.payload.get("prior_packet")):
            from novel.book.intent.recovery import belongs as authorized_recovery

            return authorized_recovery(
                recovery,
                req,
                who,
                before_intent=before_intent
                and req.task_id not in children
                and req.task_id not in issued,
            )
        if req.task_id in children:
            return (
                who.role == "I01"
                and req.request_id == f"I01_{req.task_id}"
                and (
                    req.parent,
                    req.payload.get("batch"),
                    req.payload.get("original"),
                    req.payload.get("manifest"),
                )
                == children[req.task_id]
            )
        if binding and req.task_id == binding[1] and who.role == "I03":
            return (
                req.parent == binding[0]
                and req.request_id == f"intent_{req.task_id}"
                and req.payload.get("indexed") is True
                and req.payload.get("mode") == "compare"
                and req.payload.get("basis") == binding[2]
                and req.payload.get("previous") == binding[3]
            )
        if req.parent == 1:
            return req.task_id not in issued
        if who.role != "I02" or req.parent not in parents:
            return False
        # Only the local, no-send subdivision operation can compile prospective children.
        if issued.get(req.task_id) == (req.parent, req.payload.get("part")):
            return True
        return subdivide is not None and parents[req.parent] == subdivide and req.task_id > last

    # Only this submission and same-book derived records enter the intake workers.
    def approved(req, who, purpose):
        return (
            req.expected == head
            and not head.memory
            and req.run_id == "intake"
            and belongs(req, who)
            and purpose == "summary"
            and who.role in ROLES
            and who == replace(RECEIVER, role=who.role)
        )

    def lookup(req, block, who, purpose):
        if not approved(req, who, purpose):
            return None
        ref = block.source
        if isinstance(ref, Citation):
            return pin if source.verify(ref) == block.text else None
        if isinstance(ref, RoundKey):
            if ref.card == who.role and (
                block.scope == "repair"
                and block.reason
                or block.scope == "tools"
                and ref.card == "B03"
                and ref.mode in ("I03", "I04")
            ):
                return pin
            return None
        if (
            not isinstance(ref, RecordRef)
            or ref.book_id != service.book
            or block.scope != "visible"
        ):
            return None
        if ref.category == "委托" and ref.local_id == ref.revision == 1:
            return pin
        if ref.category == "段标" and ref.revision == 1 and ref.local_id <= count:
            return pin
        if (who.role, ref.category) in (
            ("I02", "委托候选"),
            ("I04", "意图分批"),
        ) and ref.revision == 1:
            return pin
        if (
            who.role == "B03"
            and ref.local_id == req.task_id
            and ref.category in ("可读范围", "取证余额")
        ):
            return pin
        return None

    def access(q, p):
        require(
            approved(q.request, q.receiver, q.purpose)
            and q.receiver.role == "B03"
            and q.host in ("I03", "I04")
            and q.allowed == ("回读原段",),
            "outside_road",
        )
        file = source.version(p.focus) if isinstance(source, Originals) else source
        file.verify(p.focus)
        file.excerpt(p.limit.first, p.limit.start, p.limit.last, p.limit.end)
        return pin

    return Authority(lookup), access


class _Reread(Broker):
    def __init__(self, story, store, access):
        super().__init__(story.gateway.service, store, access)
        self.story = story

    def open(self, q, lease, *, final=False):
        # Allocate the child first. A capability probe also occupies a book task ID.
        turn = super().open(q, lease, final=final)
        if turn:
            profiles = self.story.profiles[turn.job.schema.key]
            self.story.probe(decision_profile(profiles, turn.job.tools), send=True)
        return turn


# The single lost I01 transport. No CLI parameter can authorize another incident.
_INCIDENT = "1d29e9d64efea8c35c185f2dfe8a2507784db1f6c6160c0e99045bcce36207a0"


def _incident(call, held, expires):
    identity = (
        f"{call.book_id}/{call.task_id}/{call.attempt}/{call.input_sha256}/"
        f"{call.deadline.isoformat()}/{held}/{expires}"
    )
    return sha256(identity.encode()).hexdigest()


class _FirstRecovery(extract.Extraction):
    """Only an explicit, separately metered attempt 2. No automatic repair or retry."""

    def _submit(self, job, expected, valid, write, *, reread_length=False, reread_extract=False):
        require(not reread_length and not reread_extract, "recovery_scope")
        task = job.request.task_id
        prior = self.service.latest(task)
        require(
            task == 2
            and job.request.payload["batch"] == 1
            and prior
            and prior.state == "unknown"
            and prior.attempt == 1
            and prior.input_sha256 == expected == self.gateway.prepare(job).frozen.fingerprint
            and self.service.runtime.clock.utc_now() >= prior.deadline,
            "recovery_scope",
        )
        follow = replace(job, attempt=2)
        packet = self.gateway.prepare(follow)
        with self.service.heartbeat(self._claim(task)) as lease:
            self.gateway.dispatch(
                follow, lease, expected=packet.frozen.fingerprint, check=valid, write=write
            )


def _billing(service, meter):
    # Include probes, corrections and previous attempts. Never turn an unknown hold into zero.
    book = service.book
    rows = service.db.read(
        lambda c: c.execute(
            "SELECT task_id,attempt,input_sha256 FROM task_calls WHERE book_id=? ORDER BY task_id,attempt",
            (book,),
        ).fetchall()
    )
    attempts = meter.ledger.db.read(
        lambda c: {
            row["call_id"]: row
            for row in c.execute(
                "SELECT call_id,state,held,expires,attempt FROM model_attempts WHERE book=?",
                (book,),
            )
        }
    )
    balance = meter.ledger.balance(book)
    require(set(attempts) == {row[2] for row in rows}, "unreconciled")
    tokens = cost = held = 0
    for task, n, packet in rows:
        call = service.attempt(task, n)
        entry = attempts[packet]
        if entry["state"] == call.state == "unknown":
            held = entry["held"]
            require(
                held > 0
                and task == 2
                and n == entry["attempt"] == 1
                and packet == call.reservation == call.call_id
                and _incident(call, held, entry["expires"]) == _INCIDENT
                and journal.load(service.db, call) is None,
                "unreconciled",
            )
            continue
        if call.state == "rejected" and entry["state"] == "rejected":
            continue
        saved = journal.load(service.db, call)
        require(
            saved and saved.result.model == "deepseek-flash" and saved.result.usage, "unreconciled"
        )
        cost += settled(meter.ledger, book, packet, saved.result.usage)
        tokens += saved.result.usage.total_tokens
    require(cost == balance.settled and held == balance.held, "unreconciled")
    return dict(
        attempts=len(rows),
        tokens=None if held else tokens,
        settled_tokens=tokens,
        unknown_calls=int(bool(held)),
        charged_nanoyuan=cost,
        held_nanoyuan=held,
    )


def run(
    cfg, meter, *, permit=None, replay=None, send=False, through="D06", single=False, guided=False
):
    require(
        type(send) is bool and through in ("first", "replace-first", "I01", "D06"),
        "unsupported_stage",
    )
    require(
        (cfg.space == "replay" and replay is not None and permit is None)
        or (
            cfg.space == "live"
            and replay is None
            and permit is not None
            and permit.config == cfg
            and meter.flash_window.opened
        ),
        "wrong_scope",
    )
    replacing = through == "replace-first"
    request = _request(single, guided)
    require(not replacing or request == REQUEST, "recovery_scope")
    require(not meter.replace_unknown and (not replacing or send), "recovery_scope")
    root = _files(cfg, single=single, guided=guided)
    form, target = "长篇", TARGET
    with submission(
        cfg,
        request,
        root / "大纲.txt",
        root / "清单.json",
        root / "成稿",
        runtime=meter.ledger.runtime,
        form=form,
        target_chars=target,
        viewpoint=ROAD.viewpoint,
        presentation=LAYOUT,
    ) as (service, store):
        source, pin, head = _source(service, store, single=single, guided=guided)
        info = dict(
            space=cfg.space,
            book=service.book,
            outline=ORIGINAL,
            form=form,
            target_chars=target,
            stage="D01",
        )
        info.update(_billing(service, meter))
        if replacing:
            prior = service.latest(2)
            require(
                info["unknown_calls"]
                and not head.memory
                and prior
                and prior.attempt == 1
                and prior.state == "unknown"
                and not service.db.read(
                    lambda c: c.execute(
                        "SELECT 1 FROM late_replies WHERE book_id=? AND task_id=2 AND attempt=1",
                        (service.book,),
                    ).fetchone()
                ),
                "recovery_scope",
            )
            require(service.runtime.clock.utc_now() >= prior.deadline, "still_in_flight")
        elif send and info["unknown_calls"]:
            # Only resume downstream work after the replacement was committed.
            require(
                service.db.read(
                    lambda c: c.execute(
                        "SELECT 1 FROM extract_outputs WHERE book_id=? AND task_id=2 AND batch=1 AND attempt=2",
                        (service.book,),
                    ).fetchone()
                ),
                "unreconciled",
            )
        if send and not head.memory:
            authority, access = _rights(service, store, source, pin, head)
            scope = {"I01"} if replacing else ROLES
            roles = [r for r in standard_roles(RECEIVER) if r.receiver.role in scope]
            accounting = replace(meter, replace_unknown=True) if replacing else meter
            story = assemble(
                cfg, service, authority, accounting, roles, permit=permit, replay=replay
            )
            worker_cls = _FirstRecovery if replacing else extract.Extraction
            worker = worker_cls(
                story.gateway,
                store,
                RECEIVER,
                profile=story.profiles["I01"],
                batch_budget=SINGLE_BUDGET if single or guided else BATCH_BUDGET,
                guided=guided,
            )
            pending = worker.pending() if replacing else worker.schedule()
            if replacing:
                require(1 in pending, "recovery_scope")
            if through == "first" or replacing:
                pending = tuple(b for b in pending if b == 1)
            if pending:
                story.probe("I01", send=not replacing)
                for batch in pending:
                    worker.execute(batch)
            if through == "D06":
                story.probe("I04", send=True)
                opening(
                    story.gateway,
                    store,
                    story.receivers,
                    profiles=story.profiles,
                    intent_profiles=story.for_host("I04"),
                    broker=_Reread(story, store, access),
                )
            info.update(_billing(service, meter))

        def stage(c):
            current = graph.head(c, service.book)
            if current.memory:
                plan = planning(c, current)
                return dict(stage="D06", records=len(plan.records), receipt=plan.receipt)
            scheduled, complete = c.execute(
                """SELECT count(*),count(result_ref) FROM extract_batches
                LEFT JOIN extract_outputs USING(book_id,batch) WHERE book_id=?""",
                (service.book,),
            ).fetchone()
            if scheduled > complete:
                return dict(stage="I01_partial", batches_done=complete, batches_total=scheduled)
            if scheduled and scheduled == complete:
                batches = extract.results(c, service.book)
                return dict(
                    stage="I01",
                    batches_done=complete,
                    batches_total=scheduled,
                    candidates=sum(len(b.candidates) for b in batches),
                )
            return {}

        info.update(service.db.read(stage))
        return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true")
    study_options(parser)
    parser.add_argument(
        "--through", choices=("first", "replace-first", "I01", "D06"), default="D06"
    )
    args = parser.parse_args()
    with session() as (permit, meter):
        try:
            result = run(permit.config, meter, permit=permit, **vars(args))
        except DispatchError as error:
            print(json.dumps(dict(error=str(error), detail=error.diagnostic)), flush=True)
            raise SystemExit(1) from None
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
