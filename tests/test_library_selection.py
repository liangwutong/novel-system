"""G09. Genuine U12 grants and L05 gateway, synthetic service replies and ranked positions."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Action, Receiver, RightsError, Rule, Selection, Use, Window
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.learning.question.protocol import Permit, render
from novel.library.rank import Result
from novel.library.read import Admission, Edition, Reads
from novel.library.retrieve import Access, Source
from novel.storage.rights import LocalPackage
from tests.test_gateway_approval import GRANT
from tests.test_library_processes import Tape
from tests.test_library_rank import item, recall
from tests.test_library_scenes import workspace
from tests.test_rights import bundle

pytestmark = pytest.mark.offline
ID = "3" * 32
BOOK = "learning_" + ID
WHO = Receiver("L05", "deepseek", "cn", 0, False, False)
TEXT = ("客人搁下算盘，选择归还，失了生意。", "老板给客人还清了债。", "窗外有人冒雨等着。")
OTHER = "老客选择等待，失了生意。"
GATHER = ("L05", "gather")
SELECT = ("L05", "select")
STOP = dict(决定="结束取材")


def span(a, b=None):
    return dict(起段=a, 起点=0, 止段=b or a, 止点=len(TEXT[(b or a) - 1]))


def mark(n, para, text):
    return dict(候选号=n, 段号=para, 起点=0, 原句=text)


def choice(n=1):
    area = span(1)
    if n == 2:
        area["止点"] = len(OTHER)
    return dict(
        候选号=n,
        顺序=n,
        连读范围=[area],
        避用处=["不得借用物件"],
        点读问题="",
        停读位置=[],
        停读理由="",
    )


def used():
    return dict(
        结论="可用",
        原段依据=[mark(1, 1, TEXT[0])],
        取舍理由="动作先于请求",
        缺口=[],
        选段=[choice()],
        对读=[],
    )


def pair(n, term, other=OTHER):
    source = mark(n, 1, TEXT[0] if n == 1 else other)
    return dict(
        候选号=n,
        前提="欠债",
        可选行动=["归还", "等待"],
        实际选择=term,
        代价="失了生意",
        后续影响="失了生意",
        选择依据=source,
        后果依据=source,
    )


@contextmanager
def session(tmp_path, *, allow=True, two=False, other_text=OTHER, handoff=None):
    from novel.library.selection import Selector

    if handoff is None:
        q = recall().question
        q = q.model_copy(update={"需读范围": q.需读范围.model_copy(update={"粒度": "场景"})})
        token = Permit("9" * 64, 2, 3)
        anonymous = ID
        raw = render(q, token, anonymous)
    else:
        from novel.library.retrieve.model import decode

        raw, token = handoff
        q, anonymous, _ = decode(raw)
    project = "learning_" + anonymous
    with workspace(tmp_path, chapters=TEXT, project=project, allow=False) as (
        (existing, prepared, base, _),
        _,
        ledger,
    ):
        reader = existing.authority.reader
        catalogs = [prepared.edition.catalog]
        if two:
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(
                    "tests.test_rights.TEXT",
                    other_text + "\r\n小桥外。\n甲停步。\n乙回头。\n收伞。",
                )
                other, pin = bundle(tmp_path / "originals", owner="作品乙")
            catalogs.append(other)
            reader = replace(
                reader, package=LocalPackage(tmp_path / "originals", (prepared.pin, pin))
            )
        display = {}
        sources = []
        hits = []
        for number, cat in enumerate(catalogs, 1):
            bounds = Window(1, 0, len(cat.lines), cat.lines[-1].length)
            original = replace(
                base,
                name=f"检索{number}",
                catalog=cat.fingerprint,
                rules=tuple(Rule(act, bounds) for act in (Action.READ, Action.SEARCH)),
            )
            ledger.issue(original)
            sources.append(Source(Selection(original, bounds)))
            rights = (Rule(Action.READ, bounds), Rule(Action.DISPLAY, bounds, WHO))
            if allow:
                rights += (Rule(Action.SEND, bounds, WHO),)
            grant = replace(original, name=f"展示{number}", rules=rights)
            ledger.issue(grant)
            display[cat.fingerprint] = grant
            where = Window(1, 0, 1, cat.lines[0].length)
            hits.append(
                replace(
                    item(number),
                    version=cat.fingerprint,
                    stamp=original.fingerprint,
                    hit=where,
                    target=where,
                    quote=TEXT[0] if number == 1 else other_text,
                )
            )
        # Keep the received bytes, including the original W01-reviewed budget.
        identity = sha256(raw).hexdigest()
        acl = Admission(
            Access(
                anonymous,
                token.token,
                Use(base.subject, project, "summary", Action.SEARCH),
                tuple(sources),
            ),
            token.queries,
            token.reads,
        )
        table = {c.fingerprint: Edition(c, reader, "4" * 64) for c in catalogs}
        data = SimpleNamespace(
            display=display, ledger=ledger, tape=Tape(), calls=[], identity=identity, q=q
        )

        def search(raw, expression, excluded):
            data.calls.append(expression)
            return Result(identity, "7" * 64, tuple(hits) if not expression else (), (), ())

        def resolve(d, version, stamp):
            return table[version]

        reads = Reads(
            existing.service.db,
            raw,
            access=lambda i: acl if i == identity else None,
            search=search,
            resolve=resolve,
        )
        cfg = load_config(tmp_path / "run.toml", base=tmp_path / "base.toml", environ={})
        data.tape.runtime = existing.service.runtime
        gateway = replay_gateway(
            cfg, existing.service, Authority(lambda *_: GRANT, reader), replay=data.tape
        )

        def access(receipt, ref):
            assert receipt == identity == ref.request
            return display[ref.version]

        data.selector = Selector(
            gateway, reads, WHO, access, contrast=lambda key: two and key == identity
        )
        data.reads = reads
        yield data


def test_case_G09_display_expand_gather_select_replay_and_revoke(tmp_path):
    with session(tmp_path) as d:
        expand = dict(决定="扩读原作", 候选号=1, 范围=[span(2)], 所缺="回应")
        d.tape.frames = [(GATHER, expand), (GATHER, STOP), (SELECT, used())]
        result = d.selector.run()
        assert len(result.parts) == 1 and not result.parts[0].long
        assert result.parts[0].reading.citations[0].quote == TEXT[0]
        assert result.parts[0].reading.use.mode is Action.DISPLAY
        assert d.reads.current().expansions == 1
        initial, after, final = [x[1] for x in d.tape.calls]
        assert TEXT[0] in initial and TEXT[1] not in initial and TEXT[1] in after
        assert all(
            TEXT[2] not in m and BOOK not in m and "9" * 64 not in m and "标题藏有后卷秘密" not in m
            for m in (initial, after, final)
        )
        assert "定选" in final
        assert d.selector.run() == result and len(d.tape.calls) == 3 and d.calls == [""]
        d.ledger.revoke(next(iter(d.display.values())))
        with pytest.raises(RightsError):
            d.selector.run()
        assert len(d.tape.calls) == 3


def test_case_G09_high_rank_is_not_authority_to_read_or_adopt(tmp_path):
    with session(tmp_path) as d:
        no = dict(
            结论="无合适材料",
            原段依据=[mark(1, 1, TEXT[0])],
            取舍理由="原文有欠款但没有本次所求的互动",
            缺口=["谁承担后果"],
        )
        d.tape.frames = [(GATHER, STOP), (SELECT, no)]
        result = d.selector.run()
        assert not result.parts and result.gaps == ("谁承担后果",)
        assert d.reads.current().expansions == 2
        first, last = [m for _, m in d.tape.calls]
        assert "命中只作定位" in first and "后来回想" in first and "无合适材料" in last
        assert "读者" in last and "取舍理由" in last and "写法" in last
        assert "关系积累" in last and "跨卷" in last and "标明缺口" in last
        assert "取舍理由" not in first
        assert all(TEXT[1] not in m for m in (first, last))
        assert d.selector.run() == result and len(d.tape.calls) == 2


def test_case_G09_no_send_or_unregistered_grant_is_never_displayed(tmp_path):
    with session(tmp_path, allow=False) as d:
        with pytest.raises(RightsError):
            d.selector.run()
        assert not d.tape.calls
        key = next(iter(d.display))
        original = d.display[key]
        d.display[key] = replace(
            original, rules=original.rules + (Rule(Action.SEND, original.rules[0].bounds, WHO),)
        )
        with pytest.raises(RightsError):
            d.selector.run()
        assert not d.tape.calls


@pytest.mark.parametrize("failure", ["double", "future", "missing_stop", "order"])
def test_case_G09_forbid_extra_action_unread_evidence_and_unpaired_stop(tmp_path, failure):
    with session(tmp_path) as d:
        data = used()
        if failure == "double":
            d.tape.frames = [(GATHER, STOP | {"新问法": "付清"})]
        else:
            if failure == "future":
                data["原段依据"] = [mark(1, 3, TEXT[2])]
            if failure == "missing_stop":
                data["选段"][0]["停读位置"] = [dict(段号=1, 止点=2)]
            if failure == "order":
                data["选段"][0]["顺序"] = 2
            d.tape.frames = [(GATHER, STOP), (SELECT, data)]
        with pytest.raises(DispatchError):
            d.selector.run()
        assert not d.tape.frames and d.reads.current().expansions == 2


def test_case_G09_empty_requery_closes_tools_and_removes_old_quotes(tmp_path):
    with session(tmp_path) as d:
        action = dict(决定="查范例", 新问法="付清", 原范围=d.q.需读范围.model_dump(), 排除项=[1])
        no = dict(结论="无合适材料", 原段依据=[], 取舍理由="重查无新增", 缺口=["缺后果"])
        d.tape.frames = [(GATHER, action), (GATHER, STOP), (SELECT, no)]
        assert not d.selector.run().parts
        assert d.calls == ["", "付清"] and d.reads.current().stopped
        assert all(TEXT[0] not in m for _, m in d.tape.calls[1:])
        assert not d.selector.run().parts and len(d.tape.calls) == 3


@pytest.mark.parametrize("same", [True, False])
def test_case_G09_pair_needs_different_choices_and_evidence(tmp_path, same):
    other = OTHER.replace("等待", "归还") if same else OTHER
    with session(tmp_path, two=True, other_text=other) as d:
        data = used()
        data["原段依据"].append(mark(2, 1, other))
        data["选段"].append(choice(2))
        data["对读"] = [pair(1, "归还"), pair(2, "归还" if same else "等待", other)]
        d.tape.frames = [(GATHER, STOP), (SELECT, data)]
        result = d.selector.run()
        assert len(result.parts) == (1 if same else 2)


def test_case_G09_later_range_goes_to_reading_never_auto_quoted(tmp_path):
    with session(tmp_path) as d:
        data = used()
        data["选段"][0].update(
            连读范围=[span(1, 2)], 停读位置=[dict(段号=1, 止点=3)], 停读理由="先看反应前"
        )
        d.tape.frames = [(GATHER, STOP), (SELECT, data)]
        (part,) = d.selector.run().parts
        assert part.long and part.reading is None and part.stop == (1, 3)
        assert all(TEXT[1] not in m for _, m in d.tape.calls)


def test_case_G09_interrupted_query_resumes_gather_without_resubmission(tmp_path):
    from novel.library.read import Interrupted

    with session(tmp_path) as d:
        action = dict(决定="查范例", 新问法="付清", 原范围=d.q.需读范围.model_dump(), 排除项=[])
        d.tape.frames = [(GATHER, action), (GATHER, STOP), (SELECT, used())]
        original = d.reads.search

        def fail(raw, expression, excluded):
            if expression:
                raise OSError()
            return original(raw, expression, excluded)

        d.reads.search = fail
        with pytest.raises(Interrupted):
            d.selector.run()
        assert len(d.tape.calls) == 1
        d.reads.search = original
        result = d.selector.run()
        assert result.parts and d.reads.current().queries == 0 and d.reads.current().expansions == 2
        assert d.calls == ["", "付清"] and len(d.tape.calls) == 3
        assert "已改问" in d.tape.calls[-1][1] and "同源组" in d.tape.calls[-1][1]
        assert "版本别号" in d.tape.calls[-1][1] and "本轮只能结束取材" in d.tape.calls[-2][1]


@pytest.mark.parametrize("problem", ["not_open", "forged", "wrong_group"])
def test_case_G09_comparison_needs_scope_and_separate_evidence(tmp_path, problem):
    with session(tmp_path, two=True) as d:
        data = used()
        data["原段依据"].append(mark(2, 1, OTHER))
        data["选段"].append(choice(2))
        data["对读"] = [pair(1, "归还"), pair(2, "等待")]
        if problem == "not_open":
            d.selector.contrast = None
        if problem == "forged":
            data["对读"][1]["代价"] = "耗光积蓄"
        if problem == "wrong_group":
            data["对读"][1]["选择依据"] = mark(1, 1, TEXT[0])
        d.tape.frames = [(GATHER, STOP), (SELECT, data)]
        with pytest.raises(DispatchError):
            d.selector.run()


def test_case_G09_reject_an_expansion_before_accessing_unapproved_range(tmp_path):
    with session(tmp_path) as d:
        key = next(iter(d.display))
        old = d.display[key]
        narrow = replace(
            old,
            name="只展示首段",
            rules=tuple(replace(rule, bounds=Window(1, 0, 1, len(TEXT[0]))) for rule in old.rules),
        )
        d.ledger.issue(narrow)
        d.display[key] = narrow
        d.tape.frames = [(GATHER, dict(决定="扩读原作", 候选号=1, 范围=[span(2)], 所缺="回应"))]
        with pytest.raises(DispatchError):
            d.selector.run()
        assert d.reads.current().expansions == 2 and len(d.tape.calls) == 1
