"""Replay only selected replies. A scoped correction supersedes claims, not source text."""

import json
from dataclasses import dataclass, field

from novel.book import extract, resolve
from novel.book.extract.protocol import Evidence
from novel.book.extract.results import Candidate
from novel.book.resolve.materials import components
from novel.book.resolve.protocol import Condition
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change

from . import repair, semantic
from .protocol import HARD, Comparison, Independent


@dataclass(frozen=True)
class Verified:
    approved: dict
    conditions: tuple
    groups: tuple
    checks: tuple
    paused: tuple[int, ...]
    unresolved: dict
    receipts: tuple[str, ...]

    @property
    def superseded(self):
        return {g.新旧编号[1]: g.新旧编号[0] for g in self.groups if g.决定 == "明确修订"}

    @property
    def publishable(self):
        return not self.paused


@dataclass
class Review:
    candidates: dict
    groups: list
    uncertain: set
    conditions: list
    count: int
    batch: int
    paragraphs: int
    sources: list
    readings: dict = field(default_factory=dict)
    checks: list = field(default_factory=list)
    approved: set = field(default_factory=set)
    done: set = field(default_factory=set)
    paused: set = field(default_factory=set)
    unresolved: set = field(default_factory=set)
    follow: dict | None = None
    step: int = 0
    corrections: list = field(default_factory=list)
    rewritten: set = field(default_factory=set)
    deferred: dict = field(default_factory=dict)
    semantic_done: bool = False
    reviewed: set = field(default_factory=set)
    review_parent: int | None = None
    challenge: list = field(default_factory=list)
    from_source: list = field(default_factory=list)

    def linked(self, ids):
        ids = set(ids)
        groups = [set(g.候选号) for g in self.groups if g.决定 != "保持不同"]
        groups.extend(set(g) for g in components(self.candidates))
        while True:
            before = len(ids)
            for group in groups:
                if group & ids:
                    ids.update(group)
            if before == len(ids):
                return ids

    def _retire(self, ids):
        # A single 保持不同 row can contain an entire batch of unrelated objects.
        retained = []
        for g in self.groups:
            left = [n for n in g.候选号 if n not in ids]
            if len(left) == len(g.候选号):
                retained.append(g)
            elif g.决定 == "保持不同" and left:
                retained.append(
                    g.model_copy(
                        update=dict(
                            候选号=left,
                            保留对象=left,
                            原称=[v for v in g.原称 if v.候选号 in left],
                            段号与引句=[v for v in g.段号与引句 if v.候选号 in left],
                        )
                    )
                )
        self.groups = retained
        self.conditions = [r for r in self.conditions if r.owner not in ids]
        self.uncertain.difference_update(ids)

    def apply(self, mode, scope, value, data):
        self.follow = None
        self.step += 1
        if scope.get("semantic"):
            semantic.apply(self, scope, value, data)
            return
        if mode == "independent":
            self.readings.update((v.段号, v) for v in value.独读)
            self.follow = dict(
                mode="compare",
                paragraphs=scope["review"],
                retry=scope["retry"],
                context=scope.get("context", []),
            )
        elif mode == "compare":
            # Keep the original hold while rereading, rebinding and reviewing.
            # A later overlapping comparison invalidates the saved basis.
            plan = self.deferred.get(scope.get("late"))
            self.deferred = {
                k: v
                for k, v in self.deferred.items()
                if not set(v["review"]).intersection(scope["paragraphs"])
            }
            if (
                plan
                and value.结论 == "可发布"
                and not data["paused"]
                and not data["unresolved"]
                and set(scope["ids"]) == set(data["approved"])
                and set(plan["review"]) <= set(scope["paragraphs"])
            ):
                self.paused.difference_update(plan["hold"])
                self.unresolved.difference_update(
                    plan["ids"] if plan["mode"] == "I02" else plan["replace"]
                )
                self.unresolved.difference_update(plan.get("carry", ()))
            repair.defer(self, scope, value, data, plan)
            self.corrections.clear()
            self.checks.append(value)
            self.approved.difference_update(scope["ids"])
            self.approved.update(data["approved"])
            self.done.update(scope["paragraphs"])
            self.paused.update(data["paused"])
            self.unresolved.update(data["unresolved"])
            if (
                data["repair"]
                or data["missing"]
                or data["link"]
                or (value.待补原句 and not scope["retry"])
            ):
                retry = set(data["repair"])
                paragraphs = {p.段号 for i in retry for p in self.candidates[i].item.段号与原句}
                paragraphs.update(data["missing"])
                targets = self.linked(retry | set(data["link"]))
                mode = "I01" if paragraphs else ("I02" if targets else "independent")
                review = paragraphs | set(value.待补原句)
                review.update(p.段号 for i in targets for p in self.candidates[i].item.段号与原句)
                self.follow = dict(
                    mode=mode,
                    retry=True,
                    ids=sorted(targets),
                    replace=sorted(retry),
                    paragraphs=sorted(paragraphs or review),
                    review=sorted(review),
                    read=value.待补原句,
                )
        elif mode == "I01":
            replaced = set(scope["replace"])
            if "gaps" in scope:
                disputed = repair.disputed(self, scope, value)
                self.corrections.append(
                    dict(
                        **({"未明示待核": sorted(disputed)} if disputed else {}),
                        旧项=[
                            [n, self.candidates[n].item.原称与内容.model_dump()]
                            for n in scope["replace"]
                        ],
                        原核对=repair.issues(self, scope),
                        本批新号=list(range(self.count + 1, self.count + 1 + len(value.条目))),
                        待回查=[v.model_dump() for v in value.待回查],
                    )
                )
            for n in replaced:
                del self.candidates[n]
            self.approved.difference_update(replaced)
            self.batch += 1
            ids = set(scope["ids"]) - replaced
            for item in sorted(value.条目, key=lambda x: x.局部序号):
                self.count += 1
                self.rewritten.add(self.count)
                loc = tuple(Evidence(**p) for p in data[str(item.局部序号)])
                self.candidates[self.count] = Candidate(self.batch, item, loc)
                ids.add(self.count)
            self._retire(replaced)
            ids = self.linked(ids)
            review = set(scope["review"])
            review.update(p.段号 for i in ids for p in self.candidates[i].item.段号与原句)
            self.follow = dict(
                mode="I02" if ids else "compare",
                retry=True,
                ids=sorted(ids),
                paragraphs=sorted(review),
                context=scope.get("context", []),
            )
            if scope.get("later") or scope.get("later_gaps"):
                self.follow.update(
                    mode="I01",
                    replace=scope["later"],
                    gaps=scope["later_gaps"],
                    review=sorted(review),
                )
        else:
            targets = set(scope["ids"])
            self._retire(targets)
            self.conditions.extend(Condition(**row) for row in data)
            self.groups.extend(value.关联)
            self.uncertain.update(value.未处理编号)
            self.uncertain.update(u.候选号 for u in value.未定项)
            self.follow = dict(
                mode="compare",
                retry=True,
                paragraphs=scope.get("review", scope["paragraphs"]),
                context=scope.get("context", []),
            )
            if scope.get("later"):
                self.follow.update(mode="I02", ids=scope["later"])
        if self.follow and "late" in scope:
            self.follow["late"] = scope["late"]
            if scope.get("expand_context"):
                self.follow["expand_context"] = True


MODELS = {
    "independent": Independent,
    "compare": Comparison,
    "I01": extract.Extract,
    "I02": resolve.Proposal,
}


def state(c, book, *, through_step=None):
    if through_step is not None:
        check(type(through_step) is int and through_step > 0, "unknown_verification")
    base = resolve.results(c, book)
    initial = extract.results(c, book)
    state = Review(
        base.candidates,
        [g for p in base.proposals for g in p.关联],
        {n for p in base.proposals for n in p.未处理编号}
        | {u.候选号 for p in base.proposals for u in p.未定项},
        list(base.conditions),
        len(base.candidates),
        len(initial),
        sum(len(b.coverage) for b in initial),
        [b.result_ref for b in initial] + list(base.receipts),
    )
    for row in c.execute(
        """SELECT s.step,s.mode,s.scope,o.response,o.decision,o.result_ref,
            t.state,t.result_ref AS selected,r.status FROM verify_steps s
            JOIN verify_outputs o USING(book_id,step,task_id)
            JOIN tasks t USING(book_id,task_id)
            LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
            WHERE s.book_id=? AND (? IS NULL OR s.step<=?) ORDER BY s.step""",
        (book, through_step, through_step),
    ):
        check(
            row["step"] == state.step + 1
            and row["selected"] == row["result_ref"]
            and row["status"] == "accepted"
            and row["state"] == "done",
            "incomplete_verification",
        )
        mode = row["mode"]
        state.sources.append(row["result_ref"])
        scope = json.loads(row["scope"])
        model = semantic.schema(scope) if scope.get("semantic") else MODELS[mode]
        state.apply(
            mode,
            scope,
            model.model_validate_json(row["response"]),
            json.loads(row["decision"]),
        )
    return state


def results(c, book, *, through_step=None):
    """Only intake recovery uses a prior complete prefix to authenticate a spent request."""
    s = state(c, book, through_step=through_step)
    count = (
        through_step
        if through_step is not None
        else c.execute("SELECT count(*) FROM verify_steps WHERE book_id=?", (book,)).fetchone()[0]
    )
    check(
        len(s.done) == s.paragraphs and not s.follow and s.step == count,
        "incomplete_verification",
    )
    valid = {
        n: v
        for n, v in s.candidates.items()
        if n in s.approved and not any(p.段号 in s.paused for p in v.item.段号与原句)
    }
    old = {g.新旧编号[1] for g in s.groups if g.决定 == "明确修订"}
    hard = [
        r
        for r in s.conditions
        if r.owner in valid and r.owner not in old and valid[r.owner].item.类别 in HARD
    ]
    # Never let an unbound reference remove a restriction from an otherwise approved obligation.
    while True:
        invalid = {
            r.owner
            for r in hard
            if r.owner in valid and (r.pending or not {r.lhs, r.rhs} - {None} <= valid.keys() - old)
        }
        if not invalid:
            break
        for n in invalid:
            s.paused.update(p.段号 for p in valid.pop(n).item.段号与原句)
    conditions = tuple(r for r in hard if r.owner in valid)
    return Verified(
        valid,
        conditions,
        tuple(g for g in s.groups if set(g.候选号) <= valid.keys()),
        tuple(s.checks),
        tuple(sorted(s.paused)),
        {n: v for n, v in s.candidates.items() if n not in valid},
        tuple(s.sources),
    )


def save(c, current, request, step, ref, response, decision):
    book = request.book_id
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies
          WHERE book_id=? AND task_id=? AND result_ref=? AND status='accepted'""",
        (book, request.task_id, ref),
    ).fetchone()[0]
    c.execute(
        """INSERT INTO verify_outputs
          (book_id,step,task_id,attempt,request_id,result_ref,response,decision)
          VALUES(?,?,?,?,?,?,?,?)""",
        (
            book,
            step,
            request.task_id,
            attempt,
            request.request_id,
            ref,
            canonical(response.model_dump()),
            canonical(decision),
        ),
    )
    return Change(current, (RecordRef(book, "委托核验", step, 1),))
