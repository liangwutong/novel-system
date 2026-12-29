"""G05. Local search values. No quote or permission is an outbound approval."""

import json
import re
from dataclasses import dataclass, field

from novel.core.rights import Action, RightsError, Selection, Use, Window
from novel.core.rights.policy import require
from novel.learning.question.protocol import Example, Permit, render


@dataclass(frozen=True, slots=True)
class Source:
    selection: Selection = field(repr=False)
    genres: tuple[str, ...] = ()

    @classmethod
    def from_prepared(cls, selection, prepared, **kwargs):
        """Bind only catalogue metadata to the independently approved selection."""
        require(
            selection.grant.catalog == prepared.version
            and selection.grant.evidence == prepared.manifest.evidence
            and any(area.covers(selection.bounds) for area in prepared.sections),
            "wrong_edition",
        )
        return cls(selection, prepared.manifest.genres, **kwargs)


@dataclass(frozen=True, slots=True)
class ProjectSource(Source):
    """An explicitly approved search identity for one independently published edition."""

    use: Use = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class Access:
    anonymous: str
    token: str = field(repr=False)
    use: Use
    sources: tuple[Source, ...]
    excludes: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()

    def use_for(self, grant):
        choices = {
            s.use if isinstance(s, ProjectSource) else self.use
            for s in self.sources
            if s.selection.grant == grant
        }
        require(len(choices) == 1, "ambiguous_permit")
        use = next(iter(choices))
        require(
            type(use) is Use
            and use.mode is Action.SEARCH
            and use.receiver is None
            and use.subject == self.use.subject == grant.subject
            and use.purpose == self.use.purpose == grant.purpose
            and use.project == grant.project,
            "wrong_permit",
        )
        return use


def directions(question):
    # Only the explicit positive prefix of the W01-reviewed field counts.
    # Never infer from a proper name, a comparison or the avoidance clause.
    match = re.match(r"^(?:长篇(?:整体|局部)。)?题材〔([^〔〕。\n]+)〕", question.眼前写法)
    if not match:
        return ()
    return tuple(dict.fromkeys(x.strip() for x in match[1].split("、") if x.strip()))


def decode(raw):
    require(type(raw) is bytes, "invalid_question")
    try:
        data = json.loads(raw)
        anonymous = data.pop("匿名请求号")
        budget = data.pop("预算")
        token = Permit(data.pop("用途凭证"), budget["查询"], budget["选读"])
        question = Example(决定="请求范例", **data)
        if (
            token.queries
            and token.reads
            and re.fullmatch("[0-9a-f]{32}", anonymous)
            and raw == render(question, token, anonymous)
        ):
            return question, anonymous, token.token
    except (TypeError, ValueError, AttributeError, KeyError, IndexError, RecursionError):
        pass
    raise RightsError("invalid_question")


def approved(permit, anonymous, token):
    require(
        type(permit) is Access
        and permit.anonymous == anonymous
        and token == permit.token
        and type(permit.use) is Use
        and permit.use.mode is Action.SEARCH
        and permit.use.receiver is None,
        "unapproved_question",
    )


@dataclass(frozen=True, slots=True)
class Step:
    window: Window
    chapter: int
    quote: str = field(repr=False)
    people: tuple[int, ...]
    event: int | None
    skipped: Window | None
    skipped_people: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    route: str
    rank: int
    version: str
    stamp: str
    batch: str
    group: str
    genres: tuple[str, ...]
    target: Window
    hit: Window
    process: int | None
    scenes: tuple[int, ...]
    people: tuple[int, ...]
    events: tuple[int, ...]
    description: str = field(repr=False)
    quote: str = field(repr=False)
    steps: tuple[Step, ...]
    neighbors: tuple[Window, ...]
    gaps: tuple[str, ...]
    paths: tuple[str, ...]
    complete: bool = False

    @property
    def key(self):
        return self.version, self.target

    @property
    def has_event(self):
        return bool(self.events)


@dataclass(frozen=True, slots=True)
class Drop:
    route: str
    version: str
    hit: Window
    reason: str


@dataclass(frozen=True, slots=True)
class Recall:
    identity: str
    question: Example = field(repr=False)
    genres: tuple[str, ...]
    lanes: dict[str, tuple[Candidate, ...]]
    excluded: tuple[Drop, ...]
