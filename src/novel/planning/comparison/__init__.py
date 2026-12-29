"""D09. A frozen plan projection for C08; approval still belongs to the plan transaction."""

from dataclasses import asdict, dataclass, field

from novel.core.material import Domain, Kind, MaterialError, Source, TextVersion, Versions
from novel.core.material.model import check, digest, number
from novel.core.rights.policy import fingerprint
from novel.library.alignment import event_step
from novel.library.checks import Request, Result
from novel.library.evidence import Event, Name
from novel.planning.actions import Action

__all__ = ["Comparison", "Material", "render_action"]


@dataclass(frozen=True, slots=True)
class Material:
    book_id: str
    snapshot: Versions
    scope: str
    version: int
    candidate: str
    text: str = field(repr=False)
    actions: tuple[Action, ...] = field(repr=False)
    commission: tuple[str, ...] = field(repr=False)

    def identity(self):
        return fingerprint(
            [
                self.book_id,
                asdict(self.snapshot),
                self.scope,
                self.version,
                self.candidate,
                self.text,
                [a.model_dump() for a in self.actions],
                self.commission,
            ]
        )


def _premises(a):
    return "或".join("且".join(p.条件 for p in group) for group in a.前提)


def _results(a):
    return "。".join(
        "，".join(filter(None, ("、".join(r.对象), r.动作, r.完成标准, r.场合, "、".join(r.受众))))
        for r in a.预期结果
    )


def render_action(action: Action) -> str:
    """A single physical line per D07 action, in plan order."""
    fields = (
        action.行动.简称,
        "、".join(action.执行者),
        "、".join(action.对象),
        action.行动.描述,
        _premises(action),
        _results(action),
        action.可改范围.可变处,
        action.可改范围.保留边界,
    )
    return "。".join(" ".join(part.splitlines()) for part in fields if part)


def _steps(material, doc, encoder):
    lines = {render_action(a): i for i, a in enumerate(material.actions, 1)}
    seen = [(lines[s], n, s) for n, s in enumerate(material.text.split("\n"), 1) if s in lines]
    check([i for i, _, _ in seen] == list(range(1, len(material.actions) + 1)), "unbound_action")
    people = {}

    def role(names, scene, group, slot):
        # A joint action does not name a sole actor. Unknowns cannot establish continuity.
        key = tuple(sorted(group)) if group and "待证" not in group else (scene, slot)
        person = people.setdefault(key, len(people) + 1)
        names[person] = Name(scene=scene, person=person, original="、".join(group) or "待证")
        return person

    for i, p, line in seen:
        a = material.actions[i - 1]
        names = {}
        actor = role(names, i, a.执行者, "actor")
        named = all(t.startswith(("实体", "拟议人物:", "拟议势力:")) for t in a.对象)
        target = role(names, i, a.对象, "target") if named and a.对象 else None
        event = Event(
            scene=i,
            actor=actor,
            target="、".join(a.对象) or "待证",
            target_name=target,
            choice=a.行动.描述,
            result=_results(a) or None,
            obstacle=_premises(a) or None,
        )
        yield event_step(encoder, event, names, doc.excerpt(p, 0, p, len(line)), action=i)


class Comparison:
    """Use one instance per approval attempt. Only its freshly checked result can be adopted."""

    def __init__(self, store, checks, sources, *, background, receipts=(), names=()):
        self.store = store
        self.checks = checks
        self.sources = sources
        self.background = background
        self.receipts = receipts
        self.names = names
        self._latest = None
        self._verified = None

    def check(self, material: Material) -> Result:
        self._verified = self._latest = None
        m = material
        digest(m.candidate)
        number(m.version, 1)
        check(
            m.book_id == m.snapshot.book_id and m.text.strip() and "\r" not in m.text,
            "invalid_plan",
        )
        identity = m.identity()
        source = Source(Domain.CANDIDATE, m.book_id, m.version, 1, "plan_" + identity)
        data = m.text.encode()
        local = TextVersion.load(
            self.store, *(self.store.put(source, k, data) for k in (Kind.ORIGINAL, Kind.TEXT))
        )
        steps = tuple(_steps(m, local, self.checks.index.encoder))
        # The short index query locates leads. C08 still scans the full text and every action.
        query = " ".join(a.行动.简称 for a in m.actions) or m.scope
        direction, _, context = m.text.partition("\n")
        independent = "未附独立构想" if self.receipts else direction
        req = Request(
            "plan",
            m.candidate,
            m.scope,
            local,
            steps,
            self.background.genre,
            query,
            context.strip() or m.text,
            independent,
            "\n".join(m.commission) or "本范围无指定原句",
            editable=tuple(a.行动.简称 for a in m.actions),
            receipts=self.receipts,
            names=self.names,
        )
        result = self.checks.check(req, self.sources, background=self.background)
        self._latest = (identity, req, result)
        return result

    def confirm(self, material: Material, result: Result) -> bool:
        self._verified = None
        if not self._latest:
            return False
        identity, req, checked = self._latest
        if result is not checked or not checked.passed or identity != material.identity():
            return False
        if req.names != self.names or req.receipts != self.receipts:
            return False
        try:
            TextVersion.load(self.store, req.local.original, req.local.text)
        except MaterialError:
            return False
        if not self.checks.confirm(result, req, self.sources, background=self.background):
            return False
        stamps = {x.stamp for x in result.checked}
        stamps.update(sel.grant.fingerprint for _, sel in result.permits)
        stamps.update(sel.grant.fingerprint for r in req.receipts for sel in r.selections)
        self._verified = (identity, result, stamps)
        return True

    def fence(self, c, material: Material, result: Result) -> bool:
        """The book writer may only inspect its local withdrawal set, never C04 or L07."""
        if not self._verified:
            return False
        identity, verified, stamps = self._verified
        return (
            verified is result
            and material.identity() == identity
            and c.execute("SELECT book_id FROM storage_identity WHERE singleton=1").fetchone()[0]
            == material.book_id
            and not any(
                c.execute(
                    "SELECT 1 FROM revoked_sources WHERE book_id=? AND stamp=?",
                    (material.book_id, stamp),
                ).fetchone()
                for stamp in stamps
            )
        )
