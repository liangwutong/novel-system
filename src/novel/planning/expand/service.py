"""Atomic trial-pair receipt. There is no action, memory or writer publication here."""

from dataclasses import replace

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .engine import expand
from .protocol import KEY, Blocked, Existing, New, Pair

_RULES = """本轮只交试写，不交比较项。按照共同清单的支名、起点、视角、准用材料与可改位置展开。清单给出完整基案时只回基案指纹、共同停点和两案可变处。否则一并交完整基案。受阻只交试写受阻为真与非空依据，逐条引用本次材料的别号、段号和原文。
只在共同清单可改位置安排变化，逐项继承可变处和保留边界。保留原定结果、受众和指定场合，场合未限定时才可具体安排。
同位用必要行动、可选行动、场次三种原表，原序从1起。例如 {"模式":"同位替换","分支标记":"甲","完整替换项":[]}。各支独立。原定位按顺序为必要行动A1、其结果A1:1、可选行动O1、场次S1、其问题S1:1。整表用小写字母加正整数，必要与可选行动共用a，结果r，场次s，问题定位用场次键加冒号和项序。可选行动的结果键为空。多对多列逐边对应，其余逐边对应填空列表。新增与删除也登记来源映射。整表中依据用共同基案的A号、M号、R号或拟议，前提用本支结果键或M号，场次候选材料号、消息来源、问题关联用本支行动键或获准材料号。
引用表逐项列非空指向，目标列表顺序须对应业务项。行动列结果、依据、前提1、前提2等各组及先于指定的行动。场次列材料、执行结果、消息1等来源。问题和后续或外部指向列关联号。比如 {"使用者":"a3","字段位置":"前提1","新目标":["r2"]}。不能用来源映射代替引用。"""


def results(c, snapshot, task_id):
    """Recover only the accepted, complete pair (or grounded refusal) of this snapshot."""
    row = c.execute(
        """SELECT p.*,t.state,t.result_ref AS selected,d.status FROM trial_expansions p
        JOIN tasks t ON t.book_id=p.book_id AND t.task_id=p.task_id AND t.parent=p.parent
        LEFT JOIN dispatch_replies d ON d.book_id=p.book_id AND d.task_id=p.task_id AND d.result_ref=p.result_ref
        WHERE p.book_id=? AND p.task_id=?""",
        (snapshot.book_id, task_id),
    ).fetchone()
    check(
        row
        and row["state"] == "done"
        and row["selected"] == row["result_ref"]
        and row["status"] == "accepted"
        and row["snapshot_id"] == snapshot.snapshot_id
        and graph.head(c, snapshot.book_id) == snapshot,
        "invalid_trial_receipt",
    )
    data = [row[k] for k in ("scope", "packet", "result_ref", "outcome")]
    check(row["digest"] == fingerprint(data), "changed_trial")
    model = Pair if row["decision"] == "pair" else Blocked
    return model.model_validate_json(row["outcome"])


class TrialRun:
    def __init__(self, gateway, common, receiver, blocks, *, profile=None):
        self.gateway = gateway
        self.service = gateway.service
        self.common = common
        self.receiver = receiver
        self.blocks = tuple(blocks)
        self.profile = profile

    def job(self):
        common = self.common
        req = common.request
        check(req.book_id == self.service.book and not req.branch, "wrong_trial_book")
        if common.base:
            check(fingerprint(common.base.model_dump()) == common.base_digest, "changed_base")
        inventory = common.manifest()
        if common.base:
            inventory.update(基案指纹=common.base_digest, 完整基案=common.base.model_dump())
        source = RecordRef(req.book_id, "试写", req.task_id, common.turn)
        blocks = (
            *self.blocks,
            Block("共同清单", canonical(inventory), source, scope="private"),
            Block("试写要求", _RULES, source, scope="private"),
        )
        model = Existing if common.base else New
        schema = ReplySchema(
            KEY, (model, Blocked), selector=None, route=self.gateway.route_for(KEY, self.profile)
        )
        return Job(
            replace(req, payload=dict(scope=common.scope)),
            schema,
            blocks,
            self.receiver,
            "planning",
            "试写展开",
            req.expected.last_chapter,
            0,
            chapter=common.chapter,
            step=common.turn,
            profile=self.profile,
        )

    def _claim(self, task):
        return self.service.claim(
            task,
            "trial",
            LogicalKey(f"{self.service.book}.task", "planning", "root", "P07", "trial", task),
        )

    def _prior(self, c, packet):
        common = self.common
        req = common.request
        book, task = req.book_id, req.task_id
        row = graph.current(c, book, task)
        check(
            graph.head(c, book) == req.expected
            and row["acceptance"] == "P07.trial"
            and row["chapter"] == common.chapter
            and row["parent"] == req.parent
            and row["run_id"] == req.run_id
            and row["snapshot_id"] == req.expected.snapshot_id,
            "trial_scope",
        )
        prior = c.execute(
            """SELECT scope,packet,task_id FROM trial_expansions
            WHERE book_id=? AND parent=? AND snapshot_id=? AND chapter=? AND turn=?""",
            (book, req.parent, req.expected.snapshot_id, common.chapter, common.turn),
        ).fetchone()
        if prior:
            check(
                prior["scope"] == common.scope
                and prior["packet"] == packet
                and prior["task_id"] == task,
                "trial_replaced",
            )
            return results(c, req.expected, task)
        check(graph.current(c, book, req.parent)["state"] == "waiting", "expired_trial_parent")
        return None

    def execute(self):
        job = self.job()
        packet = self.gateway.prepare(job).frozen.fingerprint
        db = self.service.db
        prior = db.read(lambda c: self._prior(c, packet))
        if prior:
            return prior
        common = self.common
        req = job.request
        outcome = None

        def validate(value):
            nonlocal outcome
            try:
                outcome = expand(common, value)
            except ValueError:
                return False
            return True

        def write(c, current, accepted, ref):
            check(
                outcome is not None and current == req.expected and self._prior(c, packet) is None,
                "wrong_trial",
            )
            decision = "pair" if isinstance(outcome, Pair) else "blocked"
            content = canonical(outcome.model_dump())
            digest = fingerprint([common.scope, packet, ref, content])
            c.execute(
                "INSERT INTO trial_expansions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    req.book_id,
                    req.task_id,
                    req.parent,
                    current.snapshot_id,
                    common.chapter,
                    common.turn,
                    common.scope,
                    packet,
                    ref,
                    decision,
                    content,
                    digest,
                ),
            )
            return Change(current, (RecordRef(req.book_id, "试写结果", req.task_id, common.turn),))

        submit(self.gateway, job, self._claim, expected=packet, check=validate, write=write)
        return db.read(lambda c: results(c, req.expected, req.task_id))
