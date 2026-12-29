"""The declared service and the review of actual local integration use the same policy."""

import pytest

from ops.site import probe_port
from ops.tasks import __main__, offline, resources

pytestmark = pytest.mark.offline


def test_case_U10_library_integration_exception_is_task_bound(monkeypatch):
    integrations = {"C01", "C03", "C04", "C08", "G04", "G05", "G15", "MC", "MD", "ME", "MG"}
    assert offline.SITE_TASKS == integrations
    seen = []
    monkeypatch.setattr(offline, "_isolated", lambda key, ports=(): seen.append((key, ports)) or {})
    for key in ("C02", "C05", "T05", "D02", "E14", "J04"):
        offline.run(key)
    assert all(not ports for _, ports in seen)
    for key in integrations:
        with pytest.raises(ValueError, match="服"):
            offline.run(key)
    monkeypatch.setattr(
        probe_port, "site_port", lambda: lambda c, n: resources.Snapshot(c, n, "ready", "3" * 64)
    )
    for key in sorted(integrations):
        offline.run(key, with_site=True)
    assert seen[-len(integrations) :] == [(task, (55432, 53900)) for task in sorted(integrations)]


def test_case_U10_encoder_measured_only_for_declared_local_use(monkeypatch):
    from ops import encoder

    probes = []

    def actual():
        probes.append(1)
        return ("e" if len(probes) != 3 else "d") * 64

    monkeypatch.setattr(encoder, "probe", actual)
    resources.probe()
    assert not probes
    assert __main__.main(["check", "--encoder", "--full"]) == 0
    assert probes == [1]
    ports = {"向": resources.encoder_port}
    before = resources.measure(ports)
    assert before["向"]["ready"]
    with pytest.raises(ValueError, match="向"):
        resources.measure(ports, before)

    def unavailable():
        raise RuntimeError("do not expose details")

    monkeypatch.setattr(encoder, "probe", unavailable)
    with pytest.raises(ValueError, match="向"):
        resources.measure(ports)
