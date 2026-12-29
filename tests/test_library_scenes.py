"""G01. Self-written two-chapter text. Only the transport holds the expected decisions."""

import json
from contextlib import contextmanager
from datetime import timedelta

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import Action, Grant, Reader, Receiver, RightsError, Rule, Window
from novel.core.runtime import Scope
from novel.gateway.dispatch.authority import Authority
from novel.storage.material import LocalMaterialStore
from novel.storage.rights import LocalLedger, LocalPackage
from novel.storage.sqlite import Database
from novel.workflow.lease import LeaseService
from tests.test_commission_extract import meter, verify_flash
from tests.test_gateway_approval import GRANT, digest, encode
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
WHO = Receiver("L01", "deepseek", "cn", 0, False, False)
ASK = "罗七问小禾：“账在吗？”"
REACH = "罗七伸手，等着答话。"
GIVE = "小禾递账。"
OTHER = "隔壁也有罗七。"
A = ASK + "\r\n" + REACH
B = GIVE + "\n" + OTHER


class Answers:
    def __init__(self):
        self.calls = []
        self.frames = []

    def __call__(self, raw, *, fingerprint, verified):
        assert verified and digest(raw) == fingerprint
        packet = json.loads(raw)
        assert packet["locator"]["card"] == "L01" and packet["locator"]["mode"] == "main"
        assert packet["context"]["tools"] == []
        packet["body"] = verify_flash(packet, 4000, thinking=False)
        self.calls.append(packet)
        return (
            encode(
                dict(
                    id="synthetic",
                    model="deepseek-flash",
                    usage=meter(200, 120),
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(
                                role="assistant", content=encode(self.frames.pop(0)).decode()
                            ),
                        )
                    ],
                )
            ),
        )


@contextmanager
def workspace(tmp_path, *, chapters=(A, B), project="annotation_book", allow=True, marks=()):
    from novel.library.ingest import Chapter, Manifest, ingest

    cfg_file = tmp_path / "run.toml"
    base = tmp_path / "base.toml"
    base.write_text('[endpoints]\ndeepseek="https://api.deepseek.com"\n')
    cfg_file.write_text('space="replay"\nbudget_fen=100\npurposes=["summary"]')
    cfg = load_config(cfg_file, base=base, environ={})
    clock = Clock()
    runtime = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    files = {str(i): s.encode() for i, s in enumerate(chapters, 1)}
    entries = tuple(
        Chapter(i, str(i), digest(files[str(i)]), "标题藏有后卷秘密", marks=marks if i == 1 else ())
        for i in range(1, len(files) + 1)
    )
    doc = Manifest(
        "书名须隔离",
        "来源须隔离",
        1,
        "组甲",
        "批甲",
        "自拟",
        "本地撤回",
        GRANT,
        True,
        len(entries),
        entries,
    )
    pack = tmp_path / "originals"
    prepared = ingest(
        doc, files, lambda key: LocalMaterialStore(pack, key, external=True), lambda *_: GRANT
    )
    rules = [
        Rule(a, w) for w in prepared.sections for a in (Action.READ, Action.RETAIN, Action.PARSE)
    ]
    if allow:
        rules.extend(
            Rule(a, w, WHO) for w in prepared.sections for a in (Action.ANNOTATE, Action.SEND)
        )
    now = clock.utc_now()
    grant = Grant(
        "本地许可",
        1,
        prepared.version,
        cfg.subject,
        project,
        "summary",
        now,
        now + timedelta(days=1),
        GRANT,
        tuple(rules),
    )
    ledger = LocalLedger(tmp_path / "rights")
    ledger.issue(grant)
    reader = Reader(
        LocalPackage(pack, (prepared.pin,)), ledger, cfg.subject, project, clock.utc_now
    )
    answers = Answers()
    answers.runtime = runtime
    with Database(tmp_path / "work.db", subject=cfg.subject, book_id=project) as db:
        service = LeaseService(db, runtime)
        gw = replay_gateway(cfg, service, Authority(lambda *_: GRANT, reader), replay=answers)
        yield (gw, prepared, grant, WHO), answers, ledger


def mark(text, n=1, expanded=""):
    return dict(段号=n, 原句=text, 扩引=expanded)


def piece(text, n=1, *, carry=False, actor="", action=None):
    proof = mark(text, n)
    names = (
        [dict(号=1, 原称=actor, 在场="是", 听见="未知", 误解="未知", 引证=proof)] if actor else []
    )
    return dict(
        首=proof,
        尾=proof,
        续前场=carry,
        视角="旁白",
        人称="第三",
        距离="近",
        场合="渡口",
        参与者=names,
        声音=[dict(说者="旁白", 听者="未明", 原句=[proof])],
        动作=[action] if action else [],
        关系=[],
        规则=[],
    )


def reply(i):
    text = (ASK, REACH, GIVE)[i - 1]
    action = dict(
        号=i + 10,
        接前号=i + 9 if i > 1 else 0,
        行动者=1 if i == 1 else 0,
        原称="罗七",
        对象="小禾",
        问题="账本去向",
        所求="取得账本",
        限制="",
        选择="询问",
        性质="行动",
        结果="小禾递出账本" if i == 3 else "",
        未完=i < 3,
        引证=mark(text),
    )
    rows = [piece(text, carry=i > 1, actor="罗七" if i == 1 else "", action=action)]
    if i == 3:
        rows.append(piece(OTHER, 2, actor="罗七"))
    return dict(场景=rows, 待辨=[])


def test_case_G01_cross_chapter_handoff_and_recovery(tmp_path):
    from novel.core.rights import Selection, Use
    from novel.library.evidence.checks import excerpts, locate, validate
    from novel.library.scenes import Scenes

    with workspace(tmp_path) as (args, answers, ledger):
        gw, prepared, grant, _ = args
        answers.frames = [reply(i) for i in (1, 2, 3)]
        report = Scenes(*args, limit=13).run()
        assert not report.gaps and not report.open
        assert report.chapters == ((1, digest(A.encode())), (2, digest(B.encode())))
        assert len(report.groups) == 1
        group = report.groups[0]
        kinds = [type(r.data).__name__ for r in group.records]
        assert kinds.count("Scene") == 2 and kinds.count("Event") == 1
        names = [r.data.person for r in group.records if type(r.data).__name__ == "Name"]
        assert len(set(names)) == 2
        event = next(r for r in group.records if type(r.data).__name__ == "Event")
        assert event.data.result == "小禾递出账本" and [q.text for q in event.quotes] == [
            ASK,
            REACH,
            GIVE,
        ]
        assert group.responsibility == Window(1, 0, 4, len(OTHER))
        selection = Selection(grant, prepared.sections[0])
        read = gw.authority.reader.prepare(
            Use(grant.subject, grant.project, "summary", Action.PARSE), (selection,)
        )
        data = locate(
            group.records,
            selection,
            excerpts(read.citations[0]),
            prepared.edition.catalog,
            group.responsibility,
            prepared,
        )
        validate({}, data)
        assert len(answers.calls) == 3
        for call in answers.calls:
            msg = call["body"]["messages"][-1]["content"]
            assert not any(
                term in msg
                for term in ("标题藏有后卷秘密", "书名须隔离", "来源须隔离", "小禾递出账本")
            )
            assert all(
                b["slot"] == "责任原文"
                for b in call["context"]["materials"]
                if b["scope"] == "external"
            )
        second = answers.calls[1]["body"]["messages"][-1]["content"]
        assert ASK in second and "上批接缝" in second and "账本去向" in second and "11" in second
        assert Scenes(*args, limit=13).run() == report and len(answers.calls) == 3
        ledger.revoke(grant)
        with pytest.raises(RightsError):
            Scenes(*args, limit=13).run()


def test_case_G01_missing_response_keeps_one_open_action(tmp_path):
    from novel.library.scenes import Scenes

    with workspace(tmp_path, chapters=(A,)) as (args, answers, _):
        answers.frames = [reply(1), reply(2)]
        report = Scenes(*args, limit=13).run()
        assert len(report.open) == 1 and not report.gaps
        event = next(r for r in report.groups[0].records if type(r.data).__name__ == "Event")
        assert event.data.result is None and len(event.quotes) == 2


def test_case_G01_gap_repair_only_affected_batch(tmp_path):
    from novel.library.scenes import Scenes

    with workspace(tmp_path) as (args, answers, _):
        bad = reply(3)
        bad["场景"].pop()
        answers.frames = [reply(1), reply(2), bad]
        report = Scenes(*args, limit=13).run()
        assert [(g.batch, g.reason) for g in report.gaps] == [(3, "coverage")]
        answers.frames = [reply(3)]
        fixed = Scenes(*args, limit=13).run()
        assert not fixed.gaps and not fixed.open
        assert len(answers.calls) == 4
        assert [c["locator"]["chapter"] for c in answers.calls] == [1, 1, 2, 2]
        first, retry = (c["body"]["messages"][-1]["content"] for c in answers.calls[-2:])
        assert "已剔除相邻文字" in retry and "已剔除相邻文字" not in first
        assert REACH in first and REACH not in retry and GIVE in retry


@pytest.mark.parametrize("project,allow", [("本书", True), ("annotation_book", False)])
def test_case_G01_annotations_need_own_scope_and_send_grant(tmp_path, project, allow):
    from novel.library.scenes import Scenes

    with workspace(tmp_path, project=project, allow=allow) as (args, answers, _):
        with pytest.raises((RightsError, PermissionError)):
            Scenes(*args, limit=13).run()
        assert not answers.calls


def test_case_G01_split_sentences_then_code_points(tmp_path):
    from novel.library.scenes import Scenes

    text = "水。只听见🙂踏过断桥。"
    pieces = ("水。", "只听见🙂踏", "过断桥。")
    with workspace(tmp_path, chapters=(text,)) as (args, answers, _):
        answers.frames = [dict(场景=[piece(t, carry=i > 0)], 待辨=[]) for i, t in enumerate(pieces)]
        report = Scenes(*args, limit=5).run()
        assert not report.gaps and report.chapters == ((1, digest(text.encode())),)
        assert [b.responsibility for b, _ in report.annotations] == [
            Window(1, 0, 1, 2),
            Window(1, 2, 1, 7),
            Window(1, 7, 1, 11),
        ]
        first = report.groups[0].records[0]
        assert [q.text for q in first.quotes] == [text]


def test_case_G01_ambiguous_quote_needs_exact_expansion(tmp_path):
    from novel.library.scenes import Scenes

    text = "门开了，又开了。"
    with workspace(tmp_path, chapters=(text,)) as (args, answers, _):
        bad = piece(text)
        bad["声音"][0]["原句"] = [mark("开了")]
        fixed = piece(text)
        fixed["声音"][0]["原句"] = [mark("开了", expanded="又开了")]
        answers.frames = [dict(场景=[v], 待辨=[]) for v in (bad, fixed)]
        first = Scenes(*args).run()
        assert first.gaps[0].reason == "ambiguous_quote" and not first.groups
        assert not Scenes(*args).run().gaps
        assert not Scenes(*args).run().gaps and len(answers.calls) == 2


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("接前号", 99, "broken_action"),
        ("对象", "另一人", "broken_action"),
        ("问题", "交出钥匙", "broken_action"),
        ("原称", "另一罗七", "broken_action"),
        ("引证", mark(ASK, 2), "alias"),
    ],
)
def test_case_G01_no_false_continuation(tmp_path, field, value, reason):
    from novel.library.scenes import Scenes

    with workspace(tmp_path, chapters=(A,)) as (args, answers, _):
        wrong = reply(2)
        wrong["场景"][0]["动作"][0][field] = value
        answers.frames = [reply(1), wrong]
        report = Scenes(*args, limit=13).run()
        assert report.gaps[0].reason == reason and not report.groups


def test_case_G01_body_only_across_nonbody_break(tmp_path):
    from novel.library.scenes import Scenes

    text = "停步。\r\n广告不能发送。\r\n回头。"
    with workspace(tmp_path, chapters=(text,), marks=((2, "ad"),)) as (args, answers, _):
        answers.frames = [dict(场景=[piece(s)], 待辨=[]) for s in ("停步。", "回头。")]
        report = Scenes(*args).run()
        assert [group.responsibility for group in report.groups] == [
            Window(1, 0, 1, 3),
            Window(3, 0, 3, 3),
        ]
        assert [g.records[0].number for g in report.groups] == [1, 2]
        for c in answers.calls:
            assert "广告不能发送" not in c["body"]["messages"][-1]["content"]


def test_case_G01_continuous_non_event_does_not_erase_pending_alias(tmp_path):
    from novel.library.scenes import Scenes

    pause = "日影向门边移去。"
    with workspace(tmp_path, chapters=(ASK + "\n" + pause, B)) as (args, answers, _):
        still = dict(场景=[piece(pause, carry=True)], 待辨=["听者尚未答复"])
        response = reply(3)
        response["场景"][0]["动作"][0]["接前号"] = 11
        answers.frames = [reply(1), still, response]
        report = Scenes(*args, limit=13).run()
        assert not report.gaps and not report.open
        event = next(r for r in report.groups[0].records if type(r.data).__name__ == "Event")
        assert [q.text for q in event.quotes] == [ASK, GIVE]
        assert report.annotations[1][1].待辨 == ["听者尚未答复"]
        assert "账本去向" in answers.calls[2]["body"]["messages"][-1]["content"]


def test_case_G01_annotation_book_never_sends_a_commission(tmp_path, monkeypatch):
    from dataclasses import replace

    from novel.gateway.schema import ReplySchema
    from novel.library.scenes import Answer, Scenes
    from novel.prompts import RoundKey

    with workspace(tmp_path, chapters=(ASK,)) as (args, answers, _):
        gateway = args[0]
        prepare = gateway.prepare
        captured = []

        def capture(job):
            captured.append(job)
            return prepare(job)

        monkeypatch.setattr(gateway, "prepare", capture)
        answers.frames = [reply(1)]
        Scenes(*args).run()
        job = replace(
            captured[0],
            schema=ReplySchema(RoundKey("I01"), Answer),
            receiver=replace(WHO, role="I01"),
            external=None,
        )
        with pytest.raises(PermissionError, match="annotation_scope"):
            prepare(job)
        assert len(answers.calls) == 1


def test_case_G01_interruption_after_dispatch_commit_uses_journal(tmp_path):
    from novel.core.runtime import Phase
    from novel.library.scenes import Scenes

    with workspace(tmp_path, chapters=(A,)) as (args, answers, _):
        clock = answers.runtime.clock
        answers.frames = [reply(1), reply(2)]

        def stop(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == "dispatch":
                raise InterruptedError("post_commit")

        clock.pause = stop
        with pytest.raises(InterruptedError, match="post_commit"):
            Scenes(*args, limit=13).run()
        assert len(answers.calls) == 1
        clock.pause = lambda event: None
        report = Scenes(*args, limit=13).run()
        assert len(report.open) == 1 and not report.gaps
        assert len(answers.calls) == 2 and not answers.frames
        assert not args[0].service.recover().ready


def test_case_G01_number_actions_by_original_order(tmp_path):
    from novel.library.scenes import Scenes

    text = "罗七先问账。随后取伞。"
    with workspace(tmp_path, chapters=(text,)) as (args, answers, _):
        local = piece(text, actor="罗七")
        template = reply(1)["场景"][0]["动作"][0]
        local["动作"] = [
            template
            | dict(
                号=2,
                选择="取伞",
                对象="伞",
                问题="遮雨",
                结果="取到伞",
                未完=False,
                引证=mark("随后取伞。"),
            ),
            template | dict(号=9, 引证=mark("罗七先问账。")),
        ]
        answers.frames = [dict(场景=[local], 待辨=[])]
        report = Scenes(*args).run()
        events = [
            (r.number, r.data.choice)
            for r in report.groups[0].records
            if type(r.data).__name__ == "Event"
        ]
        assert events == [(1, "询问"), (2, "取伞")] and report.open == (1,)


@pytest.mark.parametrize("gap", ["", "字", "。"])
def test_case_G01_source_padding_recovered_without_claiming_missing_text(tmp_path, gap):
    from novel.library.scenes import Scenes

    a, b = "咔哒。", "匣盖翘起。"
    text = f"　　{gap}{a}  \r\n　　{b}\t"
    with workspace(tmp_path, chapters=(text,)) as (args, tape, _):
        scene = piece(a)
        scene["尾"] = mark(b, 2)
        scene["声音"][0]["原句"].append(mark(b, 2))
        tape.frames = [dict(场景=[scene], 待辨=[])]
        report = Scenes(*args).run()
        if gap:
            assert not report.chapters and report.gaps[0].reason == "coverage"
            return
        assert not report.gaps and report.chapters == ((1, digest(text.encode())),)
        assert [q.text for q in report.groups[0].records[0].quotes] == text.splitlines()
        assert Scenes(*args).run() == report and len(tape.calls) == 1
