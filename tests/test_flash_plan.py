"""Only current permissions and matching live records can establish readiness."""

import pytest

from ops.tasks import resources

pytestmark = pytest.mark.offline


def test_case_U10_replay_and_historical_authority_are_not_live(monkeypatch, tmp_path):
    from novel.bootstrap import config, deepseek

    # No operator files, real catalog or permissions may enter an offline preflight.
    for module in (config, deepseek):
        monkeypatch.setattr(module, "_project_root", lambda: tmp_path.resolve())
    monkeypatch.setattr(resources, "ROOT", tmp_path.resolve())
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    rows = resources.probe(ports=dict.fromkeys("专快", resources.deepseek_port))
    assert not any(rows[code]["ready"] for code in "专快")
    assert not resources._remote("摘", resources.study_port)["ready"]
    with pytest.raises(ValueError, match="端口编号"):
        resources.probe(ports={"深": resources.deepseek_port})
