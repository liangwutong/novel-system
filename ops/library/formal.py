"""Current local C01 deployment only. No model sessions, test stores or automatic setup."""

import os
from contextlib import ExitStack, contextmanager
from functools import partial

from novel.bootstrap import config as startup
from novel.core.rights import Action
from novel.core.rights.policy import label, require
from novel.library.rights import Builder, Library, Publisher
from ops import library


def config():
    """Bind a separate materials profile to the same live UID with zero model budget."""
    if os.environ.get("NOVEL_EXECUTION") != "live":
        raise PermissionError("formal_identity")
    root = startup._project_root()
    cfg = startup.load_config(
        root / ".local/deploy/library-live.toml",
        base=root / ".local/flash/deployment.toml",
        environ={},
    )
    if (
        cfg.space != "live"
        or cfg.gateway.purposes
        or cfg.gateway.endpoints
        or cfg.budget_fen
        or "local_read" not in cfg.library.purposes
    ):
        raise PermissionError("formal_profile")
    return cfg


def target(cfg):
    # The database identifier comes only from the live space and authenticated UID.
    name = cfg.library.database
    if name != f"novel_live_{os.geteuid()}":
        raise PermissionError("formal_identity")
    private = startup._project_root() / ".local/deploy" / name
    return private, name, name.replace("_", "-") + "-originals", name + "_"


class _Reader(Library):
    """Keep the local deployment's additional purpose limits above individual grants."""

    def _scope(self, use):
        super()._scope(use)
        if use.mode in (Action.ANNOTATE, Action.COMPARE):
            require(use.mode.value in config().library.purposes, "library_purpose")


@contextmanager
def _bound(scope, project, now, *, publish):
    cfg = config()
    label(project)
    if scope != cfg.library or (publish and not {"annotate", "compare"}.issubset(scope.purposes)):
        raise PermissionError("formal_scope")
    if os.environ.get("AWS_EC2_METADATA_DISABLED") != "true" or any(
        os.environ.get(k) != "/dev/null"
        for k in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "BOTO_CONFIG")
    ):
        raise PermissionError("isolate_local_clients")
    private, name, bucket, prefix = target(cfg)
    roles = library.ROLES if publish else ("query",)
    with ExitStack() as stack:

        def database(role):
            if role not in roles or config().library != scope:
                raise PermissionError("formal_scope")
            auth = library._credentials(private, role)
            return library._database(name, prefix + role, auth["password"])

        def wire(role):
            auth = library._credentials(private, role)
            s3 = library._client(auth)
            stack.callback(s3.close)
            return partial(database, role), s3, bucket, cfg.subject, project, now

        reader = _Reader(*wire("query"))
        try:
            if publish:
                yield (
                    (Builder(partial(database, "stage")), Publisher(*wire("publish")), reader),
                    database,
                )
            else:
                yield reader, database
        finally:
            roles = ()


def publication(scope, project, now):
    """Provide the three role-bound C01 adapters plus the matching G04 database factory."""
    return _bound(scope, project, now, publish=True)


def query(scope, project, now):
    """Load only query credentials, including when the retriever makes a later request."""
    return _bound(scope, project, now, publish=False)


class _Queries:
    """Delegate to already opened C01 readers. Never borrow another book's project."""

    def __init__(self, bindings, now):
        self._bindings = bindings
        self._now = now

    def resolve(self, catalog, permit, revision, use, bounds):
        key = catalog, permit, revision
        require(key in self._bindings, "outside_selection")
        source, expected, reader = self._bindings[key]
        require(use == expected, "wrong_permit")
        proof = reader.resolve(catalog, permit, revision, use, bounds)
        require(proof.selection.grant == source, "wrong_permit")
        return proof

    def reader(self, use, selections, *, subranges=False):
        require(selections, "empty_request")
        grant = selections[0].grant
        key = grant.catalog, grant.name, grant.revision
        require(key in self._bindings, "outside_selection")
        expected, approved, reader = self._bindings[key]
        require(use == approved and all(s.grant == expected for s in selections), "wrong_permit")
        return reader.reader(use, selections, subranges=subranges)

    def prepare(self, use, selections):
        return self.reader(use, selections).prepare(use, selections)


@contextmanager
def queries(scope, access, now):
    """One query role per approved annotation project in this same formal database."""
    with ExitStack() as stack:
        readers = {}
        bindings = {}
        require(access.sources, "empty_request")
        for source in access.sources:
            grant = source.selection.grant
            use = access.use_for(grant)
            if use.project not in readers:
                readers[use.project], database = stack.enter_context(query(scope, use.project, now))
            key = grant.catalog, grant.name, grant.revision
            entry = (grant, use, readers[use.project])
            require(bindings.setdefault(key, entry) == entry, "ambiguous_permit")
        yield _Queries(bindings, now), database
