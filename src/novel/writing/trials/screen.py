"""J07. Screen the actual branch before blind selection. Nothing here publishes a chapter."""

import json
import re
from dataclasses import dataclass, field, replace

from novel.core.material import Domain, Kind, Source, TextVersion
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import DispatchError, journal
from novel.learning.receipts import guard_candidate
from novel.library.alignment import Step, Vector
from novel.library.checks import Request
from novel.library.review import Decision
from novel.prompts import RoundKey
from novel.verify.overlap.external import gap_list, supplements
from novel.verify.overlap.internal import history, scan
from novel.workflow import graph
from novel.writing.receive import Draft

from . import verdict


def _authorized(c, draft):
    r = draft.job.request
    try:
        packet = guard_candidate(c, r.book_id, r.task_id, trial=True)
    except DispatchError:
        return False
    return packet == (draft.fingerprint if draft.job.external else None)


@dataclass(frozen=True, repr=False)
class Report:
    status: str
    digest: str
    reason: str
    # The digest includes the sealed packet. Gateway-bound callables are process local.
    draft: Draft = field(compare=False)
    stamps: tuple[str, ...]
    adjudication: tuple[int, str] | None = None

    def fence(self, c):
        """Only local evidence may be reopened under a book write lock."""
        d = self.draft
        r = d.job.request
        if graph.head(c, r.book_id) != r.expected or not _authorized(c, d):
            return False
        if self.adjudication:
            task, ref = self.adjudication
            row = graph.current(c, r.book_id, task)
            if row["state"] != "done" or row["result_ref"] != ref:
                return False
        review = c.execute(
            """SELECT packet,revoked,decision FROM send_reviews
            WHERE book_id=? AND target_task=? ORDER BY review_id DESC LIMIT 1""",
            (r.book_id, r.task_id),
        ).fetchone()
        return bool(
            review
            and review["packet"] == d.fingerprint
            and not review["revoked"]
            and review["decision"] == "可发送"
            and graph.current(c, r.book_id, r.task_id)["state"] == "done"
            and not any(
                c.execute(
                    "SELECT 1 FROM revoked_sources WHERE book_id=? AND stamp=?", (r.book_id, s)
                ).fetchone()
                for s in self.stamps
            )
        )


# Ambiguous wording requires a reader. Only a later V01 can establish events.
_AMBIGUOUS = re.compile(
    r"[“”‘’「」『』\"？?未没不否若]|准备|打算|想要|听说|据说|声称|假装|答应|承诺|将要|即将|只要|要是|从前|曾经|回忆|想起|梦见|似乎|以为|可能|险些|差点"
)


def _issues(permit, stop, text, doc, prior, viewpoint):
    scenes = permit.proposal.场次与候选材料编号[: permit.stop_scene]
    active = {k for scene in scenes for k in scene.候选材料号}
    results = [
        r.完成标准
        for i, a in enumerate(permit.proposal.必要结果及依据, 1)
        if f"A{i}" in active
        for r in a.预期结果
    ]
    messages = [m for scene in scenes for m in scene.新消息]
    later = {s.停点 for s in permit.proposal.场次与候选材料编号[permit.stop_scene :]}
    later.update(
        r.完成标准
        for i, a in enumerate(permit.proposal.必要结果及依据, 1)
        if f"A{i}" not in active
        for r in a.预期结果
    )
    questions = [
        q for q in scan(doc, (), history=((v.version, ()) for v in prior)) if not q.retained
    ]
    clauses = [s.strip() for s in re.split(r"(?<=[。！？!?])|[\r\n]+", text) if s.strip()]

    def explicit(s, phrase):
        return s.rstrip("。！!…").endswith(phrase.rstrip("。！!…")) and not _AMBIGUOUS.search(s)

    dispute = (
        not explicit(clauses[-1], stop)
        or any(phrase in text for phrase in later.difference(results))
        or any(not any(explicit(s, r) and viewpoint in s for s in clauses) for r in results)
        or messages
        or questions
    )
    if not dispute:
        return ()
    return (
        (f"是否从获准起点写到{stop}即止，未跨界或越权披露", ()),
        *((f"是否实际完成：{r}", ()) for r in results),
        *((f"仅向{'、'.join(m.听者)}披露：{m.可说范围}", ()) for m in messages),
        *((q.reason, q.citations) for q in questions),
    )


def _steps(doc, text, encoder):
    # No V01 events exist before selection. Use actual passages; never substitute plan labels.
    passages = []
    for p in doc.paragraphs:
        line = text[p.start : p.end]
        for match in re.finditer(r"[^。！？!?]+[。！？!?]*", line):
            if match.group().strip():
                passages.append(doc.excerpt(p.number, match.start(), p.number, match.end()))
    vectors = encoder.encode(tuple(q.quote for q in passages)) if passages else ()
    return tuple(
        Step(1, i, q, Vector(encoder.version, tuple(v)), i)
        for i, (q, v) in enumerate(zip(passages, vectors, strict=True), 1)
    )


def _saved_gaps(c, book, candidate):
    # C07 already journals the exact first answer. Its gaps, never a new guess,
    # reconstruct a supplement even after a crash in the second call.
    rows = c.execute(
        """SELECT r.issue,r.version,r.task_id,t.result_ref
        FROM originality_reviews r JOIN tasks t USING(book_id,task_id)
        JOIN dispatch_replies d USING(book_id,task_id,result_ref)
        WHERE r.book_id=? AND r.candidate=? AND r.supplement=0
        AND t.state='done' AND d.status='accepted'""",
        (book, candidate),
    )
    for issue, version, task, ref in rows:
        raw = journal.selected(c, book, task, ref, RoundKey("L07"))
        decision = Decision.model_validate_json(raw)
        if decision.结论 == "补证":
            yield issue, version, [(g.一侧, g.首段, g.末段) for g in decision.缺口]


class Screen:
    def __init__(self, gateway, store, receiver, comparison, *, profile=None, claim):
        self.gateway, self.store, self.receiver = gateway, store, receiver
        self.comparison, self.profile, self.claim = comparison, profile, claim
        self.db = gateway.service.db

    def _open(self, permit, stop, draft, text):
        req = draft.job.request
        scene = draft.scene
        check(
            scene.trial
            and draft.job.schema.key == RoundKey("W04", "trial")
            and req.branch == permit.branch
            and 0 < permit.stop_scene <= len(permit.proposal.场次与候选材料编号)
            and scene.stop
            == stop
            == permit.proposal.场次与候选材料编号[permit.stop_scene - 1].停点,
            "wrong_trial_branch",
        )
        packet = self.gateway.prepare_target(draft.job)
        check(packet.frozen.fingerprint == draft.fingerprint, "changed_trial_packet")
        self.gateway.approval.require(draft.job, packet)
        compiled = packet.compiled
        reading = compiled.reading

        def reopen(c):
            row = c.execute(
                """SELECT a.result_ref,w.origins FROM writing_candidates w
                   JOIN task_calls a USING(book_id,task_id,attempt)
                   JOIN tasks t USING(book_id,task_id,result_ref)
                   WHERE w.book_id=? AND w.task_id=? AND w.mode='trial' AND w.branch=?
                   AND w.chapter=? AND w.scene=? AND w.revision=? AND a.input_sha256=?
                   AND a.state='complete' AND t.state='done'""",
                (
                    req.book_id,
                    req.task_id,
                    req.branch,
                    scene.chapter,
                    scene.number,
                    scene.revision,
                    draft.fingerprint,
                ),
            ).fetchone()
            check(
                row
                and journal.selected(c, req.book_id, req.task_id, row["result_ref"], scene.key)
                == text
                and json.loads(row["origins"])["reading"]
                == (reading.fingerprint if reading else None)
                and graph.head(c, req.book_id) == req.expected
                and _authorized(c, draft),
                "changed_trial_text",
            )
            return history(c, self.store, req.expected)

        prior = self.db.read(reopen)
        source = Source(Domain.CANDIDATE, req.book_id, req.task_id, scene.revision, req.branch)
        data = text.encode()
        version = TextVersion.load(
            self.store, *(self.store.put(source, k, data) for k in (Kind.ORIGINAL, Kind.TEXT))
        )
        return (
            version,
            _issues(permit, stop, text, version, prior, draft.job.viewpoint),
            compiled,
            prior[-1].version if prior else None,
        )

    def job(self, permit, stop, draft, text, task):
        doc, issues, compiled, _ = self._open(permit, stop, draft, text)
        check(issues, "undisputed_trial")
        return verdict.packet(self, permit, draft, doc, issues, compiled, task)

    def run(self, permit, stop, draft, text, *, task=None, commission=(), previous=None):
        doc, issues, compiled, last = self._open(permit, stop, draft, text)
        check(previous is None or previous == last, "wrong_trial_history")
        port = self.comparison
        reading = compiled.reading
        receipts = port.receipts + ((reading,) if reading else ())
        check(
            all(s.selection.grant.subject == self.db.identity.subject for s in port.sources)
            and all(r.use.subject == self.db.identity.subject for r in receipts),
            "comparison_subject",
        )
        identity = fingerprint([draft.fingerprint, doc.text.sha256, permit.approval, stop])
        req = Request(
            "main",
            identity,
            f"第{draft.scene.chapter}章试稿{draft.job.request.task_id}",
            doc,
            _steps(doc, text, port.checks.index.encoder),
            port.background.genre,
            "试写场景经过",
            draft.scene.required,
            "未附独立构想",
            "\n".join(commission) or "未指定原句",
            editable=("正文",),
            locked=("前章",) if last else (),
            previous=last,
            receipts=receipts,
            names=port.names,
        )
        saved = self.db.read(lambda c: tuple(_saved_gaps(c, draft.job.request.book_id, identity)))
        extra = supplements(req, port.sources, saved)
        result = port.checks.check(
            req, port.sources, background=port.background, supplemental=extra
        )
        more = supplements(req, port.sources, gap_list(result))
        if more and self.db.read(lambda c: _authorized(c, draft)):
            result = port.checks.check(
                req, port.sources, background=port.background, supplemental=extra | more
            )
        stamps = {s.stamp for s in result.checked}
        stamps.update(s.grant.fingerprint for _, s in result.permits)
        stamps.update(s.grant.fingerprint for r in receipts for s in r.selections)
        base = Report("pending", "", "source_pending", draft, tuple(sorted(stamps)))

        def report(status, reason, ref=None):
            digest = fingerprint(
                [
                    identity,
                    result.key,
                    [(o.number, o.status, o.task_id) for o in result.outcomes],
                    status,
                    reason,
                    ref,
                ]
            )
            return replace(
                base,
                status=status,
                digest=digest,
                reason=reason,
                adjudication=(task, ref) if ref else None,
            )

        def current():
            return self.db.read(base.fence) and port.checks.current(
                result, req, port.sources, background=port.background
            )

        if not current():
            return report("pending", "source_pending")
        if not result.passed:
            return report("reject", "substantial_overlap")
        if not issues:
            return report("clear", "screened")
        if task is None:
            return report("review", "disputed")
        job = verdict.packet(self, permit, draft, doc, issues, compiled, task)
        status, ref = verdict.adjudicate(self, job, doc, len(issues), base.fence)
        if not current():
            return report("pending", "source_pending")
        return report(status, "adjudicated", ref)
