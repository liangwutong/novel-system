"""Real G04 SEARCH releases alongside independently scoped MC comparison releases."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import pytest

from novel.core.rights import Action, RightsError, Rule, Selection, Use, Window
from novel.library.evidence import (
    Description,
    Link,
    Member,
    Process,
    Quote,
    Record,
    Scene,
)
from novel.library.processes import Result
from novel.library.publish import Publication, Recipe
from novel.library.retrieve import Access, Retriever, Source
from novel.library.scenes.evidence import Group
from novel.library.verify.protocol import Audit
from ops.encoder import Reranker
from ops.learning_path import publish, retriever
from ops.library import database, sandbox
from tests.test_library_checks import SCENES, _event, sample_checks
from tests.test_library_rights import NOW, sample


class Observed(Retriever):
    def search(self, raw):
        self.recall = super().search(raw)
        return self.recall


def span(lines, lo, hi=None):
    return Window(lo, 0, hi or lo, len(lines[(hi or lo) - 1]))


def annotated(source, grant, lines, i):
    # Evidence ground truth is supplied with C01, not retrieved from the live index.
    version = source.ref.version

    def record(n, item, *ids):
        return Record(n, item, tuple(Quote(version, p, lines[p - 1]) for p in ids), True)

    towns = ("水门镇", "水门镇", "水门镇", "围堤", "车场")
    tracks = ("旧账如何澄清朱圈的含义", "契纸与印记有何关系", "司机能否在末班车后取回补贴")
    terms = tracks[max(0, i - 2)]
    rows = [record(1, Process(question=terms), 1)]
    events = {where: (name, choice, result) for where, name, choice, result in SCENES[i]}
    people = {}
    for n in range(1, 7):
        participants = ()
        if n in events:
            name, choice, result = events[n]
            participants = (name,)
            actor, action = _event(n, name, choice, result)
            person = people.setdefault(name, n)
            rows.extend(
                [record(n, actor.model_copy(update={"person": person}), n), record(n, action, n)]
            )
        rows.append(
            record(n, Scene(narrator="旁观", participants=participants, occasion=towns[i]), n)
        )
    # The initial path intentionally omits a transition, which remains in the full text.
    path = (1, 3, 4, 5, 6)
    for pos, n in enumerate(path, 1):
        member = Member(
            process=1,
            position=pos,
            scene=n,
            event=n if n in events else None,
            skipped=span(lines, 2) if n == 3 else None,
            result=lines[n - 1] if n == 6 else None,
        )
        rows.append(record(n, member, n))
    rows.extend(
        (
            record(1, Link(left=1, right=6, relation="echo"), 1, 6),
            record(2, Link(left=3, right=5, relation="before"), 3, 5),
            record(
                1,
                Description(
                    target="process", object_id=1, search=terms, voice="记叙", revision="1"
                ),
                6,
            ),
        )
    )
    return Result(
        version,
        grant.fingerprint,
        (Group(source.selection.bounds, tuple(rows)),),
        (),
        (),
        (),
        Audit(people, (), (), ()),
    )


def issue(stack, adapters, source, use, *, extra=()):
    builder, publisher, _ = adapters
    full = source.selection.bounds
    terms = dict.fromkeys([*use.needed(), (Action.RETAIN, None), (Action.PARSE, None), *extra])
    grant = replace(
        source.selection.grant,
        project=use.project,
        purpose=use.purpose,
        name=uuid4().hex,
        rules=tuple(Rule(a, full, r) for a, r in terms),
    )
    if use.mode is not Action.SEARCH:  # G04 publishes the search edition with its process result.
        source.prepared.publish(builder, publisher, grant)
    stack.callback(publisher.revoke, grant)
    return grant


@contextmanager
def collection(path, gateway, *, unsectioned=(), indices=range(5)):
    with (
        sample_checks(path, lambda case: (gateway,), indices, unsectioned=unsectioned) as env,
        ExitStack() as stack,
    ):
        sources = env.sources
        versions = {s.ref.version: s for s in sources}
        titles = [s.prepared.edition.catalog.work_id for s in sources]
        expected = ["水门", "水门", "水门", "潮契", "末班车"]
        assert titles == [expected[i] for i in indices] and len(versions) == len(indices)
        for s in sources:
            stack.callback(env.publisher.revoke, s.selection.grant)
            stack.callback(env.publisher.revoke, env.grants[s.ref.version])
        search = Use(env.use.subject, "三作检索", "summary", Action.SEARCH)
        store = stack.enter_context(sandbox(search.subject, search.project, lambda: NOW))
        service = store[2]
        query = partial(database, "query")
        publication = Publication(query, service)
        recipe = Recipe("C02.1", "C01.1", ("自拟证据",), "G15.1")
        build = partial(
            publish, store=store, encoder=env.encoder, lexicon=env.index.lexicon, recipe=recipe
        )
        selections = []
        originals = {}
        releases = {}
        for i, s in zip(indices, sources, strict=True):
            grant = issue(stack, store, s, search, extra=((Action.EMBED, None),))
            lines = tuple(sample("自拟", i)[-1].decode().splitlines())
            originals[s.ref.version] = lines
            data = annotated(s, grant, lines, i)
            if i == 3:
                (group,) = data.groups
                incomplete = replace(
                    group,
                    records=tuple(
                        r
                        for r in group.records
                        if not (isinstance(r.data, Scene) and r.number == 3)
                    ),
                )
                with pytest.raises(RightsError, match="scene_gap_or_overlap"):
                    build(s.prepared, grant, replace(data, groups=(incomplete,)))
                assert publication.current(search, grant) is None
            ready = build(s.prepared, grant, data)
            assert any("补查跳读段" in gap.reasons for gap in ready.gaps)
            assert publication.current(search, grant) == ready
            releases[s.ref.version] = ready
            selection = Selection(grant, s.selection.bounds)
            selections.append(Source(selection, ("都市",) if i == 4 else ("市井",)))
        scorer = stack.enter_context(Reranker())

        def access(ident, anonymous, token):
            authorized = Access(anonymous, token, search, tuple(selections), genres=("市井",))
            engine = retriever(
                service,
                env.encoder,
                lambda q: authorized if q == ident else None,
                lexicon=env.index.lexicon,
            )
            return Observed(engine.index, engine.evidence, engine.publication, engine.access)

        yield SimpleNamespace(
            checks=env,
            search=search,
            access=access,
            scorer=scorer,
            versions=versions,
            originals=originals,
            releases=releases,
        )
