"""N02. Read V01 findings in narrative order. Never promote a retelling to fact."""

import pytest

from novel.commit.publish.entities import roles
from novel.memory import transfer
from novel.memory.replay.projection import Event, Party, derive
from tests.test_candidate_extract import statement
from tests.test_transfer import action, page

pytestmark = pytest.mark.offline
NAMES = ("沈禾", "许川", "老吴", "陈叔", "小桥", "余二")
PLAIN = "渡船今夜不开"
FULL = "渡船今夜不开，除非水退"


def speech(no, who, words, heard, origin="本人发言"):
    speaker = NAMES[who - 1]
    names = [NAMES[n - 1] for n in heard]
    intro = "" if origin == "本人发言" else origin + "的话，"
    line = f"第{no}次，{speaker}{intro}向{'、'.join(names) or '众人'}说：“{words}。”"
    return dict(
        statement("言语", line),
        主体=speaker,
        对象="渡船",
        后态="已说出",
        感知者=[dict(原称=NAMES[n - 1], 所见所闻=text) for n, text in heard.items()],
        附项=dict(命题=words, 听者=names, 来源=origin),
    )


def archive(tmp_path, rows, *, days=None, projection=False):
    from novel.memory.knowledge import Trace

    doc = page(tmp_path, transfer, rows, branch=None)
    assert len(doc.changes) == len(rows)
    events = []
    for n, r in enumerate(doc.changes, 1):
        pp = tuple(
            Party(role, name, NAMES.index(name) + 1 if name in NAMES else None, text, path, stance)
            for role, name, text, path, stance in roles(r.item)
        )
        events.append(Event(n, 1, 2, days[n - 1] if days else n, r, pp))
    seed = transfer.Basis("舟", {}, (), (), ())
    p = derive(seed, events)
    return p if projection else Trace(p, {1: doc.version})


def test_case_N02_delivery_is_not_audience_and_cut_never_discards_qualification(tmp_path):
    spoken = speech(1, 1, FULL, {2: PLAIN, 3: FULL})
    spoken["附项"]["听者"].append("陈叔")
    leave = action("许川听到前半句便离开渡口。", "许川", "位置", "离场", "已离开", "离开渡口")
    rest = speech(2, 1, "水已退", {3: "水已退"})
    t = archive(tmp_path, [spoken, leave, rest])
    assert t.received(2, PLAIN).status == "确立命题"
    assert t.received(2, FULL).status == "依据不足"
    assert t.received(4, FULL).status == "依据不足"
    assert t.received(3, FULL).status == "确立命题"
    assert [b.text for b in t.public(2)] == [PLAIN]
    assert [b.text for b in t.public(3)] == [FULL, "水已退"]
    assert [b.text for b in t.public(3, limit=len(PLAIN))] == ["水已退"]
    assert [r.event for r in t.private(FULL)] == [1]
    assert t.fact(FULL).status == "依据不足"


def test_case_N02_same_origin_is_one_source_but_an_altered_proposition_survives(tmp_path):
    rows = [speech(1, 1, FULL, {2: FULL})]
    for who in (2, 3, 4):
        rows.append(speech(who, who, FULL, {who + 1: FULL}, f"转述{NAMES[who - 2]}"))
    rows.append(speech(5, 5, PLAIN, {6: PLAIN}, "转述陈叔"))
    t = archive(tmp_path, rows)
    assert t.bases([1, 2, 3, 4, 5]) == (1,)
    assert t.chain(5) == (5, 4, 3, 2, 1)
    assert t.private(PLAIN)[0].modified
    assert not t.private(FULL)[1].modified
    assert t.received(6, FULL).status == "依据不足"
    assert [b.text for b in t.public(6)] == [PLAIN]
    assert t.fact(PLAIN).status == "依据不足"


def test_case_N02_opinion_is_not_observation_and_facts_have_scope(tmp_path):
    spoken = speech(1, 1, PLAIN, {2: PLAIN})
    opinion = dict(
        statement("知情", "许川不信渡船今夜不开。"),
        主体="许川",
        对象="渡船",
        后态="否认",
        感知者=[],
        附项=dict(命题=PLAIN, 途径="听沈禾说", 态度="否认"),
    )
    yes = action("老吴查实渡船今夜不开。", "老吴", "渡船", "查实", "已确认", PLAIN)
    no = action("陈叔查明并非渡船今夜不开。", "陈叔", "渡船", "查明", "明确否定", PLAIN)
    denial = archive(tmp_path, [spoken, opinion])
    assert denial.fact(PLAIN).status == "依据不足"
    assert denial.received(2, PLAIN).status == "确立命题"
    assert denial.stances(2, PLAIN) == ("否认",)
    t = archive(tmp_path, [spoken, opinion, yes, no], days=[1, 1, 2, 3])
    assert t.fact(PLAIN, day=1).status == "依据不足"
    assert t.fact(PLAIN, day=2).status == "确立命题"
    assert t.fact(PLAIN, day=3).status == "明确否定"
    assert t.stances(2, PLAIN) == ("否认",)
    same = archive(tmp_path, [yes, no], days=[2, 2])
    assert same.fact(PLAIN, day=2).status == "证据相斥"


def test_case_N02_duplicate_claims_without_provable_source_are_not_merged(tmp_path):
    t = archive(
        tmp_path,
        [
            speech(1, 1, FULL, {2: FULL}),
            speech(2, 3, FULL, {2: FULL}),
            speech(3, 2, FULL, {4: FULL}, "转述"),
        ],
    )
    assert t.chain(3) == (3,) and t.private(FULL)[2].possible == (1, 2)
    assert t.bases([3]) == ()
    assert t.fact(FULL).status == "依据不足"


def test_case_N02_perception_text_has_to_be_in_the_witnessed_quote(tmp_path):
    a = speech(1, 1, FULL, {2: "今夜照开", 3: "开"})
    b = speech(2, 1, "今夜开船，明夜也开船", {4: "开船"})
    t = archive(tmp_path, [a, b])
    assert t.public(2) == () and t.public(3) == () and t.public(4) == ()
    assert t.received(3, "开").status == "依据不足"
    assert t.private(FULL)[0].unverified == (2, 3)
    assert t.received(4, "开船").status == "依据不足"


def test_case_N02_retold_statement_is_not_public_confirmation(tmp_path):
    a = speech(1, 1, FULL, {2: PLAIN})
    b = speech(2, 2, FULL, {3: FULL}, "转述沈禾")
    t = archive(tmp_path, [a, b])
    assert t.private(FULL)[-1].modified
    assert t.received(2, FULL).status == "依据不足"
    assert t.received(3, FULL).status == "确立命题"
    assert t.fact(FULL).status == "依据不足"
    assert t.chain(2) == (2, 1)
    assert t.public(2, day=1)[0].text == PLAIN and not t.public(3, day=1)
    assert len(t.disclosures(FULL)) == 2


def test_case_N02_written_delivery_without_reading_does_not_publish_it(tmp_path):
    a = action("沈禾将信送到许川门口。", "沈禾", "信", "送达", "已送达", "送到门口")
    b = dict(
        statement("知情", "许川拆信，读到“渡船今夜不开”，仍然存疑。"),
        主体="许川",
        对象="渡船",
        后态="仍有疑问",
        感知者=[],
        附项=dict(命题=PLAIN, 途径="拆信查阅", 态度="存疑"),
    )
    t = archive(tmp_path, [a, b])
    assert not t.scene(2, "P08", day=1)
    assert [b.text for b in t.scene(2, "P08", day=2)] == [PLAIN]
    assert t.stances(2, PLAIN) == ("存疑",)
    assert t.fact(PLAIN).status == "依据不足"
    assert not t.scene(1, "P08")


def test_case_N02_address_limited_to_hearer_and_occasion(tmp_path):
    row = dict(
        statement("称谓", "沈禾在渡口对许川改口叫许先生。"),
        主体="沈禾",
        对象="许川",
        前态="许川",
        后态="许先生",
        感知者=[dict(原称="许川", 所见所闻="许先生")],
        附项=dict(原称="许川", 新称="许先生", 听者=["许川", "小桥"], 所指="许川", 场合="渡口"),
    )
    t = archive(tmp_path, [row])
    assert [b.text for b in t.scene(2, "P08", occasion="渡口")] == ["许先生"]
    assert not t.scene(5, "P08", occasion="渡口")
    assert not t.scene(2, "P08", occasion="私下")
    assert not t.scene(2, "P08", occasion="渡口", day=0)


def test_case_N02_quoted_rumor_must_not_be_an_objective_fact(tmp_path):
    quote = action("老吴听说查实了渡船今夜不开。", "老吴", "渡船", "查实", "已确认", PLAIN)
    assert archive(tmp_path, [quote]).fact(PLAIN).status == "依据不足"


def test_case_N02_one_new_hearing_changes_only_the_receiver_not_the_reader(tmp_path):
    first = speech(1, 1, FULL, {2: PLAIN, 3: FULL})
    reply = speech(2, 3, FULL, {2: FULL}, "转述沈禾")
    trace = archive(tmp_path, [first, reply])
    assert trace.received(2, FULL, day=1).status == "依据不足"
    assert trace.received(2, FULL, day=2).evidence == (2,)
    assert trace.received(3, FULL, day=1).evidence == (1,)
    assert len(trace.disclosures(FULL)) == 2
    assert trace.bases([1, 2]) == (1,)
    assert trace.public(2, day=2)[-1].text == FULL
    assert trace.fact(FULL).status == "依据不足"


def test_case_N02_an_old_message_must_not_freeze_a_former_title(tmp_path):
    def call(title, place="渡口", *, heard=True):
        return dict(
            statement("称谓", f"沈禾在{place}称许川为{title}。"),
            主体="沈禾",
            对象="许川",
            前态="许川",
            后态=title,
            感知者=[dict(原称="许川", 所见所闻=title)] if heard else [],
            附项=dict(原称="许川", 新称=title, 听者=["许川"], 所指="许川", 场合=place),
        )

    trace = archive(
        tmp_path,
        [
            call("小许"),
            speech(2, 3, "先靠岸", {2: "先靠岸"}),
            speech(3, 3, FULL, {2: FULL}),
            call("许掌柜"),
            call("二哥", "家中"),
            call("许老爷", heard=False),
        ],
        days=[1, 2, 3, 800, 801, 802],
    )
    for role in ("P08", "W04"):
        old = trace.scene(2, role, day=799, occasion="渡口", limit=6)
        assert [b.text for b in old] == ["小许", "先靠岸"]
        now = trace.scene(2, role, day=803, occasion="渡口", limit=6)
        assert [(b.text, b.moment) for b in now] == [("先靠岸", 2), ("许掌柜", 800)]
        assert not trace.scene(2, role, day=803, occasion="渡口", limit=2)
        home = trace.scene(2, role, day=803, occasion="家中", limit=2)
        assert [b.text for b in home] == ["二哥"]


def test_case_N02_short_notice_survives_an_oversize_middle_message(tmp_path):
    text = ["今夜开船", "渡船已经到齐", "今晚停渡"]
    t = archive(tmp_path, [speech(i, 1, x, {2: x}) for i, x in enumerate(text)])
    for role in ("P08", "W04"):
        assert [b.text for b in t.scene(2, role, limit=8)] == [text[0], text[2]]
        assert [b.text for b in t.scene(2, role, limit=8, day=1)] == [text[0]]
        assert not t.scene(3, role)


def test_case_N02_focus_recovers_an_old_promise_and_correction_inside_long_history(tmp_path):
    words = [f"第{i:02}批货，" + "请将鱼篓送回原处，再理好缆绳。" * 6 + "小心。" for i in range(24)]
    words[2] = "我答应去石桥接你妹妹"
    words[6] = "你妹妹要乘渡船来"
    words[12] = "更正，她改走陆路"
    words[-1] = "渡船临时停运，客人请走东门。"
    words[0] += "过浅滩时慢些划。"
    assert sum(map(len, words)) == 2028
    t = archive(tmp_path, [speech(i, 1, x, {2: x}) for i, x in enumerate(words)])
    focus = ("去石桥找妹妹，等渡船",)
    for role in ("P08", "W04"):
        part = t.scene(2, role, focus=focus)
        assert sum(len(b.text) for b in part) <= 2000
        assert part[-1].text == words[-1]
        assert [b.text for b in t.scene(2, role, focus=focus, limit=48)] == [
            words[i] for i in (2, 6, 12, 23)
        ]
        assert words[-1] not in [b.text for b in t.scene(2, role, focus=focus, day=23)]
    planner = [b.text for b in t.planning(person=2, focus=focus)]
    assert all(any(words[i] in x for x in planner) for i in (2, 6, 12, 23))


@pytest.mark.parametrize(
    "words", ["没有开船", "不是开船", "不曾开船", "如果风停，才开船", "只有退潮才可以开船"]
)
def test_case_N02_omitted_qualification_stays_unverified_in_both_projections(tmp_path, words):
    row = speech(1, 1, words, {2: "开船", 3: words})
    p = archive(tmp_path, [row], projection=True)
    assert not p.known(2) and p.unresolved
    assert p.known(3)[0].text == words
    t = archive(tmp_path, [row])
    assert t.public(2) == () and t.private(words)[0].unverified == (2,)
    assert [b.text for b in t.public(3)] == [words]


def test_case_N02_person_specific_partial_hearing_does_not_assert_belief(tmp_path):
    row = speech(1, 1, "没有开船", {2: "开船", 3: "开船"})
    row["引句"][0]["引句"] += "许川只听清最后两个字。"
    t = archive(tmp_path, [row])
    assert [b.text for b in t.public(2)] == ["开船"]
    assert not t.public(3)
    assert not t.stances(2, "开船") and t.fact("开船").status == "依据不足"
    assert any('"仅听片段":[2]' in b.text for b in t.planning())


def test_case_N02_already_truncated_extraction_must_still_check_actual_dialogue(tmp_path):
    row = speech(1, 1, "没有开船", {2: "开船"})
    row["附项"]["命题"] = "开船"
    assert not archive(tmp_path, [row]).public(2)
    assert not archive(tmp_path, [row], projection=True).known(2)


def test_case_N02_no_old_schedule_in_place_of_an_unfittable_correction(tmp_path):
    prior = "渡船照开"
    corrected = "更正，渡船已经取消，请去东门"
    other = "带伞"
    t = archive(
        tmp_path, [speech(i, 1, x, {2: x}) for i, x in enumerate((prior, other, corrected))]
    )
    assert [b.text for b in t.public(2, day=2, limit=6)] == [prior, other]
    assert [b.text for b in t.public(2, day=3, limit=6)] == [other]


def test_case_N02_undated_selection_does_not_spend_budget_on_other_chapters(tmp_path):
    from novel.memory.knowledge import Trace

    events = []
    versions = {}
    for chapter, words in enumerate(("我答应去接人", "听见了"), 1):
        doc = page(
            tmp_path,
            transfer,
            [speech(chapter, 1, words, {2: words})],
            branch=None,
            chapter=chapter,
        )
        versions[chapter] = doc.version
        e = Event(
            chapter, chapter, chapter, None, doc.changes[0], (Party("感知者", "许川", 2, words),)
        )
        events.append(e)
    trace = Trace(derive(transfer.Basis("舟", {}, (), (), ()), events), versions)
    assert [(b.text, b.cutoff) for b in trace.public(2, undated_chapter=2)] == [("听见了", 2)]
    assert not trace.public(2, day=2)


def test_case_N02_undated_shift_filters_before_prioritizing_previous_receipts(tmp_path):
    t = archive(
        tmp_path,
        [speech(1, 1, "我答应守桥", {2: "我答应守桥"}), speech(2, 1, "见过你吗", {2: "见过你吗"})],
        days=(None, None),
    )
    assert [q.text for q in t.public(2, undated_chapter=1)] == ["我答应守桥", "见过你吗"]
    assert [
        q.text for q in t.public(2, undated_chapter=1, since=(1, 2), limit=4, focus="守桥")
    ] == ["见过你吗"]


def test_case_N02_complete_negative_with_punctuation_is_a_valid_receipt(tmp_path):
    words = "没有开船。"
    t = archive(tmp_path, [speech(1, 1, words, {2: words})])
    assert [b.text for b in t.public(2)] == [words]
