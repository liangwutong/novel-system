"""H11. Lock the origins, dispatch real P05 jobs and vary one side of an encounter."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.memory import voice
from tests.test_continuity import second_lock
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source
from tests.test_voice import meeting

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.parametrize(
    "card,slot,wrong",
    [
        ("S01", "处境与经历", False),
        ("S02", "双向经历与称谓", False),
        ("S02", "双向经历与称谓", True),
    ],
)
def test_case_H11_only_approved_sources_to_p05(ordinary_case, approved, card, slot, wrong):
    from novel.gateway.dispatch import DispatchError
    from novel.memory import inquiry, search
    from novel.planning import relations as api
    from novel.planning.design import Design
    from novel.planning.split import Brief, Splitter
    from novel.workflow import graph
    from tests.integration.learning.replay import Script
    from tests.test_design import choice
    from tests.test_memory_inquiry import WHO
    from tests.test_planning_split import apply, design

    gate, req = ordinary_case
    first = Publisher(gate).submit(req)
    snap = second_lock(gate, req, first, True, "原件").actual
    cfg, svc, store, _ = approved[1]
    parent = 22001
    db = svc.db
    db.write(
        lambda c: graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(parent, "plan", snap.snapshot_id, "续场", "P07", chapter=3),),
        )
    )

    def allow(c, row):
        return search.View(snap, row["task_id"], row["acceptance"], 2, None)

    catalog = search.Search(db, store, allow)
    script = Script(cfg, svc)
    gw = script.gateway()
    engine = Splitter(gw, inquiry.Inquiry(gw, catalog, WHO))
    scene = voice.Scene(1, 3, 3, "渡口", "旧交")
    spec = api.Question(card, scene)
    known = api.topic(catalog, parent, spec, "谁愿在渡口等船")
    aliases = {h.position: f"M{i}" for i, h in enumerate(known.known, 1)}
    spoken = aliases[(2, 1)]
    brief = Brief(
        "等船", "谁愿留在渡口", "选择等船的人", "不得改写交付", ("渡口", "码头"), topic=known
    )
    keys = list(aliases.values())
    item = dict(design(1), 卡号=card, 输入=keys)
    script.expect("B03", "P07", dict(apply(), 前提=keys))
    script.expect("P04", "main", dict(决定="直接设计", 理由="仅本次会面", 设计项=item))
    (node,) = engine.run(parent, "等船", brief).nodes
    q = replace(spec, goals=(api.Goal(1, spoken, "等船", "耽误回程", "许川留下"),))
    reader = api.Materials(catalog, parent, brief, {1: q})
    design_job = Design(engine, parent, "等船", brief, read=reader.read)
    with pytest.raises(ValueError, match="wrong_materials"):
        db.read(lambda c: replace(reader, brief=replace(brief, topic=None)).read(c, node))
    with pytest.raises(ValueError, match="wrong_specialty"):
        db.read(
            lambda c: replace(
                reader, questions={1: replace(q, card="S02" if card == "S01" else "S01")}
            ).read(c, node)
        )
    original = catalog.authority
    catalog.authority = lambda c, row: replace(original(c, row), role="P08")
    with pytest.raises(ValueError, match="private_scope"):
        db.read(lambda c: reader.read(c, node))
    catalog.authority = original
    reply = choice()
    reply["本书依据"] = [dict(材料编号=spoken, 段号=1, 引句="许先生")]
    reply["拟议决定"]["行动"] = "沈禾拟在渡口等许川"
    if wrong:
        reply["本书依据"][0]["引句"] = "许川早就答允等船"
    script.expect("P05", "main", reply, slot, "许先生", "耽误回程", "已接收")
    if wrong:
        with pytest.raises(DispatchError, match="schema_error"):
            design_job.execute(node.task)
        assert (
            not script.queue
            and db.read(lambda c: graph.current(c, svc.book, parent)["state"]) == "waiting"
        )
        catalog.close()
        return
    design_job.execute(node.task)
    picked = design_job.result()
    assert picked.action == "沈禾拟在渡口等许川" and not script.queue
    assert db.read(lambda c: design_job.fence(c, picked))
    assert db.read(lambda c: graph.head(c, svc.book)) == snap
    altered = replace(reader, questions={1: spec})
    with pytest.raises(ValueError, match="expired_design"):
        Design(engine, parent, "等船", brief, read=altered.read).result()
    catalog.close()


def test_case_H11_sides_observation_speech_and_private_cost(tmp_path):
    from novel.planning import relations as api

    q = api.Question("S02", voice.Scene(1, 3, 3, "家宴"))

    def read(note):
        index, _ = meeting(tmp_path, private=note)
        material = {f"M{i}": r for i, r in enumerate(index.chain.projection.reader, 1)}
        return api.project(index, q, material), material

    (a, old), (b, new) = read("改走陆路"), read("决定走水路")

    def side(state, n):
        return tuple(f for f in state.facts if f.actor == f"实体{n}")

    assert side(a, 1) and side(a, 1) == side(b, 1)

    # P05 receives the classified records and the exact M-numbered passages separately.
    def evidence(state, n, materials):
        return tuple((f, materials[f.source].quote) for f in side(state, n))

    assert evidence(a, 1, old) == evidence(b, 1, new)
    assert evidence(a, 3, old) != evidence(b, 3, new) and a.version != b.version
    assert all(f.source not in ("M8", "M9", "M10", "M11") for f in side(a, 1))
    assert not any(f.source == "M12" for f in side(a, 3))
    assert any(f.source == "M6" and "称谓" in f.matter for f in side(a, 1))
    assert any(f.source == "M9" and "存疑" in f.matter and "转述" in f.matter for f in side(a, 3))
    assert any(f.source == "M8" and "未证传达" in f.audience for f in side(a, 3))
    assert any(f.source == "M7" and "清点行李" in f.matter for f in side(a, 3))
    assert not any(f.source == "M4" and f.kind == "授权" for f in a.facts)
    assert all(f.source not in ("M10", "M11") for f in a.facts)


def test_case_H11_two_answers_and_counter_are_both_conditional(tmp_path):
    from novel.commit.publish.entities import roles
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party, derive
    from novel.planning import relations as api
    from tests.test_candidate_extract import statement
    from tests.test_transfer import page

    index, _ = meeting(tmp_path)
    texts = ("家中沈禾答许川：“我同意。”", "会上沈禾答阿岑：“我不同意。”")
    replies = [
        dict(
            statement("言语", t),
            对象=person,
            感知者=[],
            附项=dict(命题="渡船", 听者=[person], 来源="当面"),
        )
        for t, person in zip(texts, ("许川", "阿岑"), strict=True)
    ]
    doc = page(tmp_path, transfer, replies, branch=None)
    ids = {"许川": 3, "沈禾": 1, "阿岑": 5}
    events = []
    for i, row in enumerate(doc.changes, 1):
        parties = tuple(Party(r, n, ids.get(n), *rest) for r, n, *rest in roles(row.item))
        events.append(Event(i, 1, 2, 1, row, parties))
    projection = derive(transfer.Basis("舟", {}, (), (), ()), events, day=1)
    index = voice.Index(index.snapshot, replace(index.chain, projection=projection), {})
    q = api.Question("S01", voice.Scene(1, 3, 3, "家中"))
    args = {"M1": doc.changes[0].source, "M2": doc.changes[1].source}
    state = api.project(index, q, args, counters={(1, 2)})
    assert {f.source for f in state.facts} == args.keys()
    assert all(f.kind == "未决" and "自述" in f.matter for f in state.facts)
    assert any("反例" in f.matter and f.source == "M2" for f in state.facts)
    with pytest.raises(ValueError, match="missing_counter"):
        api.project(index, q, {"M1": args["M1"]}, counters={(1, 2)})
    with pytest.raises(ValueError, match="missing_relation_evidence"):
        api.project(None, q, {})
    with pytest.raises(ValueError, match="unsupported_goal"):
        api.project(index, replace(q, goals=(api.Goal(3, "M2", "回家"),)), args)


def test_case_H11_no_double_or_writer_specialty():
    from novel.prompts import RoundKey, load_registry

    for key, cards in [(RoundKey("P05"), ("S01", "S02")), (RoundKey("W04"), ("S02",))]:
        with pytest.raises(ValueError, match="invalid_specialty"):
            load_registry().resolve(key, addons=cards)
