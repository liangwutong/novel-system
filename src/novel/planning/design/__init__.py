"""H10. Deliver one provisional decision, never mutate the parent plan."""

import json
from dataclasses import asdict, dataclass, field

from novel.gateway.tools.protocol import fingerprint, require
from novel.planning.split import load
from novel.planning.split.session import Session
from novel.workflow import graph

from . import protocol
from .learn import Learning, Reading, integrate, select
from .protocol import Fact, State, Trial
from .work import Work, current, saved, state

__all__ = ["Design", "Handoff", "Fact", "State", "Trial", "Learning", "Reading"]


@dataclass(frozen=True)
class Handoff:
    task: int
    digest: str
    action: str
    used: tuple[int, ...]
    premises: tuple[str, ...]
    affected: tuple[str, ...]
    changeable: tuple[str, ...]
    private: str = field(repr=False)
    readings: tuple[str, ...] = ()


def _proof(w):
    outcome = w.lookup(w.data["问题"], w.data["核验条件"])
    a = outcome.answers[0]
    if outcome.action == "hold":
        return w.finish(None, blocked="inquiry_missing", missing=[a.gap])
    if outcome.action == "replan":
        return w.finish(None, blocked="changed_premise", missing=[a.gap or a.impact])
    if a.decision == "保留未知" and w.data["是否可跳过"]:
        return w.finish(None)
    return w.finish(
        dict(
            决定=a.decision,
            事实=a.fact,
            结论=a.conclusion,
            证据=a.excerpts,
            支持=a.support,
            缺口=a.gap,
        )
    )


class Design:
    def __init__(self, splitter, parent, ticket, brief, *, read=None, trial=None, learning=None):
        self.s = s = Session(splitter, parent, ticket, brief, None)
        self.read = read
        self.trial = trial
        self.learning = learning

        def admitted(c):
            rows = c.execute(
                """SELECT i.task_id,t.context_hash FROM split_items i
                JOIN split_turns t ON t.book_id=i.book_id AND t.task_id=i.turn_id
                WHERE t.book_id=? AND t.parent=? AND t.ticket=? AND t.card='P04' ORDER BY i.ordinal""",
                (s.book, parent, ticket),
            ).fetchall()
            require(rows and all(r["context_hash"] == s.context for r in rows), "wrong_specialty")
            return [load(c, s.book, r["task_id"]) for r in rows]

        self.nodes = {n.number: n for n in s.db.read(admitted)}
        self.final = next(n for n in self.nodes.values() if n.data["最终交付"])

    def _node(self, task):
        for n in self.nodes.values():
            if task == n.task:
                return n
        raise ValueError("unknown_specialty")

    def schedule(self):
        s = self.s

        def ready(c):
            s.live(c)
            tasks = []
            for n in self.nodes.values():
                row = graph.current(c, s.book, n.task)
                if row["state"] in ("ready", "running") or (
                    row["state"] == "waiting"
                    and not row["reason"]
                    and current(c, s.book, n.task)
                    and not any(
                        graph.current(c, s.book, self.nodes[i].task)["state"] != "done"
                        for i in n.data["前置序号"]
                    )
                ):
                    tasks.append(n.task)
            return tuple(tasks)

        return s.db.read(ready)

    def execute(self, task):
        node = self._node(task)
        w = self.s.db.write(lambda c: Work.begin(c, self, node))
        if node.role == "W02":
            return _proof(w)
        if node.role == "L04":
            value = select(w)
            if not isinstance(value, protocol.Proposal):
                return value
        else:
            value = w.call(protocol.build(w, w.request("main")))
        if (
            node.role == "P05"
            and not value.仍缺什么
            and w.data["可学习"]
            and not any(
                n.role == "L04" and node.number in n.data["前置序号"] for n in self.nodes.values()
            )
            and (
                w.state.mutable
                and w.state.facts
                and w.state.impact == w.data["影响类型"] != "普通"
                or any(
                    r["role"] == "L04" and not r["empty"] and not r["reading"]
                    for r in w.results.values()
                )
            )
        ):
            value = integrate(w, value)
            if not isinstance(value, protocol.Proposal):
                return value
        _, used, _, _, gaps = protocol.unpack(value)
        if gaps:
            return w.finish(
                None, missing=gaps, blocked=None if w.data["是否可跳过"] else "missing_evidence"
            )
        stamp = None
        if w.state.resource_bound or self.trial:
            binding = self.trial(node, value) if self.trial else None
            if binding is not None:
                stamp = binding.check()
            if not stamp and (binding is not None or w.state.resource_bound):
                return w.finish(
                    None,
                    blocked=None if w.data["是否可跳过"] else "unverified_route",
                    missing=["资源与时序见证"],
                )
        return w.finish(value.model_dump(), used, trial=stamp)

    def result(self, *, c=None, waiting=False):
        """A waiting reader may reconstruct the transfer, but cannot dispatch or adopt it."""
        s = self.s
        if c is None:
            return s.db.read(lambda conn: self.result(c=conn, waiting=waiting))
        s.live(c)
        current = graph.current(c, s.book, s.parent)["state"]
        require(
            current in ("ready", "running") or waiting and current == "waiting", "parent_waiting"
        )
        row = saved(c, self, self.final)
        model = protocol.Combined if self.final.role == "P06" else protocol.Proposal
        value = model.model_validate(row["value"])
        action, used, premises, affected, gaps = protocol.unpack(value)
        require(not gaps and [k for k, _ in row["pins"]] == used, "unconfirmed_action")
        direct = self.final.role == "P05"
        return Handoff(
            self.final.task,
            row["digest"],
            action,
            (self.final.task,) if direct else tuple(self.nodes[i].task for i in used),
            tuple(premises),
            tuple(affected),
            tuple(value.拟议决定.可改处) if direct else (),
            value.后果与影响范围.后果 if direct else value.私有理由,
            tuple(row["readings"]),
        )

    def fence(self, c, delivery, *, waiting=False):
        # Only revalidate a previously delivered decision while a child owns the planning turn.
        require(self.result(c=c, waiting=waiting) == delivery, "expired_design")
        return True

    def missing(self, task):
        s = self.s

        def read(c):
            s.live(c)
            node = self._node(task)
            row = current(c, s.book, node.task)
            require(row and row["result"], "missing_result")
            return tuple(json.loads(row["result"])["missing"])

        return s.db.read(read)

    def retry(self, task):
        """One evidence-based correction, preserving the original result and quota."""
        s = self.s
        node = self._node(task)

        def renew(c):
            s.live(c)
            row = current(c, s.book, task)
            t = graph.current(c, s.book, task)
            require(
                t["state"] == "blocked"
                and row
                and row["result"]
                and t["resume_when"] == "review_evidence",
                "not_blocked",
            )
            graph.resume(c, s.book, task, t["resume_when"])
            require(
                fingerprint(asdict(state(c, self, node))) != json.loads(row["result"])["state"],
                "same_evidence",
            )
            graph.claim(c, s.book, task, s.service.runtime.clock.utc_now())
            graph.report(c, s.book, task, row["digest"])
            graph.correct(c, s.book, task, t["reason"])
            c.execute(
                "UPDATE design_work SET retired=digest WHERE book_id=? AND node=? AND retired IS NULL",
                (s.book, task),
            )

        s.db.write(renew)

    def revoke(self, task, digest):
        """Invalidate the selected dependency cone, never every predecessor of P06."""
        s = self.s
        node = self._node(task)

        def invalidate(c):
            s.live(c)
            done = {
                n.number: saved(c, self, n, check=False)
                for n in self.nodes.values()
                if graph.current(c, s.book, n.task)["state"] == "done"
            }
            require(node.number in done and done[node.number]["digest"] == digest, "expired_design")
            affected = {node.number}
            while (
                more := {i for i, r in done.items() if any(k in affected for k, _ in r["pins"])}
                - affected
            ):
                affected.update(more)
            targets = tuple(self.nodes[i].task for i in sorted(affected))
            retained = {
                (self.nodes[i].task, r["digest"]) for i, r in done.items() if i not in affected
            }
            graph.reopen(c, s.book, s.parent, targets, retained=retained)
            c.executemany(
                "UPDATE design_work SET retired=? WHERE book_id=? AND node=? AND retired IS NULL",
                ((digest, s.book, t) for t in targets),
            )
            return targets

        return s.db.write(invalidate)
