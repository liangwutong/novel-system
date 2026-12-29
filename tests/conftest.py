"""Archived provider-specific vectors opt in explicitly. All other tests use the active plan."""

from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent
_ARCHIVED = frozenset(
    s
    for s in (_ROOT / "fixtures" / "archived-providers.txt").read_text().splitlines()
    if s and not s.startswith("#")
)


@pytest.fixture(scope="module", autouse=True)
def retained_plan(request):
    # Module-scoped role fixtures must be constructed inside their own plan too.
    if request.path.name.startswith("test_gemini_"):
        from novel.prompts.routes import model_plan

        with model_plan("gemini"):
            yield
    else:
        yield


@pytest.fixture(autouse=True)
def model_context(request):
    """Scope the pinned tapes to their recorded provider, including their setup and teardown."""
    if (
        request.node.get_closest_marker("offline") is not None
        and request.path.relative_to(_ROOT).as_posix() in _ARCHIVED
    ):
        from novel.prompts.routes import flash_replay

        name = request.node.originalname or request.node.name
        if name.partition("case_")[2].partition("_")[2].startswith("active_"):
            pytest.fail("现行岗位用例不可放入历史回放模块")
        request.node.model_context = "archived_flash"
        with flash_replay():
            yield
    elif request.path.name.startswith("test_gemini_"):
        request.node.model_context = "retained_gemini"
        yield
    else:
        yield


@pytest.fixture
def archived_plan(request):
    from novel.prompts.routes import compatibility

    request.node.model_context = "archived_plan"
    with compatibility():
        yield


@pytest.fixture
def active_evidence(request):
    """Record only the approved template and wire observed by this business test."""
    from novel.prompts import routes
    from ops.tasks.audit import observe_template

    item = request.node
    assert "offline" in item.keywords and "archived_plan" not in item.fixturenames
    assert not hasattr(item, "model_context") and not routes.archived()
    records = []

    def observe(compiled, wire=None):
        from novel.bootstrap.config import load_config
        from novel.gateway.providers import compile_request
        from ops.tasks.audit import sha

        template = compiled if wire is None else compiled.template
        row = observe_template(template)
        if wire is not None:
            cfg = load_config(_ROOT.parent / "config/deepseek.example.toml", environ={})
            assert cfg.gateway.replay and not cfg.gateway.outbound
            assert wire == compile_request(
                cfg.gateway, compiled, stream=routes.streaming(template.key)
            )
            row["wire"] = sha(wire.url.encode() + b"\0" + wire.body)
        records.append(row)

    yield observe
    assert records and not routes.archived() and not hasattr(item, "model_context")
    item.active_observations = records
