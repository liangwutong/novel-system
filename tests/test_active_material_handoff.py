"""Consume the exact reviewed question and a continuous reading on the current route."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.core.rights import RightsError, Window
from novel.gateway.providers import compile_request
from tests import test_learning_compose as compose
from tests import test_library_selection as pick
from tests.test_active_intake import commission as commission
from tests.test_active_learning import native as native
from tests.test_active_question import study as study
from tests.test_gateway_approval import ALLOW
from tests.test_learning_question import SAMPLE

pytestmark = pytest.mark.offline


def test_case_G09_active_question_bytes_to_selector(study, tmp_path):
    desk, topic, claim, replies, sent, grants = study
    assert desk.open(topic, claim(), 20) == 20
    replies.append(("L04", SAMPLE))
    assert desk.decide(topic)["决定"] == "请求范例"
    assert desk.release(topic) is None
    replies.append(("W01", {"条目": [ALLOW]}))
    assert desk.review(topic, claim(), 22) == "可发送"
    raw = desk.release(topic)
    assert [b.text.encode() for b in sent[-1].manifest if b.slot == "完整拟发件"] == [raw]
    for folder in (tmp_path / "wrong", tmp_path / "ok"):
        folder.mkdir()
    wrong = replace(grants[0], token="a" * 64)
    with pytest.raises(RightsError, match="unapproved_question"):
        with pick.session(tmp_path / "wrong", handoff=(raw, wrong)):
            pytest.fail("a different search grant must not open this question")
    with pick.session(tmp_path / "ok", handoff=(raw, grants[0])) as d:
        assert d.reads.raw == raw and d.identity == sha256(raw).hexdigest()
        d.tape.frames = [(pick.GATHER, pick.STOP), (pick.SELECT, pick.used())]
        result = d.selector.run()
        assert [key for key, _ in d.tape.calls] == [pick.GATHER, pick.SELECT]
        for _, message in d.tape.calls:
            assert SAMPLE["关系与处境"] in message
            assert not any(
                t in message for t in (*topic.restricted, topic.parent.book_id, grants[0].token)
            )
        assert result.parts[0].reading.citations[0].quote == pick.TEXT[0]
        assert d.selector.run() == result and len(d.tape.calls) == 2


@pytest.mark.parametrize("writer", [False, True])
def test_case_G12_active_reading_into_host(tmp_path, active_evidence, writer):
    cfg = load_config(
        Path(__file__).resolve().parents[1] / "config/deepseek.example.toml", environ={}
    )
    key = next(k for k in compose.KEYS if (k.card == "W04") == writer)
    with compose.scene(tmp_path, key, continuous=True) as case:
        if writer:
            # A whole long process belongs to planning. A writer needs a separate bounded extract.
            raw = case.prepare()
            assert not raw.links and all(t not in raw.compiled.user for t in pick.TEXT)
            (link,) = case.records
            case.records = (replace(link, compact=Window(1, 0, 2, len(pick.TEXT[1]))),)
        package = case.prepare()
        wire = compile_request(cfg.gateway, package.compiled, stream=package.job.stream)
        active_evidence(package.compiled, wire)
        text = json.loads(wire.body)["messages"][-1]["content"]
        lines = pick.TEXT[:2] if writer else pick.TEXT
        assert "\n".join(lines) in text
        if writer:
            assert pick.TEXT[-1] not in text
            assert text.index(lines[-1]) < text.index("本书材料本书原段")
        assert all(s not in text for s in ("全程摘要", "不得借用物件", pick.BOOK))
        assert case.composer.recheck(package).fingerprint == package.fingerprint
        case.ledger.revoke(case.target.offers[0].grant)
        with pytest.raises((PermissionError, RightsError)):
            case.composer.recheck(package)
