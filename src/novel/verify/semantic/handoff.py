"""V06 contributes attributable evidence to the comparison only. V02 owns the verdict."""

from dataclasses import replace

from novel.core.material import Domain
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile.model import canonical
from novel.verify.review.checklist import Issue
from novel.workflow import graph

from .ledger import results


def attach(context, findings):
    if not findings:
        return context
    issues = list(context.issues)
    basis = dict(context.basis)
    draft = context.aggregate.candidate
    for finding in findings:
        numbers = tuple(
            i
            for i, s in enumerate(context.aggregate.coverage, 1)
            if any(
                q.source.domain == Domain.CANDIDATE
                and p.paragraph == s.paragraph
                and p.start < s.end
                and p.end > s.start
                for q in finding.quotes
                for p in q.spans
            )
        )
        check(numbers, "missing_semantic_coverage")
        answer = finding.answer
        index = len(basis) + 1
        basis[index] = canonical(
            dict(
                复核意见=answer.model_dump(),
                实际出处=[
                    dict(
                        章=draft.chapter
                        if q.source.domain == Domain.CANDIDATE
                        else q.source.local_id,
                        段=q.spans[0].paragraph,
                        起=q.spans[0].start,
                        止=q.spans[-1].end,
                    )
                    for q in finding.quotes
                ],
            )
        )
        issues.append(
            Issue(
                len(issues) + 1,
                "语义复核",
                "只核该问题。对照前后原句、方向、时点与获知层次，复核建议不能替代依据。",
                (index,),
                (),
                numbers,
                missing=answer.建议 == "待查",
            )
        )
    return replace(context, issues=tuple(issues), basis=basis)


def incorporate(basis, findings):
    return fingerprint([basis, [r.basis for r in findings]]) if findings else basis


def supplement(c, store, snapshot, parent):
    from novel.verify.review.ledger import Chain, task_id

    chain = Chain(c, store, snapshot, parent)
    if chain.recheck:
        return
    check(chain.receipt and chain.status == "evidence", "no_review_gap")
    draft = chain.aggregate.candidate
    b = snapshot.book_id
    extra = results(c, store, snapshot, writer=draft.writer, supplement=True)
    require_evidence(chain.verdict, extra)
    root = task_id(c, b)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                root, "check", snapshot.snapshot_id, "补证后再次对照", "V02", chapter=draft.chapter
            ),
        ),
        tuple(graph.Edge(root, n) for n in (chain.root, *(r.task for r in extra))),
    )
    c.execute(
        "INSERT INTO semantic_rechecks VALUES(?,?,?,?,NULL,NULL,NULL)",
        (b, draft.writer, len(chain.refs), root),
    )


def require_evidence(verdict, extra):
    check(
        set(concerns(verdict)) <= {r.concern for r in extra}
        and any(r.answer.建议 != "待查" for r in extra),
        "missing_new_evidence",
    )


def concerns(verdict):
    """A reviewed blocker with a quoted participant is eligible. No trigger from prose alone."""
    from novel.verify.review.protocol import Lookup

    from .model import Concern

    kinds = {"关系": "重要关系", "知情": "披露资格", "未完事项": "行动"}
    found = {}
    for item in verdict.逐项裁定:
        if not isinstance(item, Lookup):
            continue
        for gap in item.待查处:
            kind, _, question = gap.缺哪一步.partition("｜")
            question = question.strip()
            if kind not in kinds:
                continue
            check(
                question
                and question.count("?") + question.count("？") <= 1
                and any(q.材料别号 == "本稿" and gap.对象 in q.引句 for q in item.原句),
                "invalid_semantic_question",
            )
            found.setdefault(
                (item.项号, kind, gap.对象, question),
                Concern(kind, question, gap.对象, kinds[kind], "补查", item.项号),
            )
    return tuple(found.values())


def investigate(audit, receiver, *, profiles=None):
    from . import Investigation, prepare

    state = audit.db.read(audit._read)
    if state.recheck or state.status != "evidence":
        return ()
    findings = []
    for item in concerns(state.result().verdict):
        case = audit.db.read(
            lambda c, q=item: prepare(c, audit.store, audit.snapshot, q, parent=audit.parent)
        )
        worker = Investigation(audit.gateway, audit.store, receiver, case, profiles=profiles)
        while worker.schedule() != "V02":
            worker.execute()
        findings.append(worker.result())
    if any(f.answer.建议 != "待查" for f in findings):
        return audit.supplement()
    return ()
