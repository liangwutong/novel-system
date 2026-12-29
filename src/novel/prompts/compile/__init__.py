"""Compile a single role's service instruction and task message, with no dispatch."""

from dataclasses import replace

from novel.core.material import Request
from novel.core.rights import Action, Receiver, Use
from novel.prompts import RoundKey, Route, load_registry
from novel.prompts.routes import independent

from .materials import arrange, position, prepare_reading, present, visible
from .model import Block, Budget, Compiled, CompileError, External, Fit, Usage, require
from .render import measure

__all__ = ["Block", "Budget", "Compiled", "CompileError", "External", "Usage", "compile_prompt"]


def compile_prompt(
    request: Request,
    key: RoundKey,
    blocks: tuple[Block, ...],
    *,
    receiver: Receiver,
    purpose: str,
    cutoff: int,
    moment: int,
    external: External | None = None,
    addons: tuple[str, ...] = (),
    focus: str | None = None,
    tools: tuple[str, ...] = (),
    budget: Budget | None = None,
    approved: str | None = None,
    output_format: str = "",
    route: Route | None = None,
    reviewer_provider: str | None = None,
) -> Compiled:
    """Bind only visible, in-scope materials. The gateway must check the actual send."""
    if budget is None:
        budget = Budget()
    require(
        type(request) is Request
        and type(key) is RoundKey
        and type(receiver) is Receiver
        and type(blocks) is tuple
        and present(purpose)
        and position(cutoff)
        and position(moment)
        and type(budget) is Budget
        and (budget.counter is None or callable(budget.counter))
        and type(output_format) is str,
        "invalid_request",
    )
    registry = load_registry(key)
    example = (
        type(external) is External
        and type(external.use) is Use
        and external.use.mode is Action.EXAMPLE
    )

    def resolve(with_example):
        return registry.for_request(
            request, key, addons=addons, external=with_example, focus=focus, route=route
        )

    template = resolve(example)
    require(
        receiver.role == key.card and receiver.provider == template.route.provider, "wrong_receiver"
    )
    if example:
        review_key = RoundKey("W01")
        reviewer = (
            registry.rounds[review_key].route.provider
            if reviewer_provider is None
            else reviewer_provider
        )
        require(
            external.use.reviewer.provider == reviewer
            and independent(review_key, receiver.provider, reviewer),
            "wrong_reviewer",
        )
    spec = registry.rounds[key]
    require(
        type(tools) is tuple
        and all(type(t) is str and t in spec.actions for t in tools)
        and len(tools) == len(set(tools)),
        "disabled_tool",
    )
    available = visible(request, key, blocks, purpose, cutoff, moment)
    local = available
    original = None
    secondary = 0
    reading = prepare_reading(request, key, receiver, purpose, external)

    # Refit the visible book blocks after every external change. This gives the
    # same result as recompiling the trimmed reading at approval and dispatch.
    while True:
        items = arrange(registry, template, local, reading, external, tools)
        try:
            system, user, usage = measure(template, items, budget, output_format)
            if original is None:
                original, initial = items, usage.input_tokens
            if usage.fits:
                result = Compiled(
                    template,
                    system,
                    user,
                    items,
                    reading,
                    tools,
                    usage,
                    receiver,
                    purpose,
                    cutoff,
                    moment,
                    request.fingerprint,
                    output_format,
                    Fit.count(blocks, available, original, items, initial, secondary),
                )
                if approved is not None:
                    require(
                        type(approved) is str and approved == result.fingerprint, "stale_approval"
                    )
                return result
        except UnicodeError:
            raise CompileError("encoding") from None

        summary = next((b for b in reversed(local) if b.trim == "summary"), None)
        if summary is not None:
            local = tuple(b for b in local if b != summary)
            continue

        if reading and reading.use.mode is Action.EXAMPLE:
            # Drop the optional writer prompt before giving up a complete approved scene.
            if key.card == "W04" and external.question is not None:
                external = replace(external, question=None)
                local = available
                continue
            # A second source is optional. Keep all ranges belonging to the
            # first one, and bind only those ranges to the resulting receipt.
            first = reading.citations[0].source.owner_id
            selected = tuple(
                s
                for s, c in zip(reading.selections, reading.citations, strict=True)
                if c.source.owner_id == first
            )
            if len(selected) < len(reading.selections):
                secondary = len(reading.selections) - len(selected)
                reading = external.reader.prepare(external.use, selected)
                local = available
                continue
            if spec.external == "allowed" and (
                key.card != "P07" or any(b.slot == "获准变化或阅读材料" for b in local)
            ):
                template = resolve(False)
                reading = None
                local = available
                continue
        old = next((b for b in reversed(local) if b.trim == "old"), None)
        if old is None:
            raise CompileError("split_required", usage)
        local = tuple(b for b in local if b != old)
