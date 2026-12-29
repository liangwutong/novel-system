"""Bind replay assertions to the selected model, template and route."""

import hashlib
from dataclasses import replace

from . import require


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _resolve_observed(key, parts, focus, registry, *, reasoning=None):
    from novel.prompts import RoundKey, routes

    require(not routes.archived() and routes.current_plan() == "deepseek", "非当前正式模型环境")
    # Older receipts omitted the selector and always used the default. Rebuild
    # only this choice from evidence. Registry.resolve still checks routes.allows,
    # and Template.digest binds the full route, including format and token limits.
    route = None
    if reasoning is not None:
        require(key == RoundKey("W04", "trial"), "非试写岗位不能更改思考配置")
        route = replace(registry.rounds[key].route, reasoning=reasoning)
    template = registry.resolve(
        key,
        route=route,
        focus=focus,
        external="L08" in parts,
        addons=tuple(p for p in parts if p.startswith("S")),
    )
    if "B04" in parts:
        template = registry.format_retry(template, reason="structure")
    return template


def _reference(route):
    from novel.prompts import routes

    return {routes.PRO: routes.PRO_REFERENCE, routes.FLASH: routes.REFERENCE}[route.model]


def observe_template(template):
    """Bind a real, selected round. A caller cannot certify an archive by relabelling a file."""
    from novel.prompts import RoundKey, load_registry, routes

    key = template.key
    variant = {"reasoning": template.route.reasoning} if key == RoundKey("W04", "trial") else {}
    require(
        template
        == _resolve_observed(key, template.parts, template.focus, load_registry(key), **variant),
        "非现行模板或岗位配置",
    )
    return dict(
        card=key.card,
        mode=key.mode,
        revision=key.revision,
        parts=list(template.parts),
        focus=template.focus,
        provider=template.route.provider,
        model=template.route.model,
        reference=_reference(template.route),
        template=template.digest,
        stream=routes.streaming(key),
        **variant,
    )
