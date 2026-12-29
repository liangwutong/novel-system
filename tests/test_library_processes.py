"""G03. Original two-volume fixture, real source rights, real dispatch, synthetic model replies."""

import json
from contextlib import contextmanager
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, RightsError, Rule
from tests.test_commission_extract import meter, verify_flash
from tests.test_gateway_approval import digest, encode
from tests.test_library_scenes import mark, piece, workspace
from tests.test_library_verify import REVIEW, verdict

pytestmark = pytest.mark.offline
TEXT = (
    "阿青托人把渡牌寄给石头，却没等来回话。",
    "老周拿渡牌去守南门，没见到石头。",
    "信差当面告诉小宋，渡牌已送到南门。",
    "石头与阿青在南门重逢。因为老周留下渡牌，两人得以过河。",
)
NAMES = ("阿青", "老周", "小宋", "石头")
QUESTION = "渡牌能否送到"
ENDPOINT = Receiver("L02", "deepseek", "cn", 0, False, False)


class Tape:
    def __init__(self):
        self.frames = []
        self.calls = []

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        packet = json.loads(raw)
        card = packet["locator"]["card"]
        limits = {"L02": 16000, "L03": 8000, "B03": 4000, "L04": 4000, "L05": 4000, "L06": 16000}
        body = (
            verify_flash(packet, limits[card], thinking=card not in ("B03", "L04", "L05"))
            if card in limits
            else json.loads(packet["body"])
        )
        route = packet["locator"]
        mode, answer = self.frames.pop(0)
        assert (route["card"], route["mode"]) == mode
        self.calls.append((mode, body["messages"][-1]["content"]))
        return (
            encode(
                dict(
                    id="offline",
                    model="deepseek-flash",
                    usage=meter(300, 30),
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(role="assistant", content=encode(answer).decode()),
                        )
                    ],
                )
            ),
        )


def evidence(*lines):
    return [mark(TEXT[n - 1], n) for n in lines]


def proposal(lines=(1, 2, 3, 4)):
    return dict(
        问题=QUESTION,
        状态="已有结果",
        成员=[
            dict(
                场号=n,
                事件号=n,
                原段=evidence(n),
                时点=["前夜", "昨日", "下午", "今日"][n - 1],
                结果="过河" if n == 4 else "",
            )
            for n in lines
        ],
        联系=[
            dict(
                从=lines.index(2) + 1,
                至=lines.index(4) + 1,
                性质="因果",
                说明="渡牌留下才过河",
                依据=evidence(2, 4),
            )
        ],
        获知=[
            dict(
                成员=3,
                称号=3,
                命题="渡牌到了",
                来源="信差",
                层次=1,
                时点="下午",
                态度="听到",
                引证=evidence(3)[0],
            )
        ]
        if 3 in lines
        else [],
        披露=[dict(成员=1, 说法="尚未回话", 范围="读者当时可见", 前号=0, 引证=evidence(1)[0])],
        缺口=[],
        待补段=[],
        未决=["石头何时得知尚无依据"],
    )


def review(lines, *, kind="原称", accepted=True):
    observations = []
    for n in lines:
        name = NAMES[n - 1]
        last = n == lines[-1]
        observations.append(
            dict(
                原称=name,
                在场者=[name],
                听者=[name] if kind == "当场听见" else [],
                当时可知="现场",
                性质=kind if last else "原称",
                所指="渡牌",
                行动="行动",
                依据=evidence(n)[0],
            )
        )
    return [
        (("L03", "initial"), dict(观察=observations, 缺段=[])),
        (
            ("L03", "verify"),
            verdict(identity="非身份", status="可采用" if accepted else "依据不足")
            | {"依据": evidence(*lines)},
        ),
    ]


def summary(*stage):
    return dict(
        概览="送牌",
        题材候选=["行旅"],
        声音特征="只描画举动",
        阶段依据=evidence(*stage),
        例外=[],
        待补段=[],
    )


@contextmanager
def source(tmp_path, monkeypatch, *, omit=False, split=False):
    from novel.library import ingest
    from novel.library.processes import Processes
    from novel.library.scenes import Scenes
    from novel.library.verify import Verifier

    original = ingest.ingest

    def volumes(doc, files, *args):
        doc = replace(
            doc,
            chapters=tuple(replace(c, volume=(1 if c.number <= 2 else 2)) for c in doc.chapters),
        )
        if omit:
            files = {k: v for k, v in files.items() if k != "3"}
        return original(doc, files, *args)

    monkeypatch.setattr(ingest, "ingest", volumes)
    with workspace(tmp_path, chapters=TEXT) as (args, scene_replies, ledger):
        gw, prepared, grant, author = args
        grant = replace(
            grant,
            name="过程许可",
            rules=grant.rules
            + tuple(
                Rule(a, w, role)
                for role in (ENDPOINT, REVIEW)
                for w in prepared.sections
                for a in (Action.ANNOTATE, Action.SEND)
            ),
        )
        ledger.issue(grant)
        for n, (text, name) in enumerate(zip(TEXT, NAMES, strict=True), 1):
            if omit and n == 3:
                continue
            act = dict(
                号=1,
                接前号=0,
                行动者=1,
                原称=name,
                对象=f"对象{n}" if split else "渡牌",
                问题=QUESTION if not split or n == 1 else "后事",
                所求="",
                限制="",
                选择=f"选择{n}",
                性质="行动",
                结果="过河" if n == 4 else "继续",
                未完=False,
                引证=mark(text),
            )
            scene_replies.frames.append(dict(场景=[piece(text, actor=name, action=act)], 待辨=[]))
        scenes = Scenes(gw, prepared, grant, author)
        assert not scenes.run().gaps
        r = Tape()
        r.runtime = gw.service.runtime
        cfg = load_config(tmp_path / "run.toml", base=tmp_path / "base.toml", environ={})
        gateway = replay_gateway(cfg, gw.service, gw.authority, replay=r)
        reviewer = Verifier(scenes, REVIEW, gateway=gateway)
        yield Processes(reviewer, ENDPOINT), r, grant, ledger


def test_case_G03_reunion_reverse_members_private_knowledge_and_stage_scope(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch) as (service, r, grant, ledger):
        r.frames = [
            (("L02", "main"), proposal()),
            *review((2, 4), kind="因果"),
            *review((3,), kind="当场听见"),
            (("L02", "merge"), summary(1, 2)),
            *review((1, 2)),
            (("L02", "merge"), summary(3, 4)),
            *review((3, 4)),
            (("L02", "merge"), summary(1, 2)),
        ]
        result = service.run(focus="双向关系")
        assert not r.frames
        assert QUESTION in r.calls[0][1] and r.calls[0][1].count("对方会做") == 1
        assert all(t in r.calls[0][1] for t in TEXT)
        assert "书名须隔离" not in r.calls[0][1] and "书名须隔离" in r.calls[-1][1]
        assert "标题藏有后卷秘密" not in str(r.calls)
        (path,) = result.from_event(4)
        assert path.status == "已有结果" and path.last == 4 and path.question == QUESTION
        assert [z.data.event for z in path.members] == [1, 2, 3, 4]
        assert [z.quotes[0].text for z in path.members] == list(TEXT)
        assert path.members[1].data.when == "昨日"
        assert [(a.data.person, a.data.layer, a.data.when) for a in path.awareness] == [
            (3, 1, "下午")
        ]
        assert path.disclosures[0].data.claim == "尚未回话"
        assert [(z.data.left, z.data.right, z.data.relation) for z in path.links if z.verified] == [
            (2, 4, "cause")
        ]
        assert len(result.groups) == 1
        assert {
            d.data.object_id
            for d in result.descriptions
            if d.data.target == "volume" and d.verified
        } == {1, 2}
        assert not any(d.verified and d.data.target == "work" for d in result.descriptions)
        assert result.pending
        assert service.run(focus="双向关系") == result
        ledger.revoke(grant)
        with pytest.raises(RightsError):
            service.run(focus="双向关系")


def test_case_G03_missing_turn_blocks_causality_but_keeps_sources(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        answer = proposal((1, 2, 4))
        answer["缺口"] = ["缺转折"]
        r.frames = [(("L02", "main"), answer)]
        result = service.run(summaries=False)
        (story,) = result.from_event(4)
        assert story.status == "开放" and story.missing and result.pending
        assert not any(e.verified for e in story.links)
        assert [m.data.event for m in story.members] == [1, 2, 4]
        assert all(c[0][0] != "L03" for c in r.calls)


def test_case_G03_reject_bad_reference_or_reordered_evidence(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        answer = proposal()
        answer["成员"][1]["事件号"] = 90
        r.frames = [(("L02", "main"), answer)]
        with pytest.raises(RightsError):
            service.run(summaries=False)
        assert len(r.calls) == 1


def test_case_G03_gap_in_source_never_bridges_edition_sections(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch, omit=True) as (service, r, _, _):
        first = proposal()
        first.update(状态="开放", 成员=first["成员"][:2], 联系=[], 获知=[])
        last = proposal()
        last.update(
            成员=[dict(场号=3, 事件号=3, 原段=[mark(TEXT[3], 3)], 时点="今日", 结果="过河")],
            联系=[],
            获知=[],
            披露=[],
        )
        r.frames = [(("L02", "main"), first), (("L02", "main"), last)]
        result = service.run(summaries=False)
        assert result.pending and len(result.groups) == 2
        assert all(not p.links for p in result.paths)
        assert TEXT[-1] not in r.calls[0][1] and TEXT[0] not in r.calls[1][1]


def test_case_G03_two_reads_by_local_address_then_overlap_across_questions(tmp_path, monkeypatch):
    from tests.test_library_verify import widen

    with source(tmp_path, monkeypatch, split=True) as (service, r, _, _):
        first = proposal()
        first.update(状态="开放", 联系=[], 获知=[], 成员=first["成员"][:2], 待补段=[3, 4])
        expanded = proposal()
        expanded.update(联系=[], 获知=[])
        other = proposal()
        other.update(问题="后事", 联系=[], 获知=[])
        r.frames = [
            (("L02", "main"), first),
            (("B03", "L02"), widen(3)),
            (("B03", "L02"), widen(4)),
            (("B03", "L02"), dict(决定="继续")),
            (("L02", "main"), expanded),
            (("L02", "main"), other),
        ]
        result = service.run(summaries=False)
        assert len(result.from_event(2)) == 2 and len(result.paths) == 2
        assert TEXT[3] not in r.calls[0][1] and TEXT[3] in r.calls[4][1]
        for _, body in r.calls[1:4]:
            assert all(name not in body for name in NAMES) and "渡牌" not in body
        assert service.run(summaries=False) == result and len(r.calls) == 6


def test_case_G03_unconfirmed_bridge_cannot_be_followed_as_a_cause(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        answer = proposal()
        answer["获知"] = []
        r.frames = [(("L02", "main"), answer), *review((2, 4), kind="因果", accepted=False)]
        result = service.run(summaries=False)
        (story,) = result.from_event(4)
        assert story.links and all(not x.verified for x in story.links)
        assert result.pending and not r.frames


def test_case_G03_published_group_feeds_real_evidence_and_search_projection(tmp_path, monkeypatch):
    from novel.core.rights import Selection, Use
    from novel.library.evidence import Located, Result
    from novel.library.evidence.checks import excerpts, locate, validate
    from novel.library.index.documents import attendance, documents

    with source(tmp_path, monkeypatch) as (service, r, grant, _):
        r.frames = [
            (("L02", "main"), proposal()),
            *review((2, 4), kind="因果"),
            *review((3,), kind="当场听见"),
        ]
        result = service.run(summaries=False)
        (group,) = result.groups
        prepared = service.review.prepared
        selection = Selection(grant, prepared.sections[0])
        use = Use(grant.subject, grant.project, grant.purpose, Action.READ)
        reading = service.reader.prepare(use, (selection,))
        parts = excerpts(reading.citations[0])
        records = locate(
            group.records,
            selection,
            parts,
            prepared.edition.catalog,
            group.responsibility,
            prepared,
        )
        validate({}, records)
        hits = []
        for (kind, n), row in records.items():
            if row.verified:
                located = tuple(
                    Located(result.version, p, parts[p][1][a:b], a, b) for p, a, b, _ in row.anchors
                )
                hits.append(Result(kind, n, row.data, True, located, grant.fingerprint))
        choices = tuple(documents(reading, prepared, hits))
        assert {d.number for d in choices if d.kind == "event"} == {1, 2, 3, 4}
        assert {d.number for d in choices if d.kind == "scene"} == {1, 2, 3, 4}
        assert {(p, s) for p, s, _ in attendance(hits)} == {(1, 1), (2, 2), (3, 3), (4, 4)}
        assert {d.number for d in choices if d.kind == "description"} == {1, 2, 3, 4}
        assert [d.text for d in choices if d.kind == "original"] == list(TEXT)


def test_case_G03_chunk_handoff_preserves_old_evidence_without_resending_book(
    tmp_path, monkeypatch
):
    from novel.library import processes

    monkeypatch.setattr(processes, "MAX_SCENES", 2)
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        first = proposal()
        first.update(成员=first["成员"][:2], 状态="开放", 联系=[], 获知=[])
        second = proposal()
        second.update(成员=second["成员"][2:], 披露=[])
        r.frames = [
            (("L02", "main"), first),
            (("L02", "main"), second),
            *review((2, 4), kind="因果"),
            *review((3,), kind="当场听见"),
        ]
        result = service.run(summaries=False)
        (story,) = result.from_event(4)
        assert [m.data.position for m in story.members] == [1, 2, 3, 4]
        assert story.links[0].verified and story.links[0].data.left == 2
        assert TEXT[3] not in r.calls[0][1]
        assert TEXT[1] in r.calls[1][1] and TEXT[3] in r.calls[1][1]
        assert not r.frames


@pytest.mark.parametrize("late", [False, True])
def test_case_G03_late_alias_revelation_does_not_backdate_identity(tmp_path, monkeypatch, late):
    import sys

    from novel.library.evidence import Name

    reveal = "当事人说明阿春就是阿青。"
    lines = list(TEXT)
    lines[1] = "阿春拿渡牌去守南门。"
    lines[1 + int(late)] += reveal
    monkeypatch.setattr(sys.modules[__name__], "TEXT", tuple(lines))
    monkeypatch.setattr(sys.modules[__name__], "NAMES", ("阿青", "阿春", "小宋", "石头"))
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        rows = (1, 2, 3) if late else (1, 2)
        readings = review(rows)
        readings[-1][1]["身份"] = "同人"
        observations = readings[0][1]["观察"]
        observations[-1].update(原称="阿春", 所指="阿青", 性质="明确指认")
        answer = proposal()
        answer.update(联系=[], 获知=[])
        r.frames = [*readings, (("L02", "main"), answer)]
        result = service.run(summaries=False)
        names = {
            row.number: row.data for row in result.groups[0].records if isinstance(row.data, Name)
        }
        assert result.identity.people[2] == 1
        assert names[2].person == (2 if late else 1)
        assert names[2].original == "阿春"


def test_case_G03_volume_gap_does_not_take_material_from_next_volume(tmp_path, monkeypatch):
    with source(tmp_path, monkeypatch) as (service, r, _, _):
        answer = proposal()
        answer.update(联系=[], 获知=[])
        r.frames = [
            (("L02", "main"), answer),
            (("L02", "merge"), summary(1, 2) | {"待补段": [3]}),
            (("L02", "merge"), summary(3, 4)),
            *review((3, 4)),
            (("L02", "merge"), summary(1, 2, 3, 4)),
            *review((1, 2, 3, 4)),
        ]
        result = service.run()
        assert [d.verified for d in result.descriptions] == [False, True, True]
        assert TEXT[2] not in r.calls[1][1]
        assert not r.frames
