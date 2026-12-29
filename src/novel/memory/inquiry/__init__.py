"""H02. Limit by planning node or chapter, pair by question ID, and reopen every citation."""

from novel.core.material.model import identifier
from novel.gateway.tools.protocol import require
from novel.workflow import graph

from .protocol import Answer, Outcome, Readback, Topic, answer
from .session import Session

__all__ = ["Answer", "Inquiry", "Outcome", "Readback", "Topic"]


class Inquiry:
    def __init__(self, gateway, search, receiver, *, profiles=None):
        self.gateway = gateway
        self.db = gateway.service.db
        self.search = search
        self.receiver = receiver
        self.profiles = profiles or {}
        require(search.db is self.db and receiver.role == "W02", "wrong_inquiry")

    def run(self, parent, ticket, topics, *, lease=None):
        identifier(ticket)
        all_topics = {t.number: t for t in topics}
        require(
            1 <= len(topics) <= 3
            and len(all_topics) == len(topics)
            and all(
                type(t.number) is int
                and t.number > 0
                and t.question.strip()
                and t.condition.strip()
                and t.query.text.strip()
                and len(t.known) <= 3
                for t in topics
            ),
            "invalid_questions",
        )
        s = Session(self, parent, ticket, topics, lease)
        for topic in topics:
            first = topic.query.first
            last = s.view.cutoff if topic.query.last is None else topic.query.last
            require(
                first >= 1
                and last <= s.view.cutoff
                and all(first <= h.position[0] <= last for h in topic.known)
                and all(first <= ch <= last and 1 <= p <= q for ch, p, q in topic.coverage),
                "outside_scope",
            )
        current = all_topics
        answers = {}
        cover = False
        while current:
            batch, req, task, questions, stored = s.decide(current, cover=cover)
            for row in batch.条目:
                answers[row.题号] = answer(row, s.hits)
            if cover:
                break
            if questions:
                current = s.resolve(req, task, stored, questions, current)
                if current:
                    continue
            # This extra pass covers the entire specified range. It is never a third ranked query.
            full = {
                n: t
                for n, t in all_topics.items()
                if t.hard and t.coverage and answers[n].decision == "保留未知"
            }
            current = s.resolve(req, task, stored, full, all_topics, cover=True) if full else {}
            cover = True
        s.check()
        ordered = tuple(answers[n] for n in all_topics)
        missing = [a for a in ordered if all_topics[a.number].hard and a.decision == "保留未知"]
        if any(not a.alternate for a in missing):

            def block(c):
                require(s.search.view(c, parent) == s.view, "changed_view")
                graph.block(c, s.book, parent, "inquiry_missing", "review_evidence")

            self.db.write(block)
            action = "hold"
        elif missing or any(a.impact == "改变前提" for a in ordered):
            action = "replan"
        elif any(a.decision == "依据充分" and a.citations for a in ordered):
            action = "reapprove"
        else:
            action = "proceed"
        return Outcome(action, ordered, tuple(s.readings), s.check_target)
