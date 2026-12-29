"""P07.merge has two independently approved templates on one active route."""

from dataclasses import replace

import pytest

from novel.gateway.profiles.migration import Migration, Switch
from novel.gateway.profiles.registry import ProfileError
from novel.gateway.schema import ReplySchema
from novel.planning.chapter import Proposal
from novel.prompts import RoundKey, load_registry
from tests.test_profile_migration_flow import NEW, OLD, _backup, _task
from tests.test_profile_registry import _deliver
from tests.test_profile_registry import station as station
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import URLS, digest

pytestmark = pytest.mark.offline
KEY = RoundKey("P07", "merge")


def templates(profile, route):
    schema = ReplySchema(KEY, Proposal, route=route)
    return tuple(
        replace(
            profile,
            key=KEY,
            route=route,
            version=route.model,
            receiver=replace(profile.receiver, provider=route.provider),
            endpoint=URLS[route.provider],
            template=load_registry().resolve(KEY, route=route, external=flag).digest,
            contract=digest(schema.output_format.encode()),
        )
        for flag in (False, True)
    )


def test_case_T08_merge_freezes_two_templates_and_switches_them_together(station, run):
    r, probe, _ = station
    r.issue(probe, *_deliver(station, run))
    target = _backup(station, run, True)
    plain, example = templates(target, load_registry().resolve(KEY).route)
    with pytest.raises(ProfileError):
        r.freeze(example, 1, authorization=OLD)
    r.freeze(plain, 1, authorization=OLD)
    with pytest.raises(ProfileError):
        r.freeze(replace(example, account="another"), 1, authorization=OLD)
    r.freeze(example, 1, authorization=OLD)
    assert plain.slot != example.slot and plain.mode == example.mode
    changes = tuple(
        Switch(a, b, NEW)
        for a, b in zip((plain, example), templates(target, target.route), strict=True)
    )
    migration = Migration(r, permit=lambda p, k: k == NEW, exercise=lambda *args: "e" * 64)
    req, lease = _task(r.service, 3)
    for change in changes:
        with pytest.raises(ProfileError):
            migration.activate(req, lease, (change,), reason="retired")
    migration.activate(req, lease, changes, reason="retired")
    for switch in changes:
        assert migration.resolve((switch.before, switch.after), 1) == switch.after
