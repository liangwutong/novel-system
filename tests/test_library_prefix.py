"""G11. The assertions look at the provider body, never at an extracted question alone."""

import json
from dataclasses import replace

import pytest

from novel.core.rights import Window
from novel.gateway.dispatch import DispatchError
from novel.library.reading import events
from tests import test_library_reading as read
from tests import test_library_selection as lookup

pytestmark = pytest.mark.offline
EARLY = "门还锁着，老钥匙在他手里。"
AFTER = "他转身走向台阶。"
LEFT = "小陈决定离去。"
RIGHT = "小陈决定等候。"
STOP = ("L06", "stop")
CONTRAST = ("L06", "contrast")


def first():
    return dict(
        已证事实=[dict(内容="门仍未开", 依据=[1])],
        可选去向=[dict(去向="请人开门", 限制=[1], 依据=[1])],
        原句=[dict(段号=1, 起点=0, 原句=EARLY)],
        回读位置=[lookup.span(1) | {"止点": len(EARLY)}],
    )


def later(quote):
    return dict(
        仍可成立=[],
        新增依据=[dict(段号=2, 起点=0, 原句=quote, 所见变化="出现新的决定", 关联去向=[1])],
        受影响者=[dict(人物="小陈", 依据=[1])],
        连读范围=[lookup.span(1, 2)],
    )


def approval(stop=None, hidden="隐名"):
    stop = stop or (1, len(EARLY) + 2)
    gather, (_, answer) = read.select(2)
    answer["选段"][0].update(
        停读位置=[dict(段号=stop[0], 止点=stop[1])],
        停读理由="已知" + hidden,
        点读问题="是不是去见了" + hidden,
        避用处=["暗物" + hidden],
    )
    answer["取舍理由"] = "全程摘要" + hidden
    return gather, (lookup.SELECT, answer)


def ordinary():
    page = read.batch(1, 2, stop="结束")
    page.update(已读范围=[lookup.span(1, 2)], 连读原段=[lookup.span(1, 2)])
    return (read.BATCH, page), (read.MERGE, read.merged(1, 2))


def capture(monkeypatch):
    seen = []
    invoke = read.Messages.__call__

    def record(self, raw, **kw):
        packet = json.loads(raw)
        if packet["locator"]["card"] == "L06":
            body = json.loads(packet["body"])
            seen.append((packet["locator"]["mode"], body))
        return invoke(self, raw, **kw)

    monkeypatch.setattr(read.Messages, "__call__", record)
    return seen


def test_case_G11_suffix_cannot_change_the_visible_prefix(tmp_path, monkeypatch):
    from novel.prompts import RoundKey, load_registry

    frozen = []
    for side, suffix, hidden in (("a", LEFT, "密令甲"), ("b", RIGHT, "密令乙")):
        folder = tmp_path / side
        folder.mkdir()
        with monkeypatch.context() as m:
            seen = capture(m)
            lines = (
                EARLY + AFTER + hidden,
                suffix + hidden + ("代为还债" * 90 if side == "a" else ""),
            )
            with read.session(folder, lines=lines) as d:
                d.tape.frames = [
                    *approval(hidden=hidden),
                    (STOP, first()),
                    (CONTRAST, later(suffix)),
                    *ordinary(),
                ]
                (result,) = d.reading.run(focus="秘密与重释")
                comparison = result.comparison
                assert comparison.prefix == Window(1, 0, 1, len(EARLY))
                assert comparison.first.可选去向[0].限制 == [1]
                assert comparison.follow.新增依据[0].原句 == suffix
                assert [mode for mode, _ in seen] == ["stop", "contrast", "batch", "merge"]
                assert d.reading.run(focus="秘密与重释") == (result,) and len(seen) == 4
                a, b = seen[0][1], seen[1][1]
                assert len(a["messages"]) == len(b["messages"]) == 2
                frozen.append(a)
                question = load_registry().resolve(RoundKey(*STOP)).task_question
                contrast = load_registry().resolve(RoundKey(*CONTRAST)).task_question
                before = json.dumps(a, ensure_ascii=False)
                after = json.dumps(b, ensure_ascii=False)
                assert EARLY in before and question in before and contrast not in before
                assert (
                    suffix in after
                    and question not in after
                    and contrast in after
                    and "请人开门" in after
                )
                assert all(
                    text not in before
                    for text in (
                        AFTER,
                        hidden,
                        "标题藏有后卷秘密",
                        "代为还债",
                        "已知",
                        "暗物",
                        "全程摘要",
                        "书名须隔离",
                        "师父",
                        "第一次读到这句话",
                        lookup.BOOK,
                    )
                )
                rows = [e for e in events(d.selector.db) if e.mode == "stop"]
                assert len(rows) == 1 and rows[0].received == (comparison.prefix,)
                assert rows[0].cited == rows[0].received
    assert frozen[0] == frozen[1]


@pytest.mark.parametrize(
    "failure", ["post_as_pre", "pre_as_post", "bad_ref", "old_pair", "bad_change"]
)
def test_case_G11_missing_basis_cannot_change_the_initial_record(tmp_path, failure):
    with read.session(tmp_path, lines=(EARLY + AFTER, LEFT)) as d:
        a, b = first(), later(LEFT)
        pre = failure in ("post_as_pre", "bad_ref")
        if failure == "post_as_pre":
            a["原句"][0] = dict(段号=2, 起点=0, 原句=LEFT)
        elif failure == "pre_as_post":
            b["新增依据"][0].update(a["原句"][0])
        elif failure == "bad_change":
            b["新增依据"][0]["关联去向"] = [2]
        elif failure == "bad_ref":
            a["可选去向"][0]["限制"] = [2]
        else:
            b["仍可成立"] = [dict(去向号=3, 依据=[1])]
        d.tape.frames = [*approval(), (STOP, a), (CONTRAST, b)]
        with pytest.raises(DispatchError):
            d.reading.run()
        rows = [e for e in events(d.selector.db) if e.mode == "stop"]
        assert len(rows) == 1 and bool(rows[0].received) == (not pre)
        assert len(d.tape.calls) == (3 if pre else 4)


@pytest.mark.parametrize("unsafe", ["no_complete_sentence", "contaminated"])
def test_case_G11_unverified_prefix_downgrades_without_contrast(tmp_path, monkeypatch, unsafe):
    with read.session(tmp_path, lines=(EARLY + AFTER, LEFT)) as d:
        stop = (1, 2) if unsafe == "no_complete_sentence" else (1, len(EARLY) + 2)
        original = d.selector.gateway.prepare

        def tamper(job):
            packet = original(job)
            if job.schema.key.mode == "stop":
                wire = json.loads(packet.wire.body)
                wire["messages"][-1]["content"] += "后文密令"
                return replace(packet, wire=replace(packet.wire, body=json.dumps(wire).encode()))
            return packet

        monkeypatch.setattr(d.selector.gateway, "prepare", tamper)
        d.tape.frames = [*approval(stop=stop), *ordinary()]
        (result,) = d.reading.run()
        assert result.status == "局部" and not result.complete and result.comparison is None
        assert not any(e.mode in ("stop", "contrast") for e in events(d.selector.db))
        monkeypatch.setattr(d.selector.gateway, "prepare", original)
        assert d.reading.run() == (result,) and len(d.tape.calls) == 4


def test_case_G11_stop_at_start_of_new_paragraph_returns_to_previous_sentence(tmp_path):
    with read.session(tmp_path, lines=(EARLY + "“明天", LEFT)) as d:
        d.tape.frames = [
            *approval(stop=(2, 0)),
            (STOP, first()),
            (CONTRAST, later(LEFT)),
            *ordinary(),
        ]
        (result,) = d.reading.run()
        assert result.comparison.prefix == (Window(1, 0, 1, len(EARLY)))
        assert "明天" not in d.tape.calls[2][1]
