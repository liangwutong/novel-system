"""Before dispatch, bind each reviewed reply to the gateway's independent preparation."""

import json
from collections import deque
from dataclasses import replace

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef
from novel.core.runtime import Scope
from novel.gateway.approval import Approvals
from novel.gateway.dispatch.authority import Authority
from novel.storage.commit import Change, Committer
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests import test_gateway_approval as w
from tests.test_commission_verify import transport
from tests.test_lease import Clock


class Script:
    def __init__(self, cfg, service):
        self.cfg, self.service = cfg, service
        self.runtime = service.runtime
        self.calls = []
        self.archived_models = {}
        self.queue = deque()
        self.registered = {}
        self.approval = Approvals(service)

    def expect(self, card, mode, answer, *snippets):
        self.queue.append(((card, mode), answer, snippets))

    def gateway(self, reader=None):
        gw = replay_gateway(
            self.cfg,
            self.service,
            Authority(lambda *_: w.GRANT, reader),
            replay=self,
            approval=self.approval,
        )
        prepare = gw.prepare

        def inspect(job):
            packet = prepare(job)
            key = job.schema.key
            if self.queue and self.queue[0][0] == (key.card, key.mode):
                self.registered.setdefault(packet.frozen.fingerprint, packet.frozen)
            return packet

        gw.prepare = inspect
        return gw

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and self.queue and w.digest(raw) == fingerprint
        frozen = self.registered.pop(fingerprint)
        assert raw == frozen.data
        expected, answer, required = self.queue.popleft()
        data = json.loads(frozen.data)
        locator = data["locator"]
        assert (locator["card"], locator["mode"]) == expected
        body = json.loads(data["body"])
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        message = body["messages"][-1]["content"]
        for snippet in required:
            assert snippet in message
        if expected[0] in ("L05", "L06"):
            assert all(
                x not in message for x in ("雁栈", "陆七", "青石关", "learning_", "用途凭证")
            )
        self.calls.append((expected, message, fingerprint))
        replay, _ = transport(
            (self.cfg, self.service, None, None),
            len(self.calls),
            frozen,
            answer,
            model=self.archived_models.get(expected, "deepseek-flash"),
        )
        response = replay(raw, fingerprint=fingerprint, verified=True)
        replay.finish()
        assert len(replay.receipts()) == 1
        return response


def config(path):
    base = path / "base.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in w.URLS.items())
    )
    conf = path / "profile.toml"
    conf.write_text(
        'space="replay"\nbudget_fen=100\npurposes=["planning","review","summary","writer"]'
    )
    return load_config(conf, base=base, environ={})


def script(db, cfg, *, book=False):
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    if book:

        def start(c, head):
            graph.create(c, "甲", "离线", "s1")
            tasks = []
            for i in range(6):
                n = i * 10
                tasks.append(graph.Task(n + 1, "check", "s1", "课题", "L04"))
                tasks.append(
                    graph.Task(
                        n + 2, "write" if i == 4 else "plan", "s1", "拟发", "创作", chapter=1
                    )
                )
                tasks.append(graph.Task(n + 3, "check", "s1", "审批", "W01"))
            graph.add(c, "甲", "离线", tuple(tasks))
            return Change(
                w.CURRENT, (RecordRef("甲", "委托", 1, 1),), successors=tuple(t.id for t in tasks)
            )

        Committer(db, rt).accept(
            replace(w.request(1), expected=w.ORIGIN), reserved_book="甲", write=start
        )
    return Script(cfg, LeaseService(db, rt))
