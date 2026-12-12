"""Where a `config set`/`unset` lands in the user's config tree, and what it stores there.

A key is a list of segments (`split_key`). Against an existing mapping the longest literal dotted
key wins (`models.grok-4.6.ctx` reads the `grok-4.6` entry); creating a mapping beside a dotted
sibling it would shadow (`grok-4` next to `grok-4.5`) is refused. Lists are indexed, never grown.
"""

import json
import re
from dataclasses import dataclass, field
from functools import cache
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.config.keys import DISPLAY_KEYS, MISSING, nested, split_key, validate
from hermes.core.config import schema
from hermes.core.config.env import NAME, write_denied
from hermes.core.config.secret_refs import endpoint_key_env, provider_key_env

if TYPE_CHECKING:
    from collections.abc import Callable

    from hermes.core.config.yaml import Document

Path = tuple[str, ...]

# Roots the defaults leave out whose readers still fix their shape.
_CONTAINERS = {
    "custom_providers": "list",
    "providers": "mapping",
    "model.aliases": "mapping",
    "model_aliases": "mapping",
    "plugins.enabled": "list",
    "plugins.disabled": "list",
    "model_catalog.excluded_providers": "list",
}
# List slots whose readers take a bare name as a one-item list.
_ONE_ITEM_LISTS = frozenset({"agent.disabled_toolsets", "skills.disabled"})
_TERMINAL_KEYS = frozenset(
    {
        "backend",
        "modal_mode",
        "degraded_mode",
        "cwd",
        "temp_dir",
        "timeout",
        "lifetime_seconds",
        "docker_image",
        "docker_forward_env",
        "modal_image",
        "daytona_image",
        "vercel_runtime",
        "vercel_image",
        "ssh_host",
        "ssh_user",
        "ssh_port",
        "ssh_key",
        "container_cpu",
        "container_memory",
        "container_disk",
        "container_persistent",
        "docker_volumes",
        "docker_env",
        "docker_mount_cwd_to_workspace",
        "docker_network",
        "docker_extra_args",
        "docker_shm_size",
        "docker_run_as_host_user",
        "docker_snap_compat",
        "docker_persist_across_processes",
        "docker_shared_container_key",
        "docker_orphan_reaper",
        "sandbox_dir",
        "persistent_shell",
        "home_mode",
    }
)


class Refused(Exception):
    """The write is refused; the message says why. Nothing was written."""


def canonical(segs: list[str]) -> tuple[list[str], str | None, str | None]:
    """The path the runtime reads, the legacy `gateway.platforms` spelling typed (to clear it as
    well), and the note saying the key moved."""
    legacy, note = None, None
    if len(segs) >= 3 and segs[:2] == ["gateway", "platforms"]:
        legacy, segs = ".".join(segs), segs[1:]
        note = (
            f"  (note: the top-level platforms.{segs[1]} block outranks gateway.platforms — saved as {'.'.join(segs)})"
        )
    if len(segs) == 3 and segs[0] == "platforms" and segs[2] in DISPLAY_KEYS:
        segs = ["display", "platforms", segs[1], segs[2]]
        note = f"  (note: per-platform display setting — saved as {'.'.join(segs)})"
    return segs, legacy, note


def only_extra_prefix(segs: list[str], suggestion: str | None) -> bool:
    """The suggestion is the key minus a leading prefix (`gateway.discord.x` -> `discord.x`): then the
    key is surely a typo, not a setting the schema does not list."""
    if not suggestion:
        return False
    wanted = split_key(suggestion)
    return len(wanted) < len(segs) and segs[-len(wanted) :] == wanted and validate(suggestion)[0]


# --- the value -----------------------------------------------------------------------------


def _structured(text: str) -> bool:
    """Text that encodes a YAML/JSON list or mapping; a leading `-` alone (`-5`, `--flag`) is not."""
    if text.lstrip()[:1] in ("[", "{"):
        return True
    if "\n" not in text:
        return False
    for line in text.splitlines():
        item = line.strip()
        head, sep, _rest = item.partition(": ")
        if item == "-" or item.startswith("- ") or (sep and head and " " not in head and not head.startswith("#")):
            return True
        if item.endswith(":") and item[:-1] and " " not in item[:-1]:
            return True
    return False


def coerce(key: str, segs: list[str], text: str) -> Any:
    """What the text means at this path: a YAML/JSON list or mapping literal parsed, else the
    schema's reading of the text."""
    path = tuple(segs)
    if _structured(text) and (schema.kind(path) not in (schema.Kind.TEXT, schema.Kind.STR) or path == ("model",)):
        import textwrap

        from hermes.core.config.yaml import YamlError, parse

        try:
            parsed = parse("value:\n" + textwrap.indent(text, "  ", lambda _line: True)).get("value")
        except YamlError as error:
            cause = error.__cause__
            detail = str(getattr(cause, "problem", None) or error).splitlines()[0]
            raise Refused(
                f"✗ Value for '{key}' looks like a list/mapping but is not valid YAML/JSON "
                f"({detail}) — nothing was written.\n"
                "  Fix the literal, or quote it (e.g. \"'[text'\") to store a plain string."
            ) from None
        if isinstance(parsed, (list, dict)):
            return parsed
        return text
    return schema.parse_value(path, text)


@dataclass(slots=True)
class Writes:
    sets: list[tuple[Path, Any]] = field(default_factory=list)
    deletes: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    after: list[str] = field(default_factory=list)  # printed after the "✓ Set" line
    final: Path = ()
    value: Any = None


def plan_set(
    user: dict[str, Any], segs: list[str], value: Any, *, force: bool, legacy: str | None, say: Callable[[str], None]
) -> Writes:
    """The edits a `config set` makes, after its guards; *say* prints each note as it is decided."""
    writes = Writes()
    model = user.get("model")
    if segs[0].lower() == "model" and len(segs) > 1 and isinstance(model, str) and model:
        writes.sets.append((("model",), {"default": model}))
        user["model"] = {"default": model}
    segs = _guard_section(segs, value, user, force, say)
    value = _guard_container(segs, value, user, force)
    if segs[0].lower() == "model" and len(segs) == 2 and segs[1].lower() == "provider":
        _guard_route(user, ("model",), user.get("model"), value, writes)
    if len(segs) == 3 and segs[0].lower() == "auxiliary" and segs[2].lower() == "provider":
        block = nested(user, segs[:2])
        _guard_route(user, tuple(segs[:2]), block if block is not MISSING else None, value, writes)
    path = resolve(user, segs)
    if legacy is not None:
        shadow = locate(user, split_key(legacy))
        if shadow is not None:
            writes.deletes.append(shadow)
            writes.notes.append(f"  (removed the shadowed {legacy} duplicate)")
    if path == ("api_base",):
        from hermes.cli.context import NotBuilt

        raise NotBuilt("hermes config set api_base")
    if path == ("model", "api_base") and value is not None:
        path = ("model", "base_url")
        writes.notes.append("  (note: 'api_base' is an alias — saved as model.base_url)")
    writes.sets.append((path, value))
    writes.final, writes.value = path, value
    return writes


def _guard_section(
    segs: list[str], value: Any, user: dict[str, Any], force: bool, say: Callable[[str], None]
) -> list[str]:
    """A one-segment key over a mapping section: bare `model` means `model.default`; any other
    section is replaced only with `--force`."""
    key = segs[0] if len(segs) == 1 else None
    existing = user.get(key) if key is not None else None
    kind = "mapping" if isinstance(value, dict) else "list"
    if (
        key == "model"
        and not force
        and (isinstance(value, list) or (isinstance(value, dict) and isinstance(existing, dict)))
    ):
        raise Refused(
            f"✗ Cannot set 'model' to a {kind} — the bare 'model' shorthand takes a model id, and a "
            "container value has no slot there.\n  Set the section's keys individually instead:\n"
            "    hermes config set model.provider <provider>\n    hermes config set model.default <model-id>\n"
            "  Or replace the whole section deliberately:\n"
            "    hermes config set --force model '{provider: <provider>, default: <model-id>}'"
        )
    if key is None or not isinstance(existing, dict):
        return segs
    if key == "model":
        if force:
            what = f"the given {kind}" if isinstance(value, (dict, list)) else "a scalar"
            say(f"⚠ Replacing entire 'model' section with {what} (discarding {len(existing)} existing sub-key(s))")
            return segs
        say(f"✓ Redirecting bare 'model' to 'model.default' (preserving {len(existing)} existing model sub-key(s))")
        return ["model", "default"]
    if force:
        return segs
    sub = [k for k in existing if isinstance(k, str)]
    lines = [f"✗ Cannot set '{key}' to a scalar — '{key}' is a configuration section with {len(sub)} sub-key(s)."]
    if sub:
        lines.append(f"  Sub-keys: {', '.join(sub[:8])}")
        if len(sub) > 8:
            lines.append(f"  ... and {len(sub) - 8} more")
    lines += [
        "  Use a dotted path to set a specific leaf key:",
        f"    hermes config set {key}.<sub-key> <value>",
        "  Or use --force to replace the entire section:",
        f"    hermes config set --force {key} {value!r}",
    ]
    raise Refused("\n".join(lines))


def _guard_container(segs: list[str], value: Any, user: dict[str, Any], force: bool) -> Any:
    """Never store a scalar where every reader wants a list or a mapping."""
    key = ".".join(segs)
    node = _schema_node(tuple(segs))
    if len(segs) == 1 and isinstance(node, dict):
        node = None
    existing = nested(user, segs)
    expected = None
    for candidate in (node, _CONTAINERS.get(key), existing):
        if isinstance(candidate, dict) or candidate == "mapping":
            expected = "mapping"
            break
        if isinstance(candidate, list) or candidate == "list":
            expected = "list"
            break
    if expected is None:
        return value
    if expected == "list" and isinstance(value, str) and key in _ONE_ITEM_LISTS:
        return [value]
    if isinstance(value, list if expected == "list" else dict) or (expected == "mapping" and force):
        return value
    got = "string" if isinstance(value, str) else type(value).__name__
    literal = "[item, ...]" if expected == "list" else "{key: value}"
    raise Refused(
        f"✗ Cannot set '{key}': it must be a {expected}, got a {got} — nothing was written.\n"
        f"  Pass a YAML/JSON literal, e.g.:\n    hermes config set {key} '{literal}'\n"
        "  or edit config.yaml directly."
    )


_AUX_KEYS = ("api_key", "key_env", "api_key_env")


def _guard_route(user: dict[str, Any], prefix: Path, block: Any, value: Any, writes: Writes) -> None:
    """Re-pointing a block at another provider drops the route the previous one left (`base_url`,
    `api_mode`): the runtime sends the new provider's credential wherever `base_url` says (main
    #113719, #40862; #141832 for `auxiliary.<task>`, whose old key pointers go too). A base_url the
    new provider owns is kept; one of unknown ownership (a proxy, a LAN host) is kept with a warning."""
    if not isinstance(block, dict):
        return
    raw_old = str(block.get("provider") or "").strip()
    new = str(value or "").strip()
    if raw_old.lower() == new.lower():
        return
    base_url = str(block.get("base_url") or "").strip()
    owned = _owns_route(new, base_url, user) if base_url else False
    route = {k: block[k] for k in ("base_url", "api_mode") if block.get(k) not in (None, "")}
    popped = route if owned is False else {}
    dropped: list[str] = []
    if prefix[0] == "auxiliary" and owned is not None and not (base_url and owned):
        fields = _AUX_KEYS[1:] if not popped and raw_old.lower() in ("", "auto") else _AUX_KEYS
        dropped = [k for k in fields if block.get(k) not in (None, "")]
    for key in (*popped, *dropped):
        writes.deletes.append((*prefix, key))
    where, old = ".".join(prefix), raw_old or "the previous provider"
    if popped or dropped:
        cleared = [f"{where}.{k} ({_safe(v)})" for k, v in popped.items()] + [f"{where}.{k}" for k in dropped]
        writes.after.append(f"  Cleared {', '.join(cleared)} — that route belonged to {old}, not {new}. {new}'s "
                            "endpoint resolves automatically; "
                            f"set {where}.base_url again if you meant a custom endpoint.")
    elif owned is None:
        writes.after.append(f"⚠ {where}.base_url ({_safe(base_url)}) was set under {old} and still applies to {new} — "
                            f"requests go there. If it is not {new}'s endpoint: `hermes config unset {where}.base_url` "
                            f"(and {where}.api_mode).")


def _owns_route(provider: str, base_url: str, user: dict[str, Any]) -> bool | None:
    """Whether *base_url* is *provider*'s own endpoint (main's `provider_owns_route`): True for bare
    custom/local (the URL is the route), a user entry's endpoint, or the provider table's host; False
    when the host is another known provider's; None for an unknown host."""
    from urllib.parse import urlsplit

    from hermes.model import providers

    def host(url: str) -> str:
        try:
            return (urlsplit(url if "://" in url else f"//{url}").hostname or "").lower()
        except ValueError:
            return ""

    where, name = host(base_url), provider.lower()
    if not where:
        return None
    if name in ("custom", "local"):
        return True
    own_raw = user.get("providers")
    own = own_raw if isinstance(own_raw, dict) else {}
    entry_raw = own.get(name)
    entry = entry_raw if isinstance(entry_raw, dict) else None
    if entry is None and isinstance(user.get("custom_providers"), list):
        entry = next((e for e in user["custom_providers"] if isinstance(e, dict)
                      and str(e.get("name") or "").strip().lower() == name), None)
    if entry is not None and (entry.get("base_url") or entry.get("api_url")):
        return host(str(entry.get("base_url") or entry.get("api_url"))) == where
    rows = {row.id: row for row in providers()}
    row = rows.get(name)
    if row is not None and row.base_url and host(row.base_url) == where:
        return True
    if row is None and entry is None:
        return True
    inferred = next((pid for pid, r in rows.items() if r.base_url and host(r.base_url) == where), None)
    return None if inferred is None else inferred == name


def _safe(value: Any) -> str:
    from hermes.core.redact import Mode, Redactor

    return str(Redactor().redact(str(value), Mode(force=True, urls=True)))


@cache
def _schema_tree() -> dict[str, Any]:
    return schema.defaults()


def _schema_node(path: Path) -> Any:
    node: Any = _schema_tree()
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


# --- paths in the tree ---------------------------------------------------------------------


def _literal(container: dict[str, Any], parts: list[str]) -> tuple[str, int] | None:
    return next(((".".join(parts[:n]), n) for n in range(len(parts), 0, -1) if ".".join(parts[:n]) in container), None)


def resolve(tree: Any, segs: list[str]) -> Path:
    """The path a write of *segs* takes through *tree*."""
    path: list[str] = []
    i, node = 0, tree
    while i < len(segs):
        rest = segs[i:]
        if isinstance(node, list):
            if rest[0].isdigit() and int(rest[0]) >= len(node):
                raise Refused(
                    f"✗ Cannot set {'.'.join(segs)!r}: the list has no item {rest[0]} "
                    "(a list is indexed, never grown) — nothing was written."
                )
            if not rest[0].isdigit():
                raise Refused(
                    f"✗ Cannot navigate into list at key {'.'.join(segs)!r}: segment {rest[0]!r} is not a numeric index"
                )
            path.append(rest[0])
            node, i = node[int(rest[0])], i + 1
            continue
        match = _literal(node, rest) if isinstance(node, dict) else None
        if match is not None:
            path.append(match[0])
            node, i = node[match[0]], i + match[1]
            continue
        if isinstance(node, dict) and len(rest) > 1:
            shadow = next((k for k in node if isinstance(k, str) and k.startswith(rest[0] + ".")), None)
            if shadow is not None:
                escaped = shadow.replace(".", "\\.")
                raise Refused(
                    f"✗ Refusing to create nested key {rest[0]!r} in {'.'.join(segs)!r}: the mapping "
                    f"already contains a literal key {shadow!r} that contains a dot. If you meant that "
                    f"key, escape its dots with a backslash (e.g. {escaped})."
                )
        path += rest
        break
    return tuple(path)


def locate(tree: Any, segs: list[str]) -> Path | None:
    """The path of an existing value, or None."""
    path: list[str] = []
    i, node = 0, tree
    while i < len(segs):
        rest = segs[i:]
        if isinstance(node, list) and rest[0].isdigit() and int(rest[0]) < len(node):
            path.append(rest[0])
            node, i = node[int(rest[0])], i + 1
        elif isinstance(node, dict) and (match := _literal(node, rest)) is not None:
            path.append(match[0])
            node, i = node[match[0]], i + match[1]
        else:
            return None
    return tuple(path)


def delete(doc: Document, path: Path) -> None:
    """Remove *path*, then every mapping above it the removal left empty."""
    doc.delete(path)
    for end in range(len(path) - 1, 0, -1):
        parent = doc.get(path[:end])
        if parent != {}:
            break
        doc.delete(path[:end])


def replace_mirrors(doc: Document, old: str, new: str | None) -> list[str]:
    """config.yaml credential fields that hold the value `.env` just replaced: given the new value
    (or removed); the paths touched."""
    touched: list[str] = []
    data = doc.data
    blocks: list[tuple[Path, Any, tuple[str, ...]]] = [
        (("model",), data.get("model"), ("api_key", "api")),
        (("delegation",), data.get("delegation"), ("api_key",)),
    ]
    for section, fields in (("auxiliary", ("api_key",)), ("providers", ("api_key",))):
        value = data.get(section)
        if isinstance(value, dict):
            blocks += [((section, str(k)), v, fields) for k, v in value.items()]
    for section in ("custom_providers", "fallback_providers"):
        rows = data.get(section)
        if isinstance(rows, list):
            blocks += [((section, str(i)), row, ("api_key",)) for i, row in enumerate(rows)]
    for base, block, fields in blocks:
        if not isinstance(block, dict):
            continue
        for name in fields:
            if block.get(name) == old:
                if new is None:
                    doc.delete((*base, name))
                else:
                    doc.set((*base, name), new)
                touched.append(".".join((*base, name)))
    return touched


# --- secrets and the environment -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stored:
    value: Any
    env_name: str | None
    notes: tuple[str, ...] = ()


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8].upper()


def secret_env_name(path: Path, user: dict[str, Any]) -> str | None:
    """The `.env` name a literal credential at *path* is stored under, or None for a path that
    stores its value as given."""
    if not path or path[-1] != "api_key":
        return None
    head = path[:-1]
    if head == ("model",):
        return "HERMES_MODEL_API_KEY"
    if head == ("delegation",):
        return "HERMES_DELEGATION_API_KEY"
    if len(head) == 2 and head[0] == "auxiliary":
        task = head[1]
        plain = re.fullmatch(r"[a-z0-9_]+", task) is not None
        return f"AUXILIARY_{re.sub(r'[^A-Z0-9_]+', '_', task.upper())}{'' if plain else '_' + _digest(task)}_API_KEY"
    if len(head) == 2 and head[0] == "providers":
        return provider_key_env(head[1])
    if len(head) == 2 and head[0] == "custom_providers":
        entry = nested(user, list(head))
        if not isinstance(entry, dict):
            raise Refused("Select an existing custom provider.")
        url = entry.get("base_url") or entry.get("url") or entry.get("api")
        if url:
            try:
                name = endpoint_key_env(str(url))
            except ValueError:
                raise Refused("Fix the custom provider's URL before setting its key.") from None
            if name != "HERMES_MODEL_API_KEY":
                return name
        return provider_key_env(str(entry.get("name") or "").strip() or f"custom_providers_{head[1]}")
    return None


def secret_reference(path: Path, value: Any, user: dict[str, Any]) -> Stored:
    name = secret_env_name(path, user)
    if name is None or not isinstance(value, str) or not value.strip() or re.fullmatch(r"\$\{[^}]+\}", value.strip()):
        return Stored(value, None)
    reference = f"${{{name}}}"
    return Stored(
        reference, name, (f"  (secret saved to .env as {name}; config.yaml stores the reference {reference})",)
    )


def terminal_env(path: Path) -> str | None:
    """The variable the terminal tools read for a `terminal.*` key."""
    if len(path) != 2 or path[0] != "terminal" or path[1] not in _TERMINAL_KEYS:
        return None
    return "TERMINAL_ENV" if path[1] == "backend" else f"TERMINAL_{path[1].upper()}"


def env_text(value: Any) -> str:
    return json.dumps(value) if isinstance(value, (list, dict)) else str(value)


def check_env_name(name: str) -> None:
    """Names that steer how the next process runs (`PATH`, `LD_PRELOAD`, `EDITOR`) or where Hermes
    lives and what it allows (`HERMES_HOME`, `HERMES_YOLO_MODE`) are never written by Hermes."""
    if not NAME.fullmatch(name):
        raise Refused(f"✗ Invalid environment variable name: {name!r}")
    if write_denied(name):
        raise Refused(
            f"✗ Environment variable {name!r} is on the writer denylist. Names that influence subprocess "
            "execution (LD_PRELOAD, PYTHONPATH, PATH, EDITOR, ...) or Hermes runtime location and security "
            "policy (HERMES_HOME, HERMES_YOLO_MODE, ...) cannot be persisted via the env writer. If you "
            "really need this, edit ~/.hermes/.env directly."
        )
