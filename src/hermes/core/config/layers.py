"""The effective config: schema defaults, then the user's file, then ``${VAR}`` expansion, then
the administrator's managed overlay, which wins at the leaf.

Every function here is pure: the caller passes the user's tree, the managed tree and the
environment lookup, so a profile's config never reads another profile's environment.
"""

import logging
import re
from collections.abc import Callable, Iterator, Mapping

from hermes.core.config import schema

logger = logging.getLogger(__name__)
Lookup = Callable[[str], "str | None"]

# Named maps where the user's map, when present, replaces the defaults instead of merging into
# them: merging would resurrect entries the user deleted.
_USER_MAP_REPLACES = (("moa", "presets"),)


def merge(base: dict[str, object], over: Mapping[str, object]) -> dict[str, object]:
    """``over`` on top of ``base``: mapping over mapping recurses, ``None`` over a mapping is
    ignored (an empty ``terminal:`` line), anything else replaces."""
    out = dict(base)
    for key, value in over.items():
        below = out.get(key)
        if isinstance(below, dict) and isinstance(value, dict):
            out[key] = merge(below, value)
        elif not (isinstance(below, dict) and value is None):
            out[key] = value
    return out


def _section(tree: Mapping[str, object], key: str) -> dict[str, object]:
    value = tree.get(key)
    if isinstance(value, dict):
        return dict(value)
    if value is not None:
        logger.warning("Ignoring the '%s' section of config.yaml: expected settings, found a value "
                       "of type %s. Run `hermes config edit` to fix it.", key, type(value).__name__)
    return {}


def relocate_max_turns(tree: dict[str, object]) -> dict[str, object]:
    """A root ``max_turns`` (older layout) moves to ``agent.max_turns`` unless that is set."""
    if "agent" not in tree and "max_turns" not in tree:
        return tree
    tree = dict(tree)
    agent = tree["agent"] = _section(tree, "agent")
    if "max_turns" in tree and agent.get("max_turns") is None:
        agent["max_turns"] = tree["max_turns"]
    tree.pop("max_turns", None)
    return tree


def canonical_model(tree: dict[str, object]) -> dict[str, object]:
    """The ``model`` section's canon: root ``provider``/``base_url``/``context_length`` move under
    ``model`` (never overriding), ``api_base`` is ``base_url``, a mapping-valued model id is
    flattened (its provider fills an empty or ``auto`` one), the id key is ``default``
    (``default`` > ``model`` > ``name``), and ``provider`` is text."""
    model_in = tree.get("model")
    provider = model_in.get("provider") if isinstance(model_in, dict) else None
    needs_work = (provider is not None and not isinstance(provider, str)) or (
        isinstance(model_in, dict) and (
            model_in.get("api_base") or model_in.get("model") or model_in.get("name")
            or any(isinstance(model_in.get(k), dict) for k in ("default", "model", "name"))))
    if not needs_work and not any(tree.get(k) for k in ("provider", "base_url", "context_length", "api_base")):
        return tree
    tree = dict(tree)
    model: dict[str, object] = dict(model_in) if isinstance(model_in, dict) else {}
    if model_in and not isinstance(model_in, dict):
        model["default"] = model_in
    tree["model"] = model
    for key in ("default", "model", "name"):
        nested = model.get(key)
        if not isinstance(nested, dict):
            continue
        model[key] = str(nested.get("model") or nested.get("default") or "").strip()
        inner_provider = str(nested.get("provider") or "").strip()
        if inner_provider and str(model.get("provider") or "").strip() in ("", "auto"):
            model["provider"] = inner_provider
        for extra in (k for k in nested if k not in ("model", "default", "provider")):
            logger.warning("config.yaml: unsupported model.%s.%s is discarded when normalizing the "
                           "model ID; move it to model.%s if intended", key, extra, extra)
    for key in ("provider", "base_url", "context_length"):
        if tree.get(key) and not model.get(key):
            model[key] = tree[key]
        tree.pop(key, None)
    if model.get("provider") is not None:
        model["provider"] = str(model["provider"]).strip()
    for alias in (tree.get("api_base"), model.get("api_base")):
        if alias and not model.get("base_url"):
            model["base_url"] = alias
    tree.pop("api_base", None)
    model.pop("api_base", None)
    alias = model.get("model") or model.get("name")
    if not model.get("default") and alias:
        model["default"] = alias
    if model.get("default"):
        model.pop("model", None)
        model.pop("name", None)
    return tree


def canonical(tree: dict[str, object]) -> dict[str, object]:
    """The load/save normalization every reader and writer sees."""
    return canonical_model(relocate_max_turns(tree))


# --- ${VAR} references -------------------------------------------------------------------------

_REF = re.compile(r"\$\{([^}]+)\}")
_SOURCE = re.compile(r"[a-z][a-z0-9_-]*:")


def is_reference(text: str) -> bool:
    """Whether ``text`` is one whole ``${...}`` reference (a value stored elsewhere)."""
    return _REF.fullmatch(text.strip()) is not None


def ref_name(body: str) -> str | None:
    """The environment variable a ``${body}`` reads: ``VAR`` or ``env:VAR``; None for another
    secret source (``vault:x``) or an empty ``env:``."""
    body = body.strip()
    if body.startswith("env:"):
        return body[4:].strip() or None
    return None if _SOURCE.match(body) else body


def _expand_text(text: str, lookup: Lookup) -> str:
    def one(match: re.Match[str]) -> str:
        body = match[1].strip()
        name = ref_name(body)
        if name is None:
            if not body.startswith("env:"):
                logger.warning("Config ref %r uses source %r which is not resolvable in config.yaml — "
                               "external secret sources inject env vars at startup, so reference the "
                               "variable as ${env:NAME} instead", match[0], body.split(":", 1)[0])
            return match[0]
        value = lookup(name)
        if value is None and body.startswith("env:"):
            logger.warning("Config ref %r: %s is not set (check ~/.hermes/.env); keeping the literal placeholder",
                           match[0], name)
        return match[0] if value is None else value

    return _REF.sub(one, text)


def _expand_map(tree: Mapping[str, object], lookup: Lookup) -> dict[str, object]:
    return {k: expand(v, lookup) for k, v in tree.items()}


def expand(value: object, lookup: Lookup) -> object:
    """``value`` with every ``${VAR}`` / ``${env:VAR}`` in its strings replaced by ``lookup``;
    an unset variable or another source stays verbatim. Keys are never expanded."""
    if isinstance(value, str):
        return _expand_text(value, lookup) if "${" in value else value
    if isinstance(value, dict):
        return _expand_map(value, lookup)
    if isinstance(value, list):
        return [expand(v, lookup) for v in value]
    return value


def refs(value: object) -> Iterator[str]:
    """Every environment variable name ``expand`` would read for ``value``."""
    if isinstance(value, str):
        for body in _REF.findall(value):
            name = ref_name(body)
            if name is not None:
                yield name
    elif isinstance(value, dict):
        for v in value.values():
            yield from refs(v)
    elif isinstance(value, list):
        for v in value:
            yield from refs(v)


# --- the pipeline ------------------------------------------------------------------------------


def overlay(tree: dict[str, object], managed: Mapping[str, object], lookup: Lookup) -> dict[str, object]:
    """The managed layer on top: its values expand against ``lookup`` (the process environment,
    so a user's ``${VAR}`` cannot shadow a managed literal) and win at the leaf. A bare managed
    ``model: x`` is ``model.default``; a bare user model is promoted when the managed model is a
    mapping, so a managed ``model.provider`` keeps the user's model."""
    if not managed:
        return tree
    pinned = canonical_model(dict(managed))
    if isinstance(pinned.get("model"), str):
        pinned["model"] = {"default": pinned["model"]}
    if isinstance(tree.get("model"), str) and isinstance(pinned.get("model"), dict):
        tree = {**tree, "model": {"default": tree["model"]}}
    return merge(tree, _expand_map(pinned, lookup))


def user_layer(user: Mapping[str, object]) -> dict[str, object]:
    """Defaults with the user's tree merged on top, before expansion."""
    tree = merge(schema.defaults(), relocate_max_turns(dict(user)))
    for path in _USER_MAP_REPLACES:
        section, key = path
        given = user.get(section)
        current = tree.get(section)
        if isinstance(given, dict) and isinstance(given.get(key), dict) and isinstance(current, dict):
            tree[section] = {**current, key: given[key]}
    return canonical(tree)


def effective(user: Mapping[str, object], *, lookup: Lookup, managed: Mapping[str, object] | None = None,
              managed_lookup: Lookup | None = None) -> dict[str, object]:
    """The config every reader sees."""
    return overlay(_expand_map(user_layer(user), lookup), managed or {}, managed_lookup or lookup)


def get(tree: Mapping[str, object], *keys: str, default: object = None) -> object:
    """``tree[k1][k2]...``, or ``default`` when any step is missing (an explicit ``None`` is returned)."""
    node: object = tree
    for key in keys:
        if not isinstance(node, Mapping) or key not in node:
            return default
        node = node[key]
    return node


def rebase(base: Mapping[str, object], new: Mapping[str, object], current: Mapping[str, object]) -> dict[str, object]:
    """``current`` with the edits that turned ``base`` into ``new`` (a writer's edit of what it
    read) applied, so whatever another writer changed since ``base`` survives; where both changed
    a leaf, ``new`` wins. Mappings merge key by key (a section both writers created holds both
    writers' keys); where the other writer replaced or removed a section, only the leaves this
    writer changed inside it come back."""
    out = {key: value for key, value in current.items() if not (key in base and key not in new)}
    for key, value in new.items():
        old = base.get(key, _ABSENT)
        if isinstance(value, Mapping) and (old is _ABSENT or isinstance(old, Mapping)):
            here = out.get(key)
            prior = old if isinstance(old, Mapping) else {}
            if isinstance(here, Mapping):
                out[key] = rebase(prior, value, here)
            elif old is _ABSENT:
                out[key] = value
            elif edits := rebase(prior, value, {}):
                out[key] = edits
        elif old is _ABSENT or not _same(old, value):
            out[key] = value
    return out


_ABSENT = object()


def _same(a: object, b: object) -> bool:
    return type(a) is type(b) and a == b

