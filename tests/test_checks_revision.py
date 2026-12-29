"""C08. A live source decision may require changes. It is never permission to publish."""

from dataclasses import replace

import pytest

from tests.test_gateway_approval import setup as setup
from tests.test_library_checks import sample_checks

pytestmark = pytest.mark.offline


def test_case_C08_negative_verdict_can_be_current_but_never_confirmed(tmp_path, setup, monkeypatch):
    with sample_checks(tmp_path, setup) as env:
        req = env.request("main", "quoted")
        result = env.checks.check(req, env.sources, background=env.background)
        assert result.outcomes and any(o.status == "rewrite" for o in result.outcomes)
        assert not result.passed and not env.checks.confirm(result, req, env.sources)
        assert env.checks.current(result, req, env.sources)
        assert not env.checks.current(result, replace(req, scope="换段"), env.sources)
        assert not env.checks.current(result, req, ())
        assert not env.checks.current(replace(result, pending=("待核",)), req, env.sources)

        def interrupted(*args):
            raise ConnectionError

        monkeypatch.setattr(env.library, "resolve", interrupted)
        assert not env.checks.current(result, req, env.sources)
