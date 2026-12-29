"""T12. Bind a W04 scene to a single approved reply. No publication capability."""

from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from typing import TYPE_CHECKING

from novel.core.material import Citation, RecordRef, Request
from novel.core.rights import Receiver
from novel.gateway.dispatch import Delivery, Gateway, Job, journal, require
from novel.gateway.schema import ReplyError, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget, External
from novel.prompts.compile.materials import visible
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph
from novel.workflow.lease import Lease

from .prose import Scene, accepts, count, rejection

if TYPE_CHECKING:
    from novel.gateway.profiles.registry import Profile

__all__ = ["Draft", "Scene", "accepts", "count", "prepare"]


def _hash(text):
    return sha256(text.encode()).hexdigest()


def _origins(compiled):
    blocks = []
    for b in compiled.manifest:
        ref = asdict(b.source)
        if isinstance(b.source, Citation):
            del ref["quote"]
        blocks.append([b.slot, ref, _hash(b.text)])
    return canonical(
        {"blocks": blocks, "reading": compiled.reading.fingerprint if compiled.reading else None}
    )


def _task(c, request, scene):
    task = graph.current(c, request.book_id, request.task_id)
    require(
        task["kind"] == ("trial" if scene.trial else "write")
        and task["run_id"] == request.run_id
        and task["snapshot_id"] == request.expected.snapshot_id
        and task["revision"] == scene.revision
        and task["chapter"] == scene.chapter
        and (not scene.trial or (task["parent"] is None and request.parent is None)),
        "wrong_draft_task",
    )
    return bool(task["optional"])


@dataclass(frozen=True, slots=True)
class Draft:
    scene: Scene
    job: Job = field(repr=False)
    fingerprint: str

    def _packet(self, gateway):
        scene, job = self.scene, self.job
        req = job.request
        require(
            req.payload.get("draft") == asdict(scene)
            and job.schema.key == scene.key
            and job.stream
            and job.chapter == scene.chapter
            and job.scene == scene.number
            and req.branch,
            "changed_draft",
        )
        packet = gateway.prepare(job)
        require(packet.frozen.fingerprint == self.fingerprint, "changed_draft")
        return packet

    def submit(self, gateway: Gateway, lease: Lease) -> Delivery:
        scene, job = self.scene, self.job
        req = job.request
        origins = _origins(self._packet(gateway).compiled)

        def write(c, current, accepted, ref):
            _task(c, req, scene)
            text = accepted.value
            c.execute(
                """INSERT INTO writing_candidates
                (book_id,task_id,attempt,request_id,branch,chapter,scene,revision,mode,chars,text_sha256,origins)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    req.book_id,
                    req.task_id,
                    job.attempt,
                    req.request_id,
                    req.branch,
                    scene.chapter,
                    scene.number,
                    scene.revision,
                    "trial" if scene.trial else "main",
                    count(text),
                    _hash(text),
                    origins,
                ),
            )
            out = RecordRef(
                req.book_id, "试稿" if scene.trial else "待核稿", req.task_id, scene.revision
            )
            return Change(current, (out,))

        def validate(value):
            problem = rejection(value, scene)
            if problem:
                raise ReplyError(problem, "semantic")
            return True

        return gateway.dispatch(
            job,
            lease,
            expected=self.fingerprint,
            check=validate,
            write=write,
        )

    def read_trial(self, gateway: Gateway, delivery: Delivery) -> str:
        """Only a matching isolated trial may be read, never returned as a source or evidence."""
        req = self.job.request
        require(
            self.scene.trial
            and self.job.schema.key == RoundKey("W04", "trial")
            and delivery.fingerprint == self.fingerprint
            and delivery.receipt.outputs
            == (RecordRef(req.book_id, "试稿", req.task_id, self.scene.revision),),
            "trial_scope",
        )
        self._packet(gateway)
        service = gateway.service
        row = service.db.read(
            lambda c: c.execute(
                """SELECT w.attempt,w.text_sha256 FROM writing_candidates w
                JOIN receipts r USING(book_id,operation,request_id)
                WHERE w.book_id=? AND w.task_id=? AND w.branch=? AND w.mode='trial'
                  AND w.revision=? AND r.receipt_id=?""",
                (
                    req.book_id,
                    req.task_id,
                    req.branch,
                    self.scene.revision,
                    delivery.receipt.receipt_id,
                ),
            ).fetchone()
        )
        call = service.latest(req.task_id)
        require(
            row
            and call
            and call.state == "complete"
            and call.attempt == row["attempt"]
            and call.input_sha256 == self.fingerprint,
            "unavailable_trial",
        )
        saved = journal.load(service.db, call)
        require(
            saved
            and saved.status == "accepted"
            and saved.key == self.job.schema.key
            and _hash(saved.result.reply.content) == row["text_sha256"],
            "unavailable_trial",
        )
        return saved.result.reply.content


def prepare(
    gateway: Gateway,
    request: Request,
    scene: Scene,
    *,
    blocks: tuple[Block, ...],
    receiver: Receiver,
    reviewer: Receiver,
    viewpoint: str,
    cutoff: int,
    moment: int,
    external: External | None = None,
    step: int = 1,
    attempt: int = 1,
    budget: Budget | None = None,
    profile: "Profile | None" = None,
) -> Draft:
    """Use the current approved public assignment. T02 places the seam after optional reading."""
    require(request.branch and viewpoint.strip() and reviewer.role == "W01", "draft_scope")
    require(
        sum(b.slot == "接缝" for b in blocks) == 1
        and all(b.slot in {"叙述", "现场", "规则", "本书原段", "接缝"} for b in blocks)
        and not any(
            isinstance(b.source, RecordRef) and b.source.category in ("试稿", "待核稿")
            for b in blocks
        )
        and visible(request, scene.key, blocks, "writer", cutoff, moment) == blocks,
        "draft_materials",
    )
    optional = gateway.service.db.read(lambda c: _task(c, request, scene))
    bound = replace(request, payload={"source": request.fingerprint, "draft": asdict(scene)})
    task = Block(
        "任务",
        scene.instruction(viewpoint),
        RecordRef(request.book_id, "执笔任务", request.task_id, scene.revision),
    )
    job = Job(
        bound,
        ReplySchema(scene.key, route=gateway.route_for(scene.key, profile)),
        (task, *blocks),
        receiver,
        "writer",
        viewpoint,
        cutoff,
        moment,
        reviewer=reviewer,
        stream=True,
        chapter=scene.chapter,
        scene=scene.number,
        step=step,
        attempt=attempt,
        external=external,
        budget=budget or Budget(),
        optional=optional,
        profile=profile,
    )
    packet = gateway.prepare(job)
    if external is not None:
        selected = job.with_selection(external, packet.compiled)
        if selected.external != external:
            job = selected
            packet = gateway.prepare(job)
    return Draft(scene, job, packet.frozen.fingerprint)
