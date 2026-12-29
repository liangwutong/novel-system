"""One assembly boundary for replay and separately authorized operation."""

from dataclasses import replace

from novel.core.runtime import Scope
from novel.gateway.dispatch import DispatchError, Gateway
from novel.prompts.routes import archived, current_plan

from .transport import transport_for


def replay_gateway(
    config,
    service,
    authority,
    *,
    replay,
    approval=None,
    accounting=None,
    registry=None,
    writer_gateway=None,
):
    if (
        config.space != "replay"
        or not config.gateway.replay
        or (not archived() and config.model_plan != current_plan())
        or service.runtime.scope != Scope(config.space, config.subject, config.fingerprint)
        or (authority.reader and authority.reader.subject != config.subject)
    ):
        raise DispatchError("wrong_scope")
    if getattr(replay, "runtime", None) is not service.runtime:
        raise DispatchError("replay_boundary")
    return Gateway(
        config.gateway,
        service,
        authority,
        transport_for(config, replay=replay),
        config.budget_fen,
        approval=approval,
        accounting=accounting,
        registry=registry,
        writer_gateway=writer_gateway,
    )


def _live_accounting(config, service, accounting, grant):
    """Bind the exact tariff, keeping the one project ledger, window and outstanding holds."""
    from novel.gateway.budget import DeepSeekWindow
    from novel.gateway.profiles.live import Grant

    if (
        config.space != "live"
        or not config.gateway.outbound
        or archived()
        or current_plan() != config.model_plan
        or service.runtime.scope != Scope(config.space, config.subject, config.fingerprint)
    ):
        raise DispatchError("wrong_scope")
    if (
        config.catalog_db != config.workspace / "db/catalog.sqlite3"
        or accounting is None
        or accounting.ledger.db.path != config.catalog_db
        or accounting.ledger.runtime is not service.runtime
    ):
        raise DispatchError("live_catalog")
    if type(grant) is not Grant or grant.profile.account != "deepseek-live":
        raise DispatchError("grant_denied")
    window = accounting.flash_window
    if (
        not isinstance(window, DeepSeekWindow)
        or config.budget_fen > window.limit_fen
        or grant.expires != window.end
    ):
        raise DispatchError("accounting_scope")
    policy = accounting.policy_for(grant.profile.route)
    if policy != grant.policy:
        raise DispatchError("accounting_scope")
    return replace(accounting, policies=(policy,))


def live_gateway(
    config,
    service,
    authority,
    *,
    registry,
    grant,
    active,
    accounting,
    approval=None,
    writer_gateway=None,
):
    """Bind an explicitly approved role, a metered account and the actual book service."""
    accounting = _live_accounting(config, service, accounting, grant)
    transport = transport_for(config, grant=grant, active=active)
    if authority.reader and authority.reader.subject != config.subject:
        raise DispatchError("wrong_scope")
    return Gateway(
        config.gateway,
        service,
        authority,
        transport,
        config.budget_fen,
        registry=registry,
        writer_gateway=writer_gateway,
        approval=approval,
        accounting=accounting,
    )


class Gateways:
    """Book-scoped wiring. Exact profiles only. No provider substitution or fallback."""

    def __init__(self, bindings):
        from novel.gateway.profiles.registry import Profile

        pairs = tuple(bindings)
        if not pairs:
            raise DispatchError("missing_profile")
        first = pairs[0][1]
        self.service = first.service
        self.authority = first.authority
        self.committer = first.committer
        self.registry = first.registry
        self.config = first.config
        self.approval = first.approval
        self.writer_gateway = None
        self._routes = {}
        for profile, gateway in pairs:
            if (
                type(profile) is not Profile
                or type(gateway) is not Gateway
                or gateway.service is not self.service
                or gateway.config != first.config
                or gateway.approval is not first.approval
                or gateway.registry is not self.registry
                or self.registry is None
                or gateway.authority is not self.authority
                or profile.scope != self.service.runtime.scope
                or profile.book_id != self.service.book
                or profile in self._routes
                or gateway.accounting is None
                or gateway.accounting.ledger is not first.accounting.ledger
                or not gateway.accepts_account(profile)
            ):
                raise DispatchError("profile_binding")
            self._routes[profile] = gateway

    def _pick(self, key, profile):
        target = self._routes.get(profile)
        if not target or profile.key != key:
            raise DispatchError("unbound_profile")
        return target

    def route_for(self, key, profile):
        return self._pick(key, profile).route_for(key, profile)

    def billing(self, key, profile):
        return self._pick(key, profile).billing(key, profile)

    def prepare(self, job):
        return self._pick(job.schema.key, job.profile).prepare(job)

    def prepare_target(self, job):
        return self._pick(job.schema.key, job.profile).prepare_target(job)

    def dispatch(self, job, lease, **kwargs):
        return self._pick(job.schema.key, job.profile).dispatch(job, lease, **kwargs)

    def repair(self, job, lease, **kwargs):
        return self._pick(job.schema.key, job.profile).repair(job, lease, **kwargs)

    def finish_resolution_pair(self, job, expected, claim, *, recompose=False, isolate=False):
        return self._pick(job.schema.key, job.profile).finish_resolution_pair(
            job, expected, claim, recompose=recompose, isolate=isolate
        )

    def verify_trial_stops(self, job, expected):
        return self._pick(job.schema.key, job.profile).verify_trial_stops(job, expected)

    def finish_length(self, job, expected, claim):
        return self._pick(job.schema.key, job.profile).finish_length(job, expected, claim)

    def recover_read(self, job, expected, claim):
        return self._pick(job.schema.key, job.profile).recover_read(job, expected, claim)

    def reread(self, job, lease, **kwargs):
        return self._pick(job.schema.key, job.profile).reread(job, lease, **kwargs)
