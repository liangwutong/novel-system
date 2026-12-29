"""Live material checks run before wire compilation. No client or live credential is built."""

from types import SimpleNamespace

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError, Gateway

pytestmark = pytest.mark.offline


class ReachedAuthority(Exception):
    pass


def prepare(
    role,
    *,
    reader=False,
    reviewer=None,
    review=False,
    correction=False,
    cache=False,
    seconds=0,
    replay=False,
):
    def check(*args, **kwargs):
        raise ReachedAuthority

    gateway = SimpleNamespace(
        config=SimpleNamespace(replay=replay), authority=SimpleNamespace(check=check)
    )
    receiver = Receiver(role, "deepseek", "cn", seconds, cache, True)
    target = SimpleNamespace(compiled=SimpleNamespace(reading=object()))
    job = SimpleNamespace(
        request=object(),
        schema=SimpleNamespace(key=role),
        receiver=receiver,
        reviewer=reviewer,
        review_items=((object(), target),) if review else (),
    )
    packet = SimpleNamespace(receiver=receiver, reading=object() if reader else None)
    Gateway._seal(
        gateway, job, packet, reviewer is not None, original=target if correction else None
    )


@pytest.mark.parametrize(
    "role,options",
    [
        ("L01", dict(reader=True)),
        ("L05", dict(reader=True, cache=True)),
        ("L03", dict(reader=True, seconds=300)),
        ("W01", dict(review=True)),
        ("L02", dict(correction=True)),
        (
            "W04",
            dict(
                reader=True,
                cache=True,
                seconds=300,
                reviewer=Receiver("W01", "deepseek", "cn", 0, False, False),
            ),
        ),
    ],
)
def test_case_T05_external_flash_reject_zero_retention_before_wire(role, options):
    with pytest.raises(DispatchError, match="external_retention"):
        prepare(role, **options)


def test_case_T05_external_cache_does_not_grant_access_or_change_self_authored():
    for args in (
        dict(reader=True, cache=True, seconds=300),
        dict(reader=True, replay=True),
        dict(),
    ):
        with pytest.raises(ReachedAuthority):
            prepare("L01", **args)
