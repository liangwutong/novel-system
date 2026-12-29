"""G16. Recompute both layouts against immutable receipts. No caller-supplied answers."""

from dataclasses import asdict, replace
from hashlib import sha256

from novel.bootstrap.flash import require
from novel.core.material import Stored
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.gateway.profiles.registry import _answer
from novel.library.processes import Processes
from novel.library.verify import Verifier
from novel.storage.material import LocalMaterialStore, _address
from novel.storage.rights import LocalLedger
from novel.storage.rights.ledger import _entry
from novel.workflow.lease import LeaseService

from . import flash_receipts as flash
from .g16_gateway import _probe_job, _wire
from .g16_sample import RECEIVERS, _prepare, workbook


class _Objects(LocalMaterialStore):
    def put(self, source, kind, data):
        checksum = sha256(data).hexdigest()
        ref = Stored(source, kind, _address(source, kind, checksum), checksum, len(data))
        require(self.read(ref) == data, "changed_sample")
        return ref


class _Rights(LocalLedger):
    def issue(self, grant):
        self.require_active((grant,))

    def require_active(self, grants, *, reading=None):
        # Do not let an audit create a missing grant or reading.
        with self._locked() as entries:
            for grant in grants:
                row = _entry(entries, grant)
                require(reading is None or reading in row["readings"], "unseen_reading")


class _History(flash._Reader):
    def write(self, fn):
        # G01.accept and G02._register look up earlier receipts inside their
        # transaction. Only their existing-record paths can run on this handle.
        require(self.connection.execute("PRAGMA query_only").fetchone()[0], "mutable_book")
        return self.read(fn)


class _Recorded:
    """Compile only. The annotation engines see no dispatch or repair method."""

    def __init__(self, gws):
        self.service = gws.service
        self.committer = gws.committer
        self.authority = gws.authority
        self.route_for = gws.route_for
        self._pick = gws._pick
        self.rows = {}

    def prepare(self, job):
        req, p = job.request, job.profile
        gateway = self._pick(p.key, p)
        original = gateway.prepare(job)
        task = req.task_id
        cap = gateway.registry.require(p, 0)
        call = self.service.latest(task)
        require(
            call and call.state == "complete" and call.attempt in (1, 2), "incomplete_annotation"
        )
        packet = original
        if call.attempt == 2:
            # A B04 format repair is a second, separately metered physical call.
            first = self.service.attempt(task, 1)
            self._record(gateway, job, packet, first, cap, repair_source=True)
            job, packet = gateway._correction(
                job, packet.frozen.fingerprint, lambda _: True, reviewed=False
            )
        self._record(gateway, job, packet, call, cap)
        if packet.correction:
            # Only the corrected reply was committed. Bind its billable source to
            # the same business receipt, without treating it as a selected answer.
            self.rows[original.frozen.fingerprint]["receipt"] = self.rows[
                packet.frozen.fingerprint
            ]["receipt"]
        return original

    def _record(self, gateway, job, packet, call, cap, *, repair_source=False):
        req, p = job.request, job.profile
        fp = packet.frozen.fingerprint
        require(call and call.state == "complete" and call.input_sha256 == fp, "changed_call")
        if fp in self.rows:
            return
        saved = journal.load(self.service.db, call)
        require(
            saved
            and saved.key == p.key
            and saved.fingerprint == packet.compiled.fingerprint
            and saved.status == ("repair_required" if repair_source else "accepted"),
            "wrong_reply",
        )
        result = saved.result
        require(
            result.status == "ok"
            and result.request_id
            and result.model == p.version
            and result.reply
            and result.reply.finish_reason == "stop"
            and not result.reply.refusal
            and not result.reply.tool_calls
            and result.usage,
            "incomplete_reply",
        )
        amount, period, started = flash._cost(gateway, job, packet, result.usage)
        require(cap.issued <= started < cap.expires, "unproved_mode")
        receipt = (
            self.committer.lookup(
                "dispatch", replace(req, payload={"request": req.fingerprint, "packet": fp})
            )
            if not repair_source
            else None
        )
        if not repair_source:
            require(
                receipt
                and receipt.actual == req.expected
                and self.service.db.read(
                    lambda c: c.execute(
                        "SELECT 1 FROM receipts WHERE book_id=? AND receipt_id=? AND task_id=?",
                        (req.book_id, receipt.receipt_id, req.task_id),
                    ).fetchone()
                ),
                "missing_receipt",
            )
        self.rows[fp] = dict(
            space=p.scope.space,
            role=p.key.card,
            variant=p.key.mode,
            mode=p.route.reasoning,
            model=p.version,
            packet=fp,
            profile=p.fingerprint,
            output_limit=p.route.max_output,
            stream=p.stream,
            receipt=receipt.receipt_id if receipt else None,
            request_hash=sha256(packet.wire.body).hexdigest(),
            response_hash=sha256(result.request_id.encode()).hexdigest(),
            finish=result.reply.finish_reason,
            utc=started.isoformat(),
            until=cap.expires.isoformat(),
            period=period,
            elapsed_ns=result.elapsed_ns,
            usage=asdict(result.usage),
            charged_nanoyuan=amount,
            status=saved.status,
            result_ref=call.result_ref,
        )


def _turn(path):
    # L02 may link two events or independently cite a later disclosure and its
    # predecessor. Two unrelated mentions on adjacent pages are not a link.
    if any(link.verified and {4, 5} <= {q.paragraph for q in link.quotes} for link in path.links):
        return True
    prior = set()
    for item in path.disclosures:
        if item.verified:
            if item.data.previous in prior and item.quotes[0].paragraph == 5:
                return True
            if item.quotes[0].paragraph == 4:
                prior.add(item.number)
    return False


def _results(sample, report, verifier, audit, paths):
    # Private control anchors stay out of every model request.
    def anchors(finding):
        return {
            (verifier.records[k].quotes[0].paragraph, verifier.records[k].data.original)
            for k in (finding.item.left, finding.item.right)
        }

    require(
        any(
            f.item.kind == "身份"
            and f.verdict.身份 == "异人"
            and anchors(f) == {(2, "赵全"), (6, "赵全")}
            for f in audit.approved
        ),
        "unchecked_identity",
    )
    require(
        any(
            len(p.members) >= 2
            and any(m.data.event for m in p.members)
            and {4, 5} <= {q.paragraph for m in p.members for q in m.quotes}
            and _turn(p)
            for p in paths.paths
        ),
        "unchecked_volume_turn",
    )
    return dict(
        version=sample.prepared.version,
        coverage=fingerprint(report.chapters),
        layout=fingerprint([asdict(b) for b in sample.batches]),
        chapters=len(report.chapters),
        paragraphs=len(verifier.catalog.lines),
        batches=len(report.annotations),
        open_actions=len(report.open),
        approved=len(audit.approved),
        pending=len(audit.pending),
        paths=len(paths.paths),
        pending_paths=len(paths.pending),
        verified_links=sum(link.verified for p in paths.paths for link in p.links),
        verified_disclosures=sum(item.verified for p in paths.paths for item in p.disclosures),
        pending_proof=fingerprint([list(paths.pending), [f.reason for f in audit.pending]]),
    )


def _layout(cfg, window, meter, svc, permit, replay, *, seam):
    db = svc.db
    service = LeaseService(_History(db.path, db.identity, db.connection), svc.runtime)
    sample = _prepare(cfg, window, svc.runtime.clock.utc_now, seam, _Objects, _Rights)
    require(sample.book == service.book, "wrong_sample")
    scenes, root, roles, decisions, probes, accepted, pins = _wire(
        sample, service, cfg, meter, permit, replay, "L02"
    )
    gws = scenes.gw
    rows = []
    for p in probes.values():
        job = _probe_job(p, root.expected, accepted)
        require(service.latest(job.request.task_id), "incomplete_annotation")
        row = flash._probe(
            gws._pick(p.key, p),
            job,
            lambda v, p=p: _answer(p.key, v.model_dump_json(), sample.book),
            capability=True,
        )
        saved = journal.load(service.db, service.latest(job.request.task_id))
        rows.append(dict(row, elapsed_ns=saved.result.elapsed_ns))
    for p in pins:
        if p.purpose != "probe":
            bound = service.db.read(lambda c, p=p: gws.registry._binding(c, p, 0))
            require(bound and bound["authorization"] == pins[p], "role_changed")
    recorded = _Recorded(gws)
    scenes = sample.scenes(recorded, scenes.profile)
    report = scenes.run()
    require(
        not report.gaps and tuple(b for b, _ in report.annotations) == sample.batches,
        "incomplete_scenes",
    )
    profiles = roles | decisions
    verifier = Verifier(scenes, RECEIVERS["L03"], profiles=profiles)
    audit = verifier.run(verifier.candidates())
    paths = Processes(verifier, RECEIVERS["L02"], profiles=profiles).run()
    rows.extend(recorded.rows.values())
    billed = meter.ledger.db.read(
        lambda c: {
            r[0]
            for r in c.execute(
                "SELECT call_id FROM model_attempts WHERE book=? AND state!='rejected'",
                (sample.book,),
            )
        }
    )
    require({r["packet"] for r in rows} == billed, "unaccounted_attempt")
    return rows, _results(sample, report, verifier, audit, paths)


def read_trial():
    """Only current, licensed G16 originals and their own metered Flash calls."""
    rows = []
    business = {}
    with flash.reading() as (permit, meter, service_for, _):
        for seam, label in ((False, "main"), (True, "seam")):
            with service_for(workbook(seam)) as service:
                group, business[label] = _layout(
                    permit.config, permit.window, meter, service, permit, None, seam=seam
                )
                rows.extend(dict(case=f"{label}_{i}", **r) for i, r in enumerate(group, 1))
        main, other = business.values()
        require(
            main["version"] == other["version"]
            and main["coverage"] == other["coverage"]
            and main["layout"] != other["layout"],
            "layout_mismatch",
        )
        require(len({r["response_hash"] for r in rows}) == len(rows), "reused_response")
        return dict(flash.summary("G16", permit, meter, tuple(rows)), business=business)
