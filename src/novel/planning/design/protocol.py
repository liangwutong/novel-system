"""P05 and P06 use local ordinals. Neither accepts a database task number from a model."""

from dataclasses import asdict, dataclass, field, replace
from typing import Literal

from pydantic import Field

from novel.core.material import RecordRef
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema, StrictModel
from novel.gateway.tools.protocol import Evidence, Text, require
from novel.planning import bounds, joint, scale
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


@dataclass(frozen=True)
class Fact:
    actor: str
    target: str
    matter: str
    moment: str
    audience: str
    kind: Literal["意愿", "授权", "行动", "已发生", "未决"]
    source: str


@dataclass(frozen=True)
class State:
    """The book's own projection for a node; an empty state grants no extra rights."""

    version: str
    facts: tuple[Fact, ...] = field(default=(), repr=False)
    keep: tuple[str, ...] = field(default=(), repr=False)
    impact: str = "普通"
    mutable: bool = False
    resource_bound: bool = False


@dataclass(frozen=True)
class Trial:
    actions: object
    layout: object
    terms: joint.Terms
    inputs: dict = field(default_factory=dict)

    def seal(self):
        from novel.planning.joint.model import stamp

        return stamp(bounds.prepare(self.actions, self.layout, **self.inputs), self.terms)

    def check(self):
        g, layout, t = self.actions, self.layout, self.terms
        result = joint.solve(g, layout, t, **self.inputs)
        prepared = bounds.prepare(g, layout, **self.inputs)
        if result.current(prepared, t) and joint.verify(g, prepared, t, result.witness):
            return result.fingerprint
        return None


class Decision(StrictModel):
    行动: Text
    可改处: list[Text]


class Conditions(StrictModel):
    必要前提: list[Text]
    采用子项: list[int]


class Scope(StrictModel):
    影响范围: list[Text] = Field(min_length=1)
    后果: Text


class Proposal(StrictModel):
    本书依据: list[Evidence]
    拟议决定: Decision
    成立条件: Conditions
    后果与影响范围: Scope
    仍缺什么: list[Text]


class Combined(StrictModel):
    采用的行动: Text
    实际用到的子项: list[int]
    所需前提: list[Text]
    受影响的计划: list[Text] = Field(min_length=1)
    私有理由: Text
    未解事项: list[Text]


def unpack(value):
    if isinstance(value, Proposal):
        return (
            value.拟议决定.行动,
            value.成立条件.采用子项,
            value.成立条件.必要前提,
            value.后果与影响范围.影响范围,
            value.仍缺什么,
        )
    return (
        value.采用的行动,
        value.实际用到的子项,
        value.所需前提,
        value.受影响的计划,
        value.未解事项,
    )


def check(w, value):
    action, used, _, scope, gaps = unpack(value)
    if (action == "待证") != bool(gaps) or not set(scope) <= set(w.data["影响范围"]):
        return False
    if len(used) != len(set(used)) or any(
        i not in w.results or w.results[i]["empty"] for i in used
    ):
        return False
    if isinstance(value, Combined):
        return bool(gaps) or any("拟议决定" in w.results[i]["value"] for i in used)
    if not set(value.拟议决定.可改处) <= set(scope):
        return False
    if w.evidence and not (gaps or value.本书依据):
        return False
    for e in value.本书依据:
        q = w.evidence.get(e.材料编号)
        if not q or not q.quote.find(e.引句) == q.quote.rfind(e.引句) >= 0:
            return False
        offset = q.quote.index(e.引句)
        if e.段号 != q.spans[0].paragraph + q.quote[:offset].count("\n"):
            return False
    return True


def build(w, req, original=None):
    s = w.session
    d = w.data
    ref = RecordRef(s.book, "专项", w.node.task, w.generation)
    key = RoundKey("P05", "merge") if original else RoundKey(w.node.role)
    blocks = []

    def add(name, data):
        blocks.append(Block(name, canonical(data), ref, scope="private"))

    info = dict(父问题=d["上层问题"], 问题=d["问题"], 交付物=d["交付物"], 核验条件=d["核验条件"])
    spec = s.db.read(lambda c: scale.read_spec(c, s.book))
    if spec:
        info["叙事取舍"] = scale.guidance(
            {"form": spec.get("form"), "chapters": spec.get("chapters")},
            stage="学习" if original else "专项",
        )
    prior = [
        dict(子项号=i, 版本=a["generation"], 岗位=a["role"], 选用项=a["optional"], 结果=a["value"])
        for i, a in w.results.items()
    ]
    state = dict(时点=s.view.day, 截止章=s.view.cutoff)
    if d.get("卡号", "普通") == "普通":
        state["已核条件"] = [asdict(f) for f in w.state.facts]
    if key.card == "P05":
        model = Proposal
        add("父问题", info)
        add("修改范围", d["影响范围"])
        add(
            "本书依据",
            dict(
                **state, 保留=w.state.keep, 可引材料=list(w.evidence), 本书初拟=s.brief.independent
            ),
        )
        if d.get("卡号", "普通") != "普通":
            require(w.state.facts, "missing_specialty_facts")
            (slot,) = load_registry().rounds[RoundKey(d["卡号"])].required
            add(slot, [asdict(f) for f in w.state.facts])
        add("前置结果", prior)
        add(
            "交付要求",
            dict(
                核验=s.brief.acceptance,
                引用="用材料编号、段号和逐字引句。只列实际依赖的子项号，待证给出缺项。",
            ),
        )
        if original:
            blocks.append(
                Block(
                    "本案",
                    canonical(original.model_dump()),
                    RecordRef(s.book, "本案", w.node.task, w.generation),
                    scope="proposal",
                )
            )
        for name, q in w.evidence.items():
            add("本书依据", dict(材料编号=name, 首段=q.spans[0].paragraph))
            blocks.append(Block("本书依据", q.quote, q))
    else:
        model = Combined
        add("问题", info)
        add("边界", dict(**state, 允许修改=d["影响范围"]))
        add("子项版本与结果", prior)
        add(
            "待证处",
            [dict(子项号=i, 缺项=r["missing"]) for i, r in w.results.items() if r["empty"]],
        )
        add("保留项", dict(保留=w.state.keep, 上层核验=s.brief.acceptance))
    profile = s.owner.profiles.get(key)
    route = s.gateway.route_for(key, profile)
    receiver = replace(s.owner.inquiry.receiver, role=key.card, provider=route.provider)
    card = d.get("卡号", "普通")
    return Job(
        req,
        ReplySchema(key, model, route=route),
        tuple(blocks),
        receiver,
        "planning",
        s.view.address or "规划视角",
        s.view.cutoff,
        s.view.day or 0,
        chapter=s.chapter or 0,
        addons=() if card == "普通" else (card,),
        profile=profile,
    )
