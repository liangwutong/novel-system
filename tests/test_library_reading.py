"""G10, synthetic long text, local U12 and signed gateway receipts."""

import json
from contextlib import contextmanager
from dataclasses import replace

import pytest

from novel.core.rights import Receiver, RightsError, Rule, Window
from novel.gateway.dispatch import DispatchError
from novel.prompts.compile import Budget
from tests import test_library_selection as lookup
from tests.test_library_processes import Tape

pytestmark = pytest.mark.offline
WHO = Receiver("L06", "deepseek", "cn", 0, False, False)
BATCH = ("L06", "batch")
MERGE = ("L06", "merge")
LARGE = tuple(
    (x + "。").ljust(7749, "a") + "。" for x in ("客人递账", "老板摆手", "路人还债", "客人回头")
)


class Messages(Tape):
    fail = None

    def __call__(self, raw, *, fingerprint, verified):
        packet = json.loads(raw)
        assert packet["locator"]["card"] != "L06" or not packet["context"]["tools"]
        (reply,) = super().__call__(raw, fingerprint=fingerprint, verified=verified)
        if self.fail == len(self.calls):
            raise ConnectionError("offline")
        if not self.fail or self.fail != -len(self.calls):
            return (reply,)
        data = json.loads(reply)
        data["choices"][0]["finish_reason"] = "length"
        return (json.dumps(data).encode(),)


def quote(n):
    return lookup.mark(1, n, lookup.TEXT[n - 1][:2])


def batch(n, end, *, again=(), stop=None):
    w = lookup.span(n)
    return dict(
        已读范围=[w],
        连读原段=[w],
        仍可成立的解释=[dict(判断="暂未见变化", 依据=[quote(n)], 复查段=list(again))],
        未解或跳过处=[],
        接续位置=stop or ("结束" if n == end else f"{n + 1}:0"),
    )


def merged(a, b, *, decision="可用", extra=()):
    return dict(
        重读范围=[lookup.span(a, b)],
        原句依据=[quote(a), quote(b)],
        反例=[],
        未读处=[],
        处理=decision,
        补读范围=list(extra),
        遗漏影响="" if decision == "可用" else "遗漏会改变判断",
    )


def select(last):
    answer = lookup.used()
    answer["原段依据"] = [quote(1)]
    answer["选段"][0]["连读范围"] = [lookup.span(1, last)]
    return (lookup.GATHER, lookup.STOP), (lookup.SELECT, answer)


@contextmanager
def session(tmp_path, *, lines=LARGE, limit=8000, rights=True):
    from novel.library.reading import Reading

    with pytest.MonkeyPatch.context() as p:
        p.setattr(lookup, "TEXT", lines)
        p.setattr(lookup, "Tape", Messages)
        with lookup.session(tmp_path) as d:
            old = next(iter(d.display.values()))
            grant = replace(
                old,
                name="连读",
                rules=tuple(
                    Rule(r.action, r.bounds, WHO if r.receiver else None) for r in old.rules
                ),
            )
            d.ledger.issue(grant)
            d.grant = grant
            d.reading = Reading(
                d.selector.gateway,
                d.selector,
                WHO,
                lambda key, ref: grant if rights and key == d.identity else old,
                budget=Budget(counter=lambda _, x: len(x)),
                net=limit,
            )
            yield d


def test_case_G10_four_batches_role_coverage_reopen_and_revoke(tmp_path):
    from novel.library.reading import events
    from novel.prompts import load_registry

    with session(tmp_path) as d:
        d.tape.frames = [
            *select(4),
            *((BATCH, batch(n, 4, again=(1,) if n == 4 else ())) for n in range(1, 5)),
            (MERGE, merged(1, 4)),
        ]
        (result,) = d.reading.run(focus="秘密与重释")
        assert result.status == "可用" and result.complete
        assert result.covered == (Window(1, 0, 4, 7750),)
        assert result.reading.use.receiver == WHO and len(d.tape.calls) == 7
        assert d.reading.run(focus="秘密与重释") == (result,) and len(d.tape.calls) == 7
        seen = events(d.selector.db)
        assert [t.role for t in seen].count("L05") == 2
        batches = [t for t in seen if t.mode == "batch"]
        assert len(batches) == 4 and sum(w.last - w.first + 1 for t in batches for w in t.sent) == 7
        assert [t.received for t in batches] == [(Window(n, 0, n, 7750),) for n in range(1, 5)]
        assert batches[-1].cited == (Window(4, 0, 4, 2),)
        assert all(t.version == result.part.ref.version and t.status == "accepted" for t in seen)
        assert len({t.receiver for t in seen}) == 2
        assert all(load_registry().questions["秘密与重释"] in body for _, body in d.tape.calls[2:])
        assert "客人递账" in d.tape.calls[-1][1] and "客人回头" in d.tape.calls[-1][1]
        assert "动作先于请求" not in d.tape.calls[2][1] and "不得借用物件" not in d.tape.calls[2][1]
        d.ledger.revoke(d.grant)
        with pytest.raises(RightsError):
            d.reading.run(focus="秘密与重释")
        assert len(d.tape.calls) == 7


def test_case_G10_unknown_transport_no_received_or_claim(tmp_path):
    from novel.library.reading import events

    with session(tmp_path) as d:
        d.tape.frames = [*select(2), (BATCH, batch(1, 2))]
        d.tape.fail = 3
        with pytest.raises(ConnectionError):
            d.reading.run()
        row = events(d.selector.db)[-1]
        assert (
            row.status == "unknown"
            and row.planned
            and not row.sent
            and not row.received
            and not row.cited
        )


def test_case_G10_truncated_batch_then_smaller_reread(tmp_path):
    from novel.library.reading import events

    lines = ("甲进入。", "乙递账。", "丙离去。", "丁转身。")
    with session(tmp_path, lines=lines, limit=8) as d:
        first = batch(1, 4, stop="3:0")
        first.update(已读范围=[lookup.span(1, 2)], 连读原段=[lookup.span(1, 2)])
        d.tape.frames = [*select(4), (BATCH, first), (BATCH, batch(3, 4))]
        d.tape.fail = -4
        with pytest.raises(DispatchError, match="truncated"):
            d.reading.run()
        row = events(d.selector.db)[-1]
        assert row.status == "truncated" and row.sent and not row.received and not row.cited
        d.tape.frames = [(BATCH, batch(3, 4)), (BATCH, batch(4, 4)), (MERGE, merged(1, 4))]
        (result,) = d.reading.run()
        assert result.complete and result.covered == (Window(1, 0, 4, 4),)
        assert len(d.tape.calls) == 7 and d.reading.run() == (result,)


@pytest.mark.parametrize("invalid", ["authority", "future", "resume", "range"])
def test_case_G10_authority_and_batch_fail_closed(tmp_path, invalid):
    with session(tmp_path, rights=invalid != "authority") as d:
        answer = batch(1, 3)
        if invalid == "future":
            answer["仍可成立的解释"][0]["依据"] = [quote(3)]
        if invalid == "resume":
            answer["接续位置"] = "结束"
        if invalid == "range":
            answer["连读原段"] = [lookup.span(1, 2)]
        d.tape.frames = [*select(3), (BATCH, answer)]
        with pytest.raises(RightsError if invalid == "authority" else DispatchError):
            d.reading.run()
        assert len(d.tape.calls) == (2 if invalid == "authority" else 3)


def test_case_G10_new_scope_l05_refill_only_rereads_changed_tail(tmp_path):
    lines = ("客人进入。", "乙递账本。", "丙离去。")
    with session(tmp_path, lines=lines, limit=5) as d:
        reopen = merged(1, 2, decision="补读", extra=[lookup.span(3)])
        approve = dict(决定="扩读原作", 候选号=1, 范围=[lookup.span(3)], 所缺="补读后果")
        d.tape.frames = [
            *select(2),
            (BATCH, batch(1, 2)),
            (BATCH, batch(2, 2)),
            (MERGE, reopen),
            (lookup.GATHER, approve),
            *select(3),
            (BATCH, batch(2, 3)),
            (BATCH, batch(3, 3)),
            (MERGE, merged(1, 3)),
        ]
        (result,) = d.reading.run()
        assert result.complete and result.covered == (Window(1, 0, 3, 4),)
        assert d.reads.current().expansions == 1 and d.calls == [""] and len(d.tape.calls) == 11
        assert d.reading.run() == (result,) and len(d.tape.calls) == 11


def test_case_G10_volume_merge_reopens_disputed_ends_and_excludes_middle(tmp_path, monkeypatch):
    from novel.library import ingest

    invoke = ingest.Chapter
    monkeypatch.setattr(
        ingest, "Chapter", lambda n, *a, **kw: invoke(n, *a, volume=1 + (n - 1) // 2, **kw)
    )
    with session(tmp_path) as d:
        d.reading.budget = replace(d.reading.budget, effective_limit=39000)
        final = merged(1, 4)
        final["重读范围"] = [
            lookup.span(1),
            lookup.span(2, 2) | {"止点": 2},
            lookup.span(3, 3) | {"止点": 2},
            lookup.span(4),
        ]
        d.tape.frames = [
            *select(4),
            *((BATCH, batch(n, 4, again=(1,) if n == 4 else ())) for n in range(1, 5)),
            (MERGE, merged(1, 2)),
            (MERGE, merged(3, 4)),
            (MERGE, final),
        ]
        (result,) = d.reading.run()
        assert result.complete and len(d.tape.calls) == 9
        message = d.tape.calls[-1][1]
        assert LARGE[0] in message and LARGE[3] in message
        assert LARGE[1] not in message and LARGE[2] not in message
        assert "分卷汇总" in message


def test_case_G10_repeat_seam_counts_once_and_restricted_reading_is_local(tmp_path):
    with session(tmp_path) as d:
        two = batch(2, 2)
        two["已读范围"] = [lookup.span(1, 2)]
        final = merged(1, 1, decision="局部")
        final["未读处"] = [lookup.span(2)]
        d.tape.frames = [*select(2), (BATCH, batch(1, 2)), (BATCH, two), (MERGE, final)]
        (result,) = d.reading.run()
        assert result.status == "局部" and not result.complete
        assert result.covered == (Window(1, 0, 2, 7750),)
        assert result.reading.citations[0].quote == LARGE[0]


def test_case_G10_core_gap_withdrawn_even_with_complete_batches(tmp_path):
    with session(tmp_path) as d:
        d.tape.frames = [
            *select(2),
            (BATCH, batch(1, 2)),
            (BATCH, batch(2, 2)),
            (MERGE, merged(1, 2, decision="撤例")),
        ]
        (result,) = d.reading.run()
        assert result.status == "撤例" and not result.complete and result.reading is None
