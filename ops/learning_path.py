"""Connect a verified edition, local retrieval and separately authorized L05/L06 readers."""

import os
from collections.abc import Mapping
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from functools import partial

from novel.core.rights import Action, Grant, Use
from novel.core.rights.policy import require
from novel.library.evidence import Evidence
from novel.library.index import Index, Lexicon
from novel.library.ingest import Prepared
from novel.library.processes import Result
from novel.library.publish import Builder, Publication, Recipe, Release
from novel.library.retrieve import Access, Retriever, Source
from ops.library import database as offline_database

_DEFAULT = Lexicon(())


def _connect(database):
    if database is None:
        require(os.environ.get("NOVEL_EXECUTION") == "offline", "library_database_required")
        return offline_database
    return database


def publish(
    prepared: Prepared,
    grant: Grant,
    result: Result,
    *,
    store,
    encoder,
    recipe: Recipe,
    expected: str | None = None,
    lexicon: Lexicon = _DEFAULT,
    database=None,
) -> Release:
    """Publish the exact G03 grant and edition, then switch the head by compare-and-swap."""
    require(
        prepared.version == result.version == grant.catalog and result.stamp == grant.fingerprint,
        "wrong_edition",
    )
    database = _connect(database)
    stage, approve, library = store
    use = Use(grant.subject, grant.project, grant.purpose, Action.SEARCH)
    prepared.publish(stage, approve, grant)
    builder = Builder(Index(partial(database, "stage"), library, encoder, lexicon))
    ready = builder.stage(use, grant, prepared=prepared, result=result, recipe=recipe)
    return Publication(partial(database, "publish"), library).activate(
        use, grant, ready.batch, expected=expected
    )


def catalog_access(permit: Access | None, prepared: Mapping[str, Prepared]) -> Access | None:
    """Enrich an existing approval, never grant access or infer the requesting story's genre."""
    if permit is None:
        return None

    def bind(source):
        edition = prepared.get(source.selection.grant.catalog)
        if edition is None:
            return source
        checked = Source.from_prepared(source.selection, edition)
        # Keep ProjectSource and its original search identity, including local editorial tags.
        return source if source.genres else replace(source, genres=checked.genres)

    return replace(permit, sources=tuple(bind(source) for source in permit.sources))


def retriever(
    library, encoder, access, *, lexicon: Lexicon = _DEFAULT, database=None, prepared=None
) -> Retriever:
    """Recheck per approved packet hash. G07 must apply catalog_access to the same approval."""
    query = partial(_connect(database), "query")

    def current(identity):
        return catalog_access(access(identity), prepared)

    return Retriever(
        Index(query, library, encoder, lexicon),
        Evidence(query, library),
        Publication(query, library),
        access if prepared is None else current,
    )


@contextmanager
def local_reads(db, raw, index, *, access):
    """Use the local cross-encoder for both initial gathering and subsequent searches."""
    from novel.library.read import from_library
    from ops.encoder import Reranker

    with Reranker() as rank:
        yield from_library(db, raw, index, rank, access=access)


@contextmanager
def formal_reads(scope, db, raw, *, access, prepared, now, lexicon=_DEFAULT):
    """Bind one W01 question to its published editions, local models and G07 ledger."""
    from hashlib import sha256

    from novel.library.read import Admission
    from novel.library.retrieve.model import approved, decode
    from ops.encoder import Encoder
    from ops.library import formal

    _, anonymous, token = decode(raw)
    key = sha256(raw).hexdigest()

    def admission(identity):
        item = access(identity) if identity == key else None
        require(type(item) is Admission, "unapproved_question")
        approved(item.access, anonymous, token)
        return replace(item, access=catalog_access(item.access, prepared))

    pinned = admission(key)
    require(
        db.identity.subject == pinned.access.use.subject
        and db.identity.book_id == "learning_" + anonymous,
        "learning_scope",
    )

    def current(identity):
        checked = admission(identity)
        require(checked == pinned, "changed_admission")
        return checked

    with formal.queries(scope, pinned.access, now) as (library, database), Encoder() as encoder:
        index = retriever(
            library,
            encoder,
            lambda identity: current(identity).access,
            database=database,
            lexicon=lexicon,
        )
        with local_reads(db, raw, index, access=current) as reads:
            yield reads


@contextmanager
def writer_selector(
    config,
    accounting,
    *,
    scope,
    access,
    prepared,
    display,
    lexicon=_DEFAULT,
    permit=None,
    replay=None,
    probe=False,
):
    """Supply WriterStudy.selector for the lifetime of one serial run.

    access(hash) returns the reserved Admission. display(hash, use) supplies
    independent L05 selections for this anonymous project, including requery
    ranges. The book supplies W04 and comparison rights separately.
    """
    from novel.bootstrap.database import book_database
    from novel.library.retrieve.model import decode
    from novel.workflow.lease import LeaseService
    from ops.library import formal

    runtime = accounting.ledger.runtime
    now = runtime.clock.utc_now

    def open_question(stack, raw):
        question, anonymous, _ = decode(raw)
        require(question.需读范围.粒度 in ("对话", "场景"), "selection_scope")
        alias = "learning_" + anonymous
        db = stack.enter_context(book_database(config, alias))
        reads = stack.enter_context(
            formal_reads(scope, db, raw, access=access, prepared=prepared, now=now, lexicon=lexicon)
        )
        library, _ = stack.enter_context(formal.query(scope, alias, now))
        return selection_workbook(
            config,
            LeaseService(db, runtime),
            accounting,
            reads,
            library=library,
            display=display,
            permit=permit,
            replay=replay,
            probe=probe,
            scene_only=True,
        )

    # One active question per sequential writer. A restart reopens the same
    # anonymous ledger, including the selected pages and dispatch receipts.
    with ExitStack() as stack:
        current = None

        def select(raw):
            nonlocal current
            if current is None or current.reads.raw != raw:
                stack.close()
                current = None
                current = open_question(stack, raw)
            return current

        yield select


def selection_workbook(
    config,
    service,
    accounting,
    reads,
    *,
    library,
    display,
    permit=None,
    replay=None,
    probe=False,
    scene_only=False,
    focus=None,
    contrast=None,
    net=64000,
    budget=None,
):
    """Open one G07 query in an anonymous L05/L06 workspace. No grant issuance."""
    from novel.core.material import RecordRef
    from novel.core.rights import Reader, Selection, authorize
    from novel.gateway.dispatch.authority import Authority
    from novel.prompts import RoundKey, load_registry
    from ops.story_baseline import RECEIVER

    identity = reads.identity
    alias = "learning_" + reads.permit.anonymous
    require(
        service.book == alias
        and service.db is reads.ledger.db
        and service.db.identity.subject == config.subject,
        "learning_scope",
    )

    def bind(card):
        endpoint = replace(RECEIVER, role=card)
        use = Use(config.subject, alias, "summary", Action.DISPLAY, endpoint)
        choices = display(identity, use)
        require(type(choices) is tuple and choices, "missing_display")
        grants = {}
        reader = (
            library if type(library) is Reader else library.reader(use, choices, subranges=True)
        )
        require(reader.subject == config.subject and reader.project == alias, "learning_scope")
        for item in choices:
            require(
                type(item) is Selection
                and any(
                    s.selection.grant.catalog == item.grant.catalog
                    and s.selection.grant.evidence == item.grant.evidence
                    and s.selection.bounds.covers(item.bounds)
                    for s in reads.permit.sources
                )
                and grants.setdefault(item.grant.catalog, item.grant) == item.grant,
                "outside_selection",
            )
            authorize(item.grant, use, item.bounds, reader.now())
        reader.authority.require_active(tuple(grants.values()))

        kinds = ("选例",) if card == "L05" else ("连读", "停读")

        def lookup(req, block, who, purpose):
            if (
                req.book_id != alias
                or req.run_id != "L05"
                or who != endpoint
                or purpose != "summary"
            ):
                return None
            ref = block.source
            if (
                block.scope == "anonymous"
                and isinstance(ref, RecordRef)
                and ref.book_id == alias
                and ref.local_id == req.task_id
                and ref.category in kinds
            ) or (
                isinstance(ref, RoundKey)
                and ref.card == card
                and (
                    block.scope in ("tools", "repair")
                    or (
                        card == "L06"
                        and block.scope == "question"
                        and block.text
                        == load_registry()
                        .resolve(ref, focus=focus if ref.mode in ("batch", "merge") else None)
                        .task_question
                    )
                )
            ):
                return identity
            return None

        def grant(key, ref):
            if key == identity and ref.request == identity:
                return grants.get(ref.version)
            return None

        return endpoint, Authority(lookup, reader), grant

    receivers, authorities, displays = {}, {}, {}
    for card in ("L05",) if scene_only else ("L05", "L06"):
        receivers[card], authorities[card], displays[card] = bind(card)
    return workbook(
        config,
        service,
        accounting,
        reads,
        receivers=receivers,
        authorities=authorities,
        display=displays,
        contrast=contrast,
        focus=focus,
        net=net,
        budget=budget,
        permit=permit,
        replay=replay,
        probe=probe,
        scene_only=scene_only,
    )


@contextmanager
def history(db, store, authority):
    """H01 builds both search lanes from the same authorized view."""
    from novel.memory.search import Search
    from ops.encoder import Encoder

    with Encoder() as worker, closing(Search(db, store, authority, worker)) as search:
        yield search


def roles(receiver, *, focus=None):
    """Independent L05/L06 bindings. A query, read and terminal decision use distinct schemas."""
    from novel.gateway.schema import ReplySchema
    from novel.library.prefix.protocol import First, Follow
    from novel.library.reading.protocol import Batch, Merge
    from novel.library.selection.protocol import Chosen, Empty, Expand, Search, Stop
    from novel.prompts import RoundKey
    from ops.story_gateway import Role

    if receiver.role == "L05":
        require(focus is None, "selection_scope")
        gather = RoundKey("L05", "gather")
        commands = {"查范例": Search, "扩读原作": Expand}
        for tools in ((), ("查范例",), ("扩读原作",), tuple(commands)):
            schema = ReplySchema(gather, (Stop, *(commands[t] for t in tools)) if tools else Stop)
            yield Role(schema, "summary", receiver, tools=tools)
        final = ReplySchema(RoundKey("L05", "select"), (Chosen, Empty), selector="结论")
        yield Role(final, "summary", receiver)
    else:
        require(receiver.role == "L06", "reading_scope")
        for mode, model in (
            ("batch", Batch),
            ("merge", Merge),
            ("stop", First),
            ("contrast", Follow),
        ):
            schema = ReplySchema(RoundKey("L06", mode), model)
            yield Role(
                schema, "summary", receiver, focus=focus if mode in ("batch", "merge") else None
            )


def workbook(
    config,
    service,
    accounting,
    reads,
    *,
    receivers,
    authorities,
    display,
    contrast=None,
    focus=None,
    net=64000,
    budget=None,
    permit=None,
    replay=None,
    probe=False,
    scene_only=False,
):
    """Bind L05 alone for a writer scene, or L05 and L06 for continuous reading."""
    from novel.library.reading import Reading
    from novel.library.selection import Selector
    from ops.story_gateway import assemble

    require(
        type(probe) is bool
        and type(scene_only) is bool
        and reads.ledger.db is service.db
        and service.book == "learning_" + reads.permit.anonymous,
        "learning_scope",
    )
    stories = {}
    for card in ("L05",) if scene_only else ("L05", "L06"):
        endpoint = receivers[card]
        require(endpoint.role == card, "wrong_receiver")
        jobs = tuple(roles(endpoint, focus=focus if card == "L06" else None))
        stories[card] = assemble(
            config, service, authorities[card], accounting, jobs, permit=permit, replay=replay
        )
    pick = stories["L05"]
    selector = Selector(
        pick.gateway,
        reads,
        receivers["L05"],
        display["L05"],
        contrast=contrast,
        profile=pick.profiles["L05"],
    )
    reader = (
        selector
        if scene_only
        else Reading(
            stories["L06"].gateway,
            selector,
            receivers["L06"],
            display["L06"],
            budget=budget,
            net=net,
            profile=stories["L06"].profiles["L06"],
        )
    )
    selector.initialize()
    # Batch, merge and prefix reading share one physical probe, never a grant.
    for card, story in stories.items():
        distinct = {p.mode: p for p in story.profiles[card]}
        for profile in distinct.values():
            story.probe(profile, send=probe)
    return reader
