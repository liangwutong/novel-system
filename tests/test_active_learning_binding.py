"""G10. Anonymous workbooks use the same registry, controlled probes and accounting as a book."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import Gateway
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH, PRO
from novel.storage.sqlite import Database
from ops.learning_path import roles, workbook
from ops.story_gateway import assemble, standard_roles
from tests import test_library_reading as read
from tests import test_library_selection as pick
from tests.test_commission_extract import meter
from tests.test_provider_response import event
from tests.transport.test_provider_integration import encode

pytestmark = pytest.mark.offline


def test_case_G10_registered_selection_and_reading_workbook(tmp_path, monkeypatch, active_evidence):
    template = Path(__file__).resolve().parents[1] / "config/deepseek.example.toml"
    local = tmp_path / "dual.toml"
    local.write_text(template.read_text().replace("budget_fen = 0", "budget_fen = 10000"))
    cfg = load_config(local, environ={})
    for source in ("scenes", "selection"):
        monkeypatch.setattr("tests.test_library_" + source + ".load_config", lambda *a, **kw: cfg)
    expected = [
        *read.select(3),
        (read.BATCH, read.batch(1, 3)),
        (read.BATCH, read.batch(2, 3)),
        (read.BATCH, read.batch(3, 3)),
        (read.MERGE, read.merged(1, 3)),
    ]
    pending, probed, sent = {}, [], []
    prepare = Gateway.prepare

    def capture(self, job):
        packet = prepare(self, job)
        pending[packet.frozen.fingerprint] = packet
        return packet

    monkeypatch.setattr(Gateway, "prepare", capture)
    with (
        cfg.activate(),
        read.session(tmp_path, lines=pick.TEXT, limit=max(map(len, pick.TEXT))) as d,
        Database(tmp_path / "cost.db", subject=cfg.subject) as catalog,
    ):
        svc = d.selector.gateway.service
        old = d.selector.gateway.authority
        limits = Limits(50, 2000000, 100, 4000000)
        accounting = Accounting(
            Ledger(catalog, svc.runtime),
            tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO)),
        )

        class Tape:
            runtime = svc.runtime

            def __call__(self, raw, *, fingerprint, verified):
                packet = pending.pop(fingerprint)
                assert (
                    verified
                    and sha256(raw).hexdigest() == fingerprint
                    and raw == packet.frozen.data
                )
                body = json.loads(packet.wire.body)
                key = packet.wire.key
                if packet.compiled.purpose == "probe":
                    assert all(line not in body["messages"][-1]["content"] for line in pick.TEXT)
                    value = (
                        pick.STOP
                        if key.card == "L05"
                        else {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
                    )
                    probed.append((key, packet.compiled.tools))
                else:
                    active_evidence(packet.compiled, packet.wire)
                    pair, value = expected.pop(0)
                    assert pair == (key.card, key.mode)
                    assert packet.compiled.reading.use.receiver.role == key.card
                    sent.append(pair)
                frame = event(
                    body["model"],
                    encode(value).decode(),
                    "stop",
                    stream=False,
                    usage=meter(400, 60),
                )
                return (encode(frame | {"id": "synthetic-" + fingerprint[:16]}),)

        def bind(jobs, authority=old):
            return assemble(cfg, svc, authority, accounting, tuple(jobs), replay=Tape())

        with pytest.raises(PermissionError, match="learning_scope"):
            bind(standard_roles(pick.WHO))
        with pytest.raises(PermissionError, match="learning_scope"):
            bind(roles(pick.WHO), replace(old, reader=replace(old.reader, project="another")))

        def open_reader(*, probe=False):
            return workbook(
                cfg,
                svc,
                accounting,
                d.reads,
                receivers={"L05": pick.WHO, "L06": read.WHO},
                authorities={"L05": old, "L06": old},
                display={"L05": d.selector.display, "L06": d.reading.display},
                focus="双向关系",
                budget=d.reading.budget,
                net=d.reading.net,
                replay=Tape(),
                probe=probe,
            )

        with pytest.raises(PermissionError, match="probe_required"):
            open_reader()
        assert not sent and not probed
        scene = workbook(
            cfg,
            svc,
            accounting,
            d.reads,
            receivers={"L05": pick.WHO},
            authorities={"L05": old},
            display={"L05": d.selector.display},
            replay=Tape(),
            probe=True,
            scene_only=True,
        )
        assert scene.reads is d.reads and not sent
        assert set(probed) == {
            (RoundKey("L05", "gather"), tools)
            for tools in ((), ("查范例",), ("扩读原作",), ("查范例", "扩读原作"))
        } | {(RoundKey("P08"), ())}
        reader = open_reader(probe=True)
        assert set(probed) == {
            (RoundKey("L05", "gather"), tools)
            for tools in ((), ("查范例",), ("扩读原作",), ("查范例", "扩读原作"))
        } | {(RoundKey("P08"), ()), (RoundKey("F05"), ())}
        assert len(probed) == 6
        (result,) = reader.run(focus="双向关系")
        assert result.complete and not expected and len(sent) == 6
        assert open_reader().run(focus="双向关系") == (result,)
        assert len(sent) == len(probed) == 6
