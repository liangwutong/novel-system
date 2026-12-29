"""Read-only production registry. No Word or network dependency."""

import hashlib
import json
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from novel.core.material import Request

from .catalog import RegistryError, Round, RoundKey, check_catalog, require
from .routes import Route, allows, archived, current_plan, plan_identity

# Development plan §3.2. Only explicitly paired trial calls use the amended protocol.
_TRIAL = RoundKey("P07", "trial", 2)
_PAIR = RoundKey("P02", "pair", 2)
# Same instruction revision and evidence contract. A different physical output mode.
EXTENDED_EXTRACT = RoundKey("I01", "extended", 2)
OPENING_REVIEW = RoundKey("I03", "projection", 2)
_TRIAL_CHANGES = (
    "试写另交共同停点和“两案可变处”，分别交本轮指定的两支。以本次完整章计划为共同基案。行动、结果和场次顺序、数量及对应关系不变时，模式选“同位替换”，按原表与原序交完整替换项。整支不变交空替换列表。场次项须含完整的执笔待决项。",
    "其他情况选“整表重建”。按本支实际次序交完整的必要行动、可选行动和场次，列出结果，交来源映射和引用表。新增列空来源，删除列空去向，拆并列清各端。每个前提、结果、材料、场次和问题关联都要能在本支或共同依据中找到。不要给待决问题编号。保持共同起点、必要结果、视角、披露边界及试写范围。无法兼容时按任务约定报告受阻处。",
)

APPROVED = "cd81aaa7bea2e8119ae231461dfc6cce842e01f5345c54b8547fc7abb2cc9298"


@dataclass(frozen=True, slots=True)
class Card:
    code: str
    title: str
    section: str
    paragraphs: tuple[str, ...] = field(repr=False)
    digest: str
    targets: Mapping[str, str]

    @property
    def text(self) -> str:
        return "\n".join(self.paragraphs)


@dataclass(frozen=True, slots=True)
class ConditionTable:
    columns: tuple[str, ...]
    items: tuple[str, ...]
    digest: str


@dataclass(frozen=True, slots=True)
class Template:
    """Selected static parts, not a complete request or an authorization."""

    key: RoundKey
    parts: tuple[str, ...]
    route: Route
    system: str = field(repr=False)
    task_question: str = field(repr=False)
    object_clause: str = field(repr=False)
    focus: str | None = None

    @property
    def digest(self) -> str:
        payload = json.dumps(
            asdict(self), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Registry:
    cards: Mapping[str, Card]
    rounds: Mapping[RoundKey, Round]
    tables: Mapping[str, ConditionTable]
    questions: Mapping[str, str]
    tools: Mapping[str, str]
    _special: Mapping[str, str] = field(repr=False)
    _object_clause: str = field(repr=False)

    def _main(self, key: RoundKey) -> Round:
        require(type(key) is RoundKey and key in self.rounds, "unknown_round")
        spec = self.rounds[key]
        require(spec.route is not None, "not_independent_or_reserved")
        return spec

    def require_dispatch(self, key: RoundKey) -> None:
        require(self._main(key).enabled, "unwired_round")

    def for_request(self, request: Request, key: RoundKey, **options) -> Template:
        require(
            type(request) is Request
            and type(key) is RoundKey
            and request.expected.instruction
            == (1 if key in (_TRIAL, _PAIR, EXTENDED_EXTRACT, OPENING_REVIEW) else key.revision),
            "instruction_revision",
        )
        return self.resolve(key, **options)

    def resolve(
        self,
        key: RoundKey,
        *,
        route: Route | None = None,
        addons: tuple[str, ...] = (),
        external: bool = False,
        focus: str | None = None,
    ) -> Template:
        spec = self._main(key)
        if route is not None:
            require(allows(key, route), "invalid_route")
            spec = replace(spec, route=route)
        require(
            type(addons) is tuple
            and (
                not addons
                or (
                    key.card == "P05"
                    and len(addons) == 1
                    and type(addons[0]) is str
                    and addons[0].startswith("S")
                    and addons[0] in self.cards
                )
            ),
            "invalid_specialty",
        )
        require(
            type(external) is bool
            and (spec.external == "allowed" or (spec.external == "required") == external),
            "invalid_reading_mode",
        )
        question = ""
        if key.card == "L06" and key.mode in self._special:
            require(focus is None, "mutually_exclusive_question")
            question = self._special[key.mode]
        elif focus is not None:
            require(
                key.card in ("L02", "L06") and type(focus) is str and focus in self.questions,
                "invalid_reading_question",
            )
            question = self.questions[focus]
        prefix = "B02" if spec.kind == "text" else "B01"
        parts = (prefix, key.card, *addons) + (("L08",) if external else ())
        selected = []
        for code in parts:
            lines = self.cards[code].paragraphs
            if code == "I03" and key == OPENING_REVIEW:
                lines = (
                    "对照原委托和独读记录，逐项交开篇登记的完整字段及简要依据。候选号绑定原句，保留范围与待补原句。只核事实、角色、时间与知情，不代做规划。",
                )
            if code == "P07" and key == _TRIAL:
                before, marker, _ = lines[1].partition("试写另交")
                require(marker, "missing_trial_anchor")
                lines = (lines[0], before + _TRIAL_CHANGES[0], _TRIAL_CHANGES[1], lines[-1])
            elif code == "P07" and key.mode != "compare":
                lines = lines[:2] + lines[3:]
            selected.extend(lines)
        clause = self._object_clause if spec.route.format == "json_object" else ""
        return Template(key, parts, spec.route, "\n".join(selected), question, clause, focus)

    def format_retry(self, original: Template, *, reason: str) -> Template:
        """T03 may request a single repair after checking the complete reply and rights."""
        require(type(original) is Template and reason == "structure", "not_a_format_error")
        require(original.route.format != "text" and "B04" not in original.parts, "not_repairable")
        expected = self.resolve(
            original.key,
            addons=tuple(k for k in original.parts if k.startswith("S")),
            external="L08" in original.parts,
            focus=original.focus,
            route=original.route,
        )
        require(original == expected, "template_changed")
        return replace(
            original,
            parts=(*original.parts, "B04"),
            system=original.system + "\n" + self.cards["B04"].text,
        )


def decode(data: bytes) -> Registry:
    # Only a byte-for-byte reviewed export can enter this decoder. User supplied
    # digests, alternate paths and environment overrides are deliberately absent.
    expected = (
        "611f16e6a6f3ab6e67187735e21abf2974e068ff5f57c1c7b50236ecded6f8bb"
        if archived()
        else "ea1a9c4e059c1886fd228ddc9e2fcc0d34f28dbe5a17c4815bc3e1ca5f63c999"
        if current_plan() == "gemini"
        else APPROVED
    )
    require(type(data) is bytes and hashlib.sha256(data).hexdigest() == expected, "manifest_digest")
    return _decoded(data, plan_identity())


@lru_cache(maxsize=4)
def _decoded(data: bytes, identity: tuple[str, str | None]) -> Registry:
    # Only immutable registry values are shared. Always re-read and authenticate
    # the export first, and never reuse the archived plan for a current book.
    source = json.loads(data.decode("utf-8"))
    raw = source["cards"]
    cards = {}
    for item in raw:
        card = Card(
            **{
                **item,
                "paragraphs": tuple(item["paragraphs"]),
                "targets": MappingProxyType(item["targets"]),
            }
        )
        require(
            card.code not in cards
            and hashlib.sha256(card.text.encode()).hexdigest() == card.digest,
            "card_mismatch",
        )
        cards[card.code] = card
    require(bool(cards) and source["schema"] == 2, "manifest_schema")
    require(
        len(cards["P07"].paragraphs) == 4 and cards["P07"].paragraphs[2].startswith("仅比较初拟"),
        "comparison_boundary",
    )
    tables = {
        key: ConditionTable(tuple(meta["columns"]), tuple(meta["items"]), meta["digest"])
        for key, meta in source["tables"].items()
    }
    specs = check_catalog(cards, tables)
    require(
        all(name in source["tools"] for spec in specs.values() for name in spec.actions),
        "missing_action",
    )
    return Registry(
        MappingProxyType(cards),
        MappingProxyType(specs),
        MappingProxyType(tables),
        MappingProxyType(source["questions"]),
        MappingProxyType(source["tools"]),
        MappingProxyType({key: source[key] for key in ("stop", "contrast")}),
        source["object_clause"],
    )


def load_registry(key: RoundKey | None = None) -> Registry:
    folder = Path(sys.prefix).resolve().parent / "prompts"
    path = folder / ("cards.gemini.json" if current_plan() == "gemini" else "cards.v1.json")
    if archived():
        folder = folder.parent / "tests" / "fixtures"
        path = folder / "archived-prompts.json"
    try:
        require(
            not folder.is_symlink() and not path.is_symlink() and path.is_file(), "missing_manifest"
        )
        data = path.read_bytes()
    except OSError:
        raise RegistryError("manifest_unreadable") from None
    registry = decode(data)
    if key == OPENING_REVIEW and current_plan() == "deepseek" and not archived():
        spec = replace(
            registry.rounds[RoundKey("I03", "compare")], key=key, returns="按候选号核对开篇登记"
        )
        return replace(registry, rounds=MappingProxyType(dict(registry.rounds) | {key: spec}))
    if key == EXTENDED_EXTRACT and current_plan() == "deepseek" and not archived():
        base = registry.rounds[RoundKey("I01")]
        route = replace(base.route, reasoning="off", window=65536, max_output=32768)
        extended = replace(base, key=key, route=route)
        return replace(registry, rounds=MappingProxyType(dict(registry.rounds) | {key: extended}))
    if key == _PAIR:
        review = replace(
            registry.rounds[RoundKey("P02", "chapter")],
            key=key,
            returns="按分支号各交一份核验",
            failure="整对退回",
            protocol="J06",
            consumer="J06",
        )
        return replace(registry, rounds=MappingProxyType(dict(registry.rounds) | {key: review}))
    if key != _TRIAL:
        return registry
    # Keep v1 replay immutable. An explicit trial resolves against the same book's instruction set.
    ordinary = registry.rounds[RoundKey("P07")]
    trial = replace(
        ordinary,
        key=key,
        required=ordinary.required + ("共同清单", "试写要求"),
        returns="完整章计划、共同停点及两案可变处或受阻引证",
        failure="整对退回",
        protocol="J05",
        consumer="J05",
    )
    return replace(registry, rounds=MappingProxyType(dict(registry.rounds) | {key: trial}))
