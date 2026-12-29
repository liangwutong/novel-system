"""H09. A planning decision may request one bounded specialty graph."""

from dataclasses import replace

from novel.core.material import RecordRef
from novel.core.material.model import identifier
from novel.gateway.tools.protocol import Proceed, Read, Return, require
from novel.storage.commit import Change
from novel.workflow import graph

from .items import install, load, reusable
from .protocol import Ask, Brief, Look, Need, Node, Plan, Reuse
from .session import Session

__all__ = ["Brief", "Node", "Plan", "Splitter", "load"]


def _reuse(s, turn, request):
    entry = next((r for i, r in enumerate(turn.choices, 1) if turn.answer.成果号 == f"R{i}"), None)
    require(entry, "unknown_result")
    target = entry[0]

    def link(c, current):
        require(entry in reusable(c, s, request), "expired_result")
        if not c.execute(
            "SELECT 1 FROM dependencies WHERE book_id=? AND task_id=? AND prerequisite=?",
            (s.book, s.parent, target),
        ).fetchone():
            graph.add(
                c,
                s.book,
                s.run_id,
                (),
                (graph.Edge(s.parent, target, graph.current(c, s.book, target)["revision"]),),
            )
        return Change(current, (RecordRef(s.book, "复用", target, 1),))

    req = replace(turn.request, task_id=s.parent, parent=None, payload={"target": entry})
    s.committer.apply("split_reuse", req, guard=s.live, write=link)
    require(entry in s.db.read(lambda c: reusable(c, s, request)), "expired_result")
    return Plan("复用", turn.answer.理由, reused=target)


class Splitter:
    def __init__(self, gateway, inquiry, *, profiles=None):
        require(gateway.service is inquiry.gateway.service, "inquiry_scope")
        self.gateway = gateway
        self.inquiry = inquiry
        self.db = inquiry.db
        self.profiles = profiles or {}

    def _proof(self, s, turn, ask):
        topic = s.brief.topic
        require(topic, "no_evidence_scope")
        item = turn.answer
        if isinstance(item, Read):
            arg = item.条目[0]
            hit = topic.known[int(arg.材料编号[1:]) - 1]
            ch, p = hit.position
            require(
                arg.起段偏移 <= 0 <= arg.止段偏移
                and arg.止段偏移 - arg.起段偏移 < 3
                and p + arg.起段偏移 >= 1,
                "outside_scope",
            )
            if s.view.allowed is not None:
                window = {(ch, i) for i in range(p + arg.起段偏移, p + arg.止段偏移 + 1)}
                require(window <= {x.position for x in s.view.allowed}, "outside_scope")
            intent = f"{arg.疑点}。将第{hit.position[0]}章第{hit.position[1]}段前后偏移{arg.起段偏移}至{arg.止段偏移}交复核。"
        elif isinstance(item, Look):
            intent = f"{item.对象}，{item.具体问题}。已有线索：{item.已有线索}"
        else:
            require(set(item.范围) <= set(ask.可改范围), "outside_parent")
            intent = f"{item.对象}，{item.问题}"
        q = replace(
            topic,
            question=topic.question + "。" + intent,
            condition=topic.condition + "。" + (arg.用途 if isinstance(item, Read) else item.用途),
        )
        outcome = self.inquiry.run(s.parent, "proof_" + str(turn.task), (q,))
        return Plan("补证", intent, evidence=outcome)

    def run(self, parent, ticket, brief: Brief, *, lease=None):
        identifier(ticket)
        identifier(brief.objective)
        require(
            brief.question.strip()
            and brief.decision.strip()
            and brief.acceptance.strip()
            and all(k.strip() for k in brief.editable),
            "missing_decision",
        )
        s = Session(self, parent, ticket, brief, lease)
        turn = s.decide()
        if turn is None or isinstance(turn.answer, Proceed):
            return Plan("继续")
        if isinstance(turn.answer, Return):
            return Plan("退回", turn.answer.受影响的事)
        request = turn.answer
        if not isinstance(request, Ask):
            return self._proof(s, turn, None)
        decision = s.decide(request)
        result = decision.answer
        if isinstance(result, Reuse):
            return _reuse(s, decision, request)
        if isinstance(result, Need):
            return self._proof(s, decision, request)
        return install(s, decision, request, result)
