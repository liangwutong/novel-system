"""U10. Synthetic C02 packages, no customer documents or live grants."""

from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta

import pytest

from novel.bootstrap import config, deepseek
from novel.core.rights import Action, Grant, Receiver, RightsError, Rule, Window
from novel.core.rights.policy import encode, fingerprint
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger
from ops import study_packages as books
from ops.study_txt import ingest_txt
from ops.tasks import resources
from tests.test_active_live_probe import _files

pytestmark = pytest.mark.offline


@pytest.fixture
def site(monkeypatch, tmp_path):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(resources, "ROOT", tmp_path)
    for module in (config, deepseek):
        monkeypatch.setattr(module, "_project_root", lambda: tmp_path)
    _files(tmp_path, datetime.now(UTC) - timedelta(hours=1))
    identity = deepseek.config().subject
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    monkeypatch.setattr(
        books,
        "FIRST",
        {
            "纸桥": ("纸桥来源", "作家甲", 3),
            "晚钟": ("晚钟来源", "作家乙", 2),
        },
    )
    root = tmp_path / ".local/study"
    root.mkdir(mode=0o700, parents=True)
    ledger = LocalLedger(root / "rights")
    now = datetime.now(UTC)

    def create(
        title,
        *,
        excerpt=False,
        omit=None,
        scope=None,
        group=None,
        ttl=None,
        gemini=False,
        subject=identity,
        formal=False,
        outbound=True,
    ):
        raw = f"第一卷 起\n第一章 提灯\n{title}来到山下。\n第二卷 终\n第二章 登山\n灯灭了。"
        source, author, total = title + "来源", title + "作者", 2
        if formal:
            # Match both intake editions with invented paragraphs only.
            source, author, total = books.FIRST[title]
            raw = "".join(
                f"第{i}卷 测试\n第{i}章 灯\n第{i}盏灯落在{title}。\n" for i in range(1, total + 1)
            )
        prepared = ingest_txt(
            raw.encode(),
            total=total,
            work_id=title,
            source_id=source,
            revision=1,
            group=group or source,
            batch="工程样本",
            holder="本地",
            withdrawal="本地",
            evidence=fingerprint([title, "自拟"]),
            complete=True,
            author=author,
            store=lambda key: LocalMaterialStore(root / "pack", key, external=True),
            check=lambda doc, action: doc.evidence,
        )
        span = prepared.sections[0]
        roles = ("W01", "W04") if excerpt else ("L01", "L02", "L03")
        local = (
            Action.READ,
            Action.RETAIN,
            Action.PARSE,
            Action.EMBED,
            Action.SEARCH,
            Action.COMPARE,
        )
        rules = [Rule(a, span) for a in local]
        for role in roles if outbound else ():
            provider, region = ("google", "global") if gemini else ("deepseek", "cn")
            endpoint = Receiver(role, provider, region, 30 if gemini else ttl, True, True)
            mode = {"W01": Action.JOINT, "W04": Action.DISPLAY}.get(role, Action.ANNOTATE)
            actions = (mode, Action.RETAIN, Action.SEND)
            if endpoint.retention_seconds is None:
                actions += (Action.PROVIDER_RETENTION,)
            rules.extend(Rule(a, scope or span, endpoint) for a in actions if (a, role) != omit)
        grant = Grant(
            fingerprint([asdict(r) for r in rules] + [prepared.version, subject]),
            1,
            prepared.version,
            subject,
            "测试",
            "writer" if excerpt else "summary",
            now - timedelta(days=1),
            now + timedelta(days=2),
            prepared.manifest.evidence,
            tuple(rules),
        )
        ledger.issue(grant)
        return books.Pin(prepared.pin, grant, scope or span)

    def check(code, *items):
        path = root / ("excerpt.json" if code == "摘" else "pair.json")
        path.write_bytes(encode([asdict(item) for item in items]))
        return resources._remote(code, resources.study_port)

    return root, ledger, create, check


def test_case_U10_study_explicit_examined_excerpt_no_issuance_or_receipt(site, monkeypatch):
    root, ledger, create, check = site
    item = create("渡灯", excerpt=True, scope=Window(1, 0, 1, 2))
    before = (root / "rights/permissions.json").read_bytes()
    assert not check("摘", item)["ready"]  # Engineering book.
    monkeypatch.setattr(books, "FIRST", {"渡灯": ("渡灯来源", "渡灯作者", 2)})
    assert not check("摘", replace(item, bounds=Window(1, 0, 2, 1)))["ready"]
    assert check("摘", item)["ready"]
    assert before == (root / "rights/permissions.json").read_bytes()
    (source,) = books.reviewed(root, "摘", item.grant.subject)
    reading = source.reader.prepare(source.uses[0], (source.selection,))
    assert reading.citations[0].quote == "渡灯"
    ledger.revoke(item.grant)
    row = check("摘", item)
    assert not row["ready"] and row["invalidated"]
    assert "渡灯" not in str(row)


def test_case_U10_study_required_rights_and_scope(site, monkeypatch):
    root, _, create, check = site
    monkeypatch.setattr(books, "FIRST", {"渡灯": ("渡灯来源", "渡灯作者", 2)})
    assert not check("摘", create("渡灯", excerpt=True, omit=(Action.JOINT, "W01")))["ready"]
    assert not check("摘", create("渡灯", excerpt=True, omit=(Action.PROVIDER_RETENTION, "W01")))[
        "ready"
    ]
    assert not check("摘", create("渡灯", excerpt=True, ttl=30))["ready"]
    other = create("渡灯", excerpt=True, gemini=True)
    assert not check("摘", other)["ready"]
    from novel.prompts.routes import model_plan

    with model_plan("gemini"):
        assert not check("摘", other)["ready"]  # Only offline route compatibility.
        assert books.reviewed(root, "摘", other.grant.subject)
        assert not check("摘", create("渡灯", excerpt=True))["ready"]
    assert not check("摘", create("渡灯", excerpt=True, ttl=0))["ready"]
    item = create("渡灯", excerpt=True)
    assert not check("摘", replace(item, grant=replace(item.grant, revision=2)))["ready"]
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    assert not check("摘", item)["ready"]


def test_case_U10_study_pair_complete_different_origins_and_current_uses(site, monkeypatch):
    _, _, create, check = site
    monkeypatch.setattr(books, "FIRST", {s: (s + "来源", s + "作者", 2) for s in ("渡灯", "海客")})
    a, b = create("渡灯"), create("海客")
    assert check("双", a, b)["ready"]
    assert not check("双", a, a)["ready"]
    assert not check("双", a, create("海客", group="渡灯来源"))["ready"]
    assert not check("双", a, create("海客", scope=Window(1, 0, 1, 2)))["ready"]
    assert not check("双", a, create("海客", omit=(Action.SEND, "L02")))["ready"]
    assert not check("摘", a)["ready"]


def test_case_U10_study_rechecks_actual_selection(site, monkeypatch):
    _, _, create, check = site
    monkeypatch.setattr(books, "FIRST", {"渡灯": ("渡灯来源", "渡灯作者", 2)})
    item = create("渡灯", excerpt=True)
    assert check("摘", item)["ready"]
    ports = {"摘": resources.study_port}
    prior = resources.measure(ports)
    assert prior["摘"]["ready"] and not prior["双"]["ready"]
    assert check("摘", replace(item, bounds=Window(1, 0, 1, 2)))["ready"]
    with pytest.raises(ValueError, match="版本发生变化"):
        resources.measure(ports, prior)


def test_case_U10_study_live_edition_local_only_and_current_subject(site, monkeypatch):
    from ops import deepseek as probes

    def forbidden(*args, **kwargs):
        pytest.fail("study checks must not consult model receipts or open a live client")

    monkeypatch.setattr(probes, "readiness", forbidden)
    root, ledger, create, check = site
    assert resources._study_subject() == deepseek.config().subject
    local = create("纸桥", formal=True, outbound=False)
    b = create("晚钟", formal=True)
    row = check("双", local, b)
    assert not row["ready"] and "本地" in row["reason"] and not row["invalidated"]
    with pytest.raises(RightsError):
        books.reviewed(root, "双", local.grant.subject)
    sources = books.reviewed(root, "双", local.grant.subject, local_only=True)
    assert len(sources) == 2 and all(not u.receiver for s in sources for u in s.uses)
    assert not check("双", create("纸桥", formal=True, subject="wrong"), b)["ready"]
    a = create("纸桥", formal=True)
    assert check("双", a, b)["ready"]
    ledger.revoke(b.grant)
    assert check("双", a, b)["invalidated"]
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    assert resources._study_subject() is None
    assert not check("双", a, b)["invalidated"]


def test_case_U10_study_live_edition_requires_each_model_purpose(site):
    root, _, create, check = site
    item = create("纸桥", formal=True, excerpt=True)
    assert check("摘", item)["ready"]
    profile = root.parents[1] / "config/deepseek.live.toml"
    profile.write_text(profile.read_text().replace('"review",', ""))
    row = check("摘", item)
    assert not row["ready"] and "本地" in row["reason"]
    assert not row["invalidated"]


def test_case_U10_study_model_ports_are_explicit_scoped_and_redacted(monkeypatch):
    from ops import deepseek as probes

    seen = []

    def flag():
        seen.append(True)
        return "e" * 64

    monkeypatch.setattr(probes, "readiness", flag)

    def row(code):
        return resources._remote(code, resources.deepseek_port)

    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    assert not row("快")["ready"] and not seen
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    assert not row("摘")["ready"] and not seen
    pro, flash = row("专"), row("快")
    assert pro["ready"] and flash["ready"] and pro["version"] != flash["version"]
    monkeypatch.setattr(probes, "readiness", lambda: "invalid")
    assert not row("专")["ready"]

    def denied():
        raise PermissionError("untrusted-private-reason")

    monkeypatch.setattr(probes, "readiness", denied)
    failed = row("快")
    assert not failed["ready"] and not failed["invalidated"]
    assert "untrusted-private-reason" not in str(failed)
