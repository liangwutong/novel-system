"""G12. Signed learning results, separate book authorization and the approved T12 replay."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Action, Receiver, RightsError, Rule, Window
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema, StrictModel
from novel.library.read import Ref
from novel.planning.book import Proposal as Book
from novel.planning.chapter import Proposal as Chapter
from novel.planning.volume import Proposal as Volume
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, Budget
from tests import test_library_reading as read
from tests import test_library_selection as case
from tests.test_gateway_approval import GRANT, claim
from tests.test_writing_receive import api, approve, setup  # noqa: F401

pytestmark = pytest.mark.offline
ROLE = Receiver("W01", "deepseek", "cn", 0, False, False)
KEYS = [
    RoundKey("P01", "alternate"),
    RoundKey("P03", "alternate"),
    RoundKey("P05", "merge"),
    RoundKey("P07", "merge"),
    RoundKey("W04"),
]


class Design(StrictModel):
    行动: str


def job_for(key):
    reg = load_registry()
    receiver = Receiver(key.card, reg.rounds[key].route.provider, "cn", 0, False, False)
    scene = key.card == "W04"
    addons = ("S02",) if key.card == "P05" else ()
    slots = reg.rounds[key].required
    if addons:
        slots += reg.rounds[RoundKey("S02")].required
    if scene:
        slots += ("本书原段",)
    schema = ReplySchema(
        key, {"P01": Book, "P03": Volume, "P05": Design, "P07": Chapter}.get(key.card)
    )
    req = Request(
        "本书", "run", 21, "compose", Versions("本书", "v", 1, 1, 1, 1, 1, 1, 1), {}, branch="one"
    )
    original = None if scene else RecordRef("本书", "初拟", 3, 1)
    blocks = tuple(
        Block(
            slot,
            f"本书材料{slot}。",
            original if slot == "本案" else RecordRef("本书", "依据", n, 1),
            "proposal" if slot == "本案" else "visible",
        )
        for n, slot in enumerate(slots, 1)
    )
    return Job(
        req,
        schema,
        blocks,
        receiver,
        "writer" if scene else "planning",
        "沈禾",
        1,
        0,
        reviewer=ROLE,
        stream=scene,
        addons=addons,
    ), original


@contextmanager
def scene(tmp_path, key, *, two=False, expanded=False, skipped=False, continuous=False):
    from novel.learning.compose import Composer, Offer, Target, receipts
    from novel.library.reading import Reading

    with case.session(tmp_path, two=two) as d:
        chosen = case.used()
        chosen["选段"][0]["点读问题"] = "结尾还是让角色替别人把债还了吗？"
        if two:
            chosen["原段依据"].append(case.mark(2, 1, case.OTHER))
            chosen["选段"].append(case.choice(2))
            chosen["对读"] = [case.pair(1, "归还"), case.pair(2, "等待")]
        d.tape.frames = [(case.GATHER, case.STOP), (case.SELECT, chosen)]
        display = None
        if expanded:
            chosen["选段"][0]["连读范围"] = [case.span(1, 2)]
            expand = dict(决定="扩读原作", 候选号=1, 范围=[case.span(2)], 所缺="后续回应")
            d.tape.frames.insert(0, (case.GATHER, expand))
        if skipped or continuous:
            old = next(iter(d.display.values()))
            grant = replace(
                old,
                name="连读",
                rules=tuple(
                    Rule(r.action, r.bounds, read.WHO if r.receiver else None) for r in old.rules
                ),
            )
            d.ledger.issue(grant)

            def display(*_, g=grant):
                return g

            if continuous:
                scenes = [case.span(1, 3)]
                batch = read.batch(1, 1)
                batch.update(已读范围=scenes, 连读原段=scenes)
                d.tape.frames.extend([(read.BATCH, batch), (read.MERGE, read.merged(1, 3))])
            else:
                scenes = [case.span(1), case.span(3)]
                merged = read.merged(1, 3)
                merged["重读范围"] = scenes
                d.tape.frames.extend(
                    [
                        (read.BATCH, read.batch(1, 3, stop="3:0")),
                        (read.BATCH, read.batch(3, 3)),
                        (read.MERGE, merged),
                    ]
                )
            chosen["选段"][0]["连读范围"] = scenes
        ready = Reading(d.selector.gateway, d.selector, read.WHO, display).run()
        small = {ready[0].part.ref: Window(1, 0, 1, len(case.TEXT[0]))} if expanded else None
        links = receipts(ready, compact=small)
        job, original = job_for(key)
        reader = replace(d.selector.reader, project=job.request.book_id)
        offers = []
        for link in links:
            grant = d.display[link.ref.version]
            rules = tuple(
                Rule(act, grant.rules[0].bounds, who)
                for act, who in (
                    (Action.READ, None),
                    (Action.DISPLAY, job.receiver),
                    (Action.SEND, job.receiver),
                    (Action.JOINT, ROLE),
                    (Action.SEND, ROLE),
                )
            )
            approved = replace(
                grant,
                name="读例" + str(link.ref.number),
                project=reader.project,
                purpose=job.purpose,
                rules=rules,
            )
            d.ledger.issue(approved)
            offers.append(Offer(link.ref, approved))
        data = SimpleNamespace(
            target=Target(
                job,
                d.identity,
                tuple(offers),
                original=original,
                prohibited=("金乌镇", "弃案的结尾"),
                focus="停顿" if key.card == "W04" else "",
            ),
            records=links,
            ledger=d.ledger,
            seen=[],
        )

        def learned(identity):
            assert identity == d.identity
            data.seen.append(identity)
            return data.records

        data.composer = Composer(
            Authority(lambda *_: GRANT, reader), resolve=lambda *_: data.target, learned=learned
        )
        data.prepare = lambda **kw: data.composer.prepare(job.request, key, **kw)
        data.outcomes = ready
        data.selection = d.selector.run
        data.catalog = lambda: (
            d.reads.resolve(
                d.identity,
                links[0].ref.version,
                d.reads.permit.sources[0].selection.grant.fingerprint,
            ).catalog
        )
        yield data


@pytest.mark.parametrize("key", KEYS)
def test_case_G12_exact_recipient_and_story_context(tmp_path, key):
    with scene(tmp_path, key, two=key.card != "W04") as d:
        result = d.prepare()
        job = d.target.job
        packet = result.compiled
        assert result.job.schema is job.schema and packet.output_format == job.schema.output_format
        assert packet.template.parts[-1] == "L08" and not packet.tools
        assert packet.template.parts[:-1] == (
            "B02" if key.card == "W04" else "B01",
            key.card,
            *job.addons,
        )
        assert packet.reading.use.mode is Action.EXAMPLE and packet.reading.use.reviewer == ROLE
        assert (
            result.original == d.target.original
            and result.links == d.records
            and result.identity == d.target.identity
        )
        names = [b.slot for b in packet.manifest]
        left, right = {
            "W04": ("现场", "本书原段"),
            "P01": ("问题", "开场"),
            "P03": ("问题", "开篇或交接"),
            "P05": ("本案", "本书依据"),
            "P07": ("本案", "前情"),
        }[key.card]
        assert names.index(left) < names.index("外部范例") < names.index(right)
        assert case.TEXT[0] in packet.user and all(
            s not in packet.user
            for s in (
                "结尾还是",
                "动作先于请求",
                "不得借用物件",
                "全程摘要",
                case.TEXT[1],
                case.BOOK,
            )
        )
        if key.card == "W04":
            assert names.count("外部范例") == 1 and names[-1] == "接缝"
            assert names.index("阅读问题") < names.index("外部范例")
        else:
            assert "阅读问题" not in names and names.count("外部范例") == 2
            assert "原作1" in packet.user and "原作2" in packet.user and case.OTHER in packet.user
        assert d.composer.recheck(result).fingerprint == result.fingerprint


@pytest.mark.parametrize(
    "invalid", ["foreign", "proposal", "discarded", "unsent", "role", "prior", "source"]
)
def test_case_G12_refuse_leaked_local_records_and_mixed_destinations(tmp_path, invalid):
    key = KEYS[2] if invalid == "prior" else KEYS[0]
    with scene(tmp_path, key) as d:
        target = d.target
        job = target.job
        block = job.blocks[0]
        if invalid == "foreign":
            block = replace(block, text="一行人抵达金 乌 镇。")
        if invalid == "discarded":
            block = replace(block, source=RecordRef("本书", "弃案", 91, 1))
        if invalid == "proposal":
            block = replace(block, scope="proposal", text="本题最初的想法。")
        if invalid == "unsent":
            block = replace(block, source=target.original)
        if invalid == "role":
            job = replace(job, purpose="writer")
        if invalid == "prior":
            target = replace(target, original=RecordRef("本书", "初拟", 99, 1))
        if invalid == "source":
            d.records = (replace(d.records[0], ref=replace(d.records[0].ref, request="b" * 64)),)
        d.target = replace(target, job=replace(job, blocks=(block, *job.blocks[1:])))
        with pytest.raises(RightsError):
            d.prepare()


def test_case_G12_unavailable_or_withdrawn_example_never_keeps_old_approval(tmp_path):
    with scene(tmp_path, KEYS[-1]) as d:
        live = d.prepare()
        d.ledger.revoke(d.target.offers[0].grant)
        with pytest.raises(RightsError):
            d.composer.recheck(live)
        clean = d.prepare(withdraw=True)
        assert clean.job.external is None and not clean.links and clean.compiled.reading is None
        assert clean.compiled.template.parts == ("B02", "W04")
        assert "阅读问题" not in clean.compiled.user and "外部范例" not in clean.compiled.user
        with pytest.raises(RightsError):
            d.prepare(withdraw=True, approved=live.fingerprint)


def test_case_G12_compulsory_alternate_stops_without_original(tmp_path):
    from novel.learning.compose import KeepOriginal

    with scene(tmp_path, KEYS[0]) as d:
        with pytest.raises(KeepOriginal):
            d.prepare(withdraw=True)
        assert not d.seen


def test_case_G12_whole_short_unit_before_no_example(tmp_path, monkeypatch):

    long = "甲" * 1300 + "。"
    monkeypatch.setattr(case, "TEXT", (case.TEXT[0], long, "后文。"))
    with scene(tmp_path, KEYS[-1], expanded=True) as d:
        unit = d.records[0].compact
        assert d.records[0].windows == (Window(1, 0, 2, len(long)),)
        plain = d.prepare(withdraw=True)
        one = d.prepare()
        assert long in one.compiled.user
        job = d.target.job
        limit = plain.compiled.usage.input_tokens + 19000
        d.target = replace(d.target, job=replace(job, budget=Budget(effective_limit=limit + 1000)))
        compact = d.prepare()
        assert compact.compiled.reading.selections[0].bounds == unit
        assert long not in compact.compiled.user and case.TEXT[0] in compact.compiled.user
        d.target = replace(d.target, job=replace(job, budget=Budget(effective_limit=limit)))
        none = d.prepare()
        assert (
            none.compiled.user == plain.compiled.user
            and not none.links
            and none.job.external is None
        )


def test_case_G12_real_l06_positions_mark_skipped_middle(tmp_path):
    with scene(tmp_path, KEYS[0], skipped=True) as d:
        package = d.prepare()
        text = package.compiled.user
        assert text.index(case.TEXT[0]) < text.index("中间有跳读") < text.index(case.TEXT[2])
        assert case.TEXT[1] not in text
        assert [s.bounds for s in package.compiled.reading.selections] == list(
            package.links[0].windows
        )


def test_case_G12_passes_actual_t12_frozen_draft_and_w01(request):
    from novel.learning.compose import Composer, Link, Offer, Target

    gateway, prepare, replay, ext = request.getfixturevalue("setup")("example")
    draft = prepare()
    grant = ext.selections[0].grant
    ref = Ref("a" * 64, 1, grant.catalog)
    target = Target(draft.job, ref.request, (Offer(ref, grant),), focus="停顿")
    receipt = Link(ref, "b" * 64, "c" * 64, (ext.selections[0].bounds,), True, None)
    compose = Composer(gateway.authority, resolve=lambda *_: target, learned=lambda _: (receipt,))
    package = compose.prepare(draft.job.request, draft.job.schema.key)
    real = prepare(external=package.job.external)
    assert real.job.schema.key == package.job.schema.key
    package.verify(gateway.prepare(real.job))
    lease = claim(gateway, 2)
    with pytest.raises(PermissionError, match="missing_approval"):
        real.submit(gateway, lease)
    assert not replay.receipts()
    approve(gateway, real)
    receipt = real.submit(gateway, lease)
    assert real.read_trial(gateway, receipt)
    replay.finish()
