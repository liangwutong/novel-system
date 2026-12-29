"""Every standard business profile must reach native request preparation in both plans."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef
from novel.core.rights import Action, Rule, Selection
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, External
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.prompts.routes import allows, primary
from ops.story_gateway import standard_roles
from tests.test_active_examples import KEYS, registered
from tests.test_rights import MID

pytestmark = pytest.mark.offline


def _material(example, role, ledger):
    if not role.external and role.schema.key.card != "L07":
        return None
    comparison = role.schema.key.card == "L07"
    use = replace(
        example.use,
        receiver=role.receiver,
        purpose=role.purpose,
        mode=Action.COMPARE if comparison else Action.EXAMPLE,
        reviewer=None if comparison else example.use.reviewer,
    )
    grant = replace(
        example.selections[0].grant,
        name=f"自拟{role.schema.key.card}",
        purpose=role.purpose,
        rules=tuple(Rule(action, MID, who) for action, who in use.needed()),
    )
    ledger.issue(grant)
    return External(example.reader, use, (Selection(grant, MID),))


@pytest.mark.parametrize("plan", ["deepseek", "gemini"])
def test_case_T10_active_standard_roles(tmp_path, monkeypatch, request, plan):
    if plan == "gemini":
        request.node.model_context = "retained_gemini"
    with registered(tmp_path, monkeypatch, plan, full=True) as (story, create, ledger, sent):
        base, example = create(KEYS[0])
        receiver = story.receivers["W01"]
        roles = standard_roles(receiver)
        rounds = load_registry().rounds
        key = EXTENDED_EXTRACT
        assert key not in rounds and all(r.schema.key != key for r in roles)
        if plan == "gemini":
            assert primary(key) is None
            with pytest.raises(PermissionError, match="unsupported_extraction"):
                standard_roles(receiver, extended_extract=True)
        else:
            plus = standard_roles(receiver, extended_extract=True)
            (extra,) = [r for r in plus if r.schema.key == key]
            originals = tuple(r for r in plus if r is not extra)
            for r, old in zip(originals, roles, strict=True):
                assert replace(r, schema=old.schema) == old
                assert r.schema.key == old.schema.key and r.schema.route == old.schema.route
                assert r.schema.output_format == old.schema.output_format
            main = RoundKey("I01")
            route = replace(primary(main), reasoning="off", window=65536, max_output=32768)
            assert extra.schema.route == primary(key) == route
            assert not allows(main, route) and not allows(key, primary(main))
            extended = load_registry(key).for_request(base.request, key)
            assert extended.system == load_registry().for_request(base.request, main).system
        assert RoundKey("V01", "revision") not in rounds
        assert {r.schema.key.mode for r in roles if r.schema.key.card == "V01"} == {
            "main",
            "scene",
            "merge",
        }
        for role in roles:
            key = role.schema.key
            required = rounds[key].required
            blocks = tuple(
                Block(s, "自拟" + s, RecordRef(base.request.book_id, "本书", i, 1))
                for i, s in enumerate(required, 1)
                if s != "操作"
            )
            needs_review = key in KEYS or key.card in {"W03", "W05", "W06", "V04", "V05"}
            job = replace(
                base,
                schema=role.schema,
                receiver=role.receiver,
                purpose=role.purpose,
                stream=role.stream,
                reviewer=receiver if needs_review else None,
                tools=role.tools,
                blocks=blocks,
                external=_material(example, role, ledger),
            )
            bound = story.bind(job)
            packet = story.gateway.prepare(bound)
            assert packet.compiled.template.digest == bound.profile.template
            assert packet.wire.route == role.schema.route
            assert packet.wire.stream == role.stream
        assert not sent
