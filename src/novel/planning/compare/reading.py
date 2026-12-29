"""H08. Revisit a previously adopted decision, never a rival's draft or an old grant."""

import json
from dataclasses import asdict
from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.learning.compose import Composer, KeepOriginal, Target
from novel.learning.question import Topic
from novel.learning.receipts import Context, Ledger
from novel.planning import actions
from novel.planning.alternatives.learning import release
from novel.planning.proposals import select
from novel.planning.proposals.run import _read
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


def _origins(graph, targets):
    """Walk actual result dependencies backwards, not deadlines or matching names."""
    needed = set(targets)
    upper = set()
    for n in reversed(graph.order):
        if n in needed:
            for route in graph.routes[n]:
                for d in route:
                    ref = d.source
                    if isinstance(ref, actions.ResultRef):
                        if ref.version == graph.version:
                            needed.add(ref.action)
                        else:
                            upper.add(ref.action)
    for ref, users in graph.by_record.items():
        if isinstance(ref, actions.ResultRef) and needed.intersection(users):
            upper.add(ref.action)
    return needed, upper


def _prior(c, data, n):
    volume = data.position.volume
    book = data.snapshot.book_id
    graph, whole = volume.graph, volume.book.graph
    local, upper = _origins(graph, (n,))
    # A preparation points to a duty rather than claiming a future result.
    names = {graph.actions[i].行动.简称 for i in local}
    linked = {
        link.责任号 for ch in volume.proposal.近期行动 for link in ch.承接 if link.行动 in names
    }
    upper.update(d.action for d in volume.duties if d.id in linked)
    related, _ = _origins(whole, upper)
    for card, g, targets, source in (
        ("P03", graph, local, RecordRef(book, "分卷计划", volume.index, graph.version)),
        (
            "P01",
            whole,
            related,
            RecordRef(book, "全书计划", whole.version, whole.snapshot.plan + 1),
        ),
    ):
        if not targets:
            continue
        row = c.execute(
            """SELECT u.decision,u.revision,q.released,u.adoption
               FROM learning_uses u JOIN learning_questions q USING(book_id,scope)
               JOIN alternative_rounds a ON a.book_id=u.book_id AND a.scope=u.scope
                  AND a.task_id=u.task_id AND a.packet=u.packet
               WHERE u.book_id=? AND u.plan=? AND a.version=?""",
            (book, canonical(asdict(source)), g.version),
        ).fetchone()
        if not row:
            continue
        decision, version, raw, adoption = row
        info = json.loads(adoption)
        if not any(ref == info["candidate"] for _, ref in info["dependencies"]):
            continue
        # The question used the first proposal's action number. Selection may change the order.
        old = actions.load(c, g.snapshot, version)
        item = next(
            (a for i, a in old.actions.items() if decision == f"{card}_{version}_{i}"), None
        )
        if item:
            for i in targets:
                accepted = g.actions[i]
                if accepted.行动.简称 == item.行动.简称:
                    return source, json.loads(raw)["眼前写法"], accepted.行动.描述


def _topic(fork, restricted):
    plan = fork.plan
    data = plan._inputs()
    position = data.position
    if position.rebuild or position.boundary:
        return
    volume = position.volume.graph
    n = select(volume, data.upstream.values())
    if not n or not (prior := plan.db.read(lambda c: _prior(c, data, n))):
        return
    source, old_question, earlier = prior
    current = volume.actions[n]
    alias = next(k for k, v in data.upstream.items() if v == n)
    row = plan.db.read(lambda c: _read(c, plan.book, data.parent))
    if row:
        check(row["action"] == n, "wrong_topic")
        original = fork.result().original
        view = original.视角
        ref = RecordRef(plan.book, "提案", row["original"], 1)
        draft = original.model_dump()
    else:
        turns = plan._history(data)
        check(
            turns and turns[0].scope["mode"] == "main" and turns[0].decision["next"] == "review",
            "initial_plan_required",
        )
        initial = turns[0].value
        scene = next(s for s in initial.场次与候选材料编号 if alias in s.候选材料号)
        view = scene.视角
        ref = RecordRef(plan.book, "章方案轮", 1, data.parent)
        draft = [a.model_dump() for a in initial.actions() if alias in a.依据]
        check(draft, "initial_plan_required")
    parent = Request(
        plan.book,
        "planning",
        data.parent,
        "study",
        data.snapshot,
        dict(basis=data.basis, action=n, initial=asdict(ref)),
    )
    names = tuple(dict.fromkeys((*restricted, *(m.spelling for m in data.archive.plan.mentions))))
    basis = [
        Block(
            "本书依据", canonical(dict(原问题=old_question, 上层采用=earlier)), source, "private"
        ),
        Block("本书依据", canonical(dict(本章拟案=draft)), ref, "private"),
    ]
    if data.cue:
        basis.append(Block("本书依据", data.cue.pin.quote, data.cue.pin, "private"))
    else:
        basis.extend(
            Block("本书依据", q.quote, q, "private")
            for k, _ in data.start
            if (q := data.aliases.get(k))
        )
    return Topic(
        parent,
        f"P07_{volume.version}_{n}",
        "关键章",
        "规划",
        view,
        position.chapter,
        data.snapshot.last_chapter,
        0,
        Block(
            "任务",
            current.行动.描述,
            RecordRef(plan.book, "分卷计划", position.volume.index, volume.version),
            "private",
        ),
        tuple(dict.fromkeys(basis)),
        Block("可变处", canonical(current.可改范围.model_dump()), ref, "private"),
        Block(
            "外查限制",
            "重核当前可选处。只交匿名写法问题，不得透露专名、原句、计划及既有来源。",
            source,
            "private",
        ),
        names,
        revisit=True,
    )


class Reading:
    def __init__(self, fork, desk, *, restricted=()):
        check(fork.plan.service is desk.service, "wrong_service")
        self.fork, self.desk, self.restricted = fork, desk, restricted
        self.topic = self.raw = None
        self._cache = {}

    def request(self):
        plan = self.fork.plan
        self.raw = None
        self.topic = _topic(self.fork, self.restricted)

        def next_task():
            return plan.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (plan.book,)
                ).fetchone()[0]
            )

        self.raw = release(plan, self.desk, self.topic, next_task)
        return self.raw

    def package(self, read, job, *, selection=None):
        if not self.raw:
            return None
        t, req = self.topic, job.request
        check(
            job.schema.key == RoundKey("P07", "merge")
            and req.parent == t.parent.task_id
            and req.expected == t.parent.expected
            and (job.viewpoint, job.cutoff, job.moment, job.chapter)
            == (t.viewpoint, t.cutoff, t.moment, t.chapter)
            and job.reviewer == self.desk.auditor
            and [b.source for b in job.blocks if b.slot == "本案"] == [t.choice.source],
            "wrong_original",
        )
        permit = self.desk.access(t)
        check(self.desk.release(t) == self.raw, "permission_changed")
        if self.raw not in self._cache:
            self._cache[self.raw] = read(self.raw)
        study = self._cache[self.raw]
        if study is None or not study.offers:
            return None
        gw = self.fork.plan.gateway
        target = Target(
            job,
            sha256(self.raw).hexdigest(),
            study.offers,
            original=t.choice.source,
            prohibited=study.prohibited,
        )
        composer = Composer(gw.authority, resolve=lambda *_: target, learned=study.learned)
        try:
            pkg = composer.prepare(req, job.schema.key)
        except KeepOriginal:
            return None
        if not pkg.links:
            return None
        sources = tuple(s for link in pkg.links for s in study.sources if link.ref == s.ref)

        def context(_):
            check(self.desk.access(t) == permit, "permission_changed")
            return Context(t, permit, t.choice.source.revision, t.decision, sources)

        ledger = Ledger(
            gw,
            composer,
            context=context,
            comparison_reader=study.comparison_reader,
            selection=selection,
        )
        return pkg, ledger, sources
