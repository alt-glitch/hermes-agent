"""`hermes config set`, `config unset` and `config edit`: change one profile's settings.

Settings go to `config.yaml` through the kernel's `ConfigStore` (a locked read-modify-write that
splices the text, so comments and keys this build does not know survive). Environment settings
and credentials go to `.env`; a literal credential at a config path is saved to `.env` and
`config.yaml` holds its `${NAME}` reference. Every refusal prints one message on stderr and exits 1
before anything is written.
"""

import os
import shutil
import subprocess
import sys
from typing import Any

from hermes.cli.commands.config import placement as paths
from hermes.cli.commands.config.keys import (
    is_env_config_key,
    is_env_setting_key,
    is_secret_key,
    mask_secret,
    maskable,
    nested,
    redact_value,
    split_key,
    validate,
)
from hermes.cli.commands.config.placement import Refused
from hermes.cli.commands.config.read import DIM, RED, YELLOW, Profile, install_root, load
from hermes.cli.context import NotBuilt
from hermes.core.config.secret_refs import other_endpoint_reads
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import FileLock

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.config import ConfigSet, ConfigUnset
    from hermes.core.config.yaml import Document

_SET_USAGE = (
    "Usage: hermes config set [--force] <key> <value>\n\nExamples:\n"
    "  hermes config set model anthropic/claude-sonnet-4\n  hermes config set terminal.backend docker\n"
    "  hermes config set OPENROUTER_API_KEY sk-or-...\n\n"
    "  --force: skip the unknown-key notice for unrecognized keys,\n"
    "           and allow a scalar to replace a whole mapping section\n"
)
_UNSET_USAGE = (
    "Usage: hermes config unset <key>\n\nExamples:\n  hermes config unset model\n"
    "  hermes config unset terminal.backend\n  hermes config unset OPENROUTER_API_KEY\n"
)


def set_value(ctx: Context[ConfigSet]) -> int:
    key, value = ctx.args.key, ctx.args.value
    p = load(ctx)
    if not key or value is None:
        sys.stdout.write(_SET_USAGE)
        return 1
    try:
        _set(p, key, value, force=ctx.args.force)
    except Refused as refused:
        print(refused, file=sys.stderr)
        return 1
    return 0


def set_key(ctx: Context, key: str, value: str) -> None:
    """`hermes config set --force KEY VALUE` for a command that changes one setting itself."""
    _set(load(ctx), key, value, force=True)


def unset_value(ctx: Context[ConfigUnset]) -> int:
    key = ctx.args.key
    p = load(ctx)
    if not key:
        sys.stdout.write(_UNSET_USAGE)
        return 1
    try:
        _unset(p, key)
    except Refused as refused:
        print(refused, file=sys.stderr)
        return 1
    return 0


def _store(p: Profile) -> ConfigStore:
    if p.managed or p.managed_env:
        raise NotBuilt("hermes config set/unset (under an administrator's managed settings)")
    return ConfigStore(p.home.path)


# --- set -----------------------------------------------------------------------------------


def _set(p: Profile, key: str, text: str, *, force: bool) -> None:
    """Each line is printed as soon as it is true, so a refusal still follows the notes before it."""
    store = _store(p)
    if key != key.strip() or not key.strip():
        raise Refused(f"✗ Invalid config key: {key!r} (empty or surrounding whitespace).")
    if "" in split_key(key):
        raise Refused(
            f"✗ Invalid config key: {key!r} — contains an empty path segment (leading, trailing, or doubled '.')."
        )
    if is_env_config_key(key):
        _save_env(store, key.upper(), text, scrub_mirrors=True)
        print(f"✓ Set {key} in {store.env_path}")
        return
    if is_env_setting_key(key):
        _save_env(store, key.upper(), text)
        _drop_top_level_copies(store, key)
        print(f"✓ Set {key.upper()} in {store.env_path}")
        return
    typed = split_key(key)
    segs, legacy, note = paths.canonical(typed)
    if segs != typed:
        key = ".".join(segs)
    if note:
        print(note)
    known, suggestion = validate(key)
    if not known and not force and paths.only_extra_prefix(segs, suggestion):
        raise Refused(_unknown_refusal(p, key, suggestion))
    if key == "display.language":
        raise NotBuilt("hermes config set display.language")
    # Resolve indexed providers under the same lock as the write. A concurrent
    # reorder must never redirect a credential to a different row.
    with FileLock.beside(store.config_path):
        user = _readable(store)
        value = paths.coerce(key, segs, text)
        writes = paths.plan_set(user, segs, value, force=force, legacy=legacy, say=print)
        for line in (*_route_secret(store, writes, user).notes, *writes.notes):
            print(line)

        def change(doc: Document) -> None:
            for path in writes.deletes:
                paths.delete(doc, path)
            for path, item in writes.sets:
                doc.set(path, item)

        try:
            store.update(change)
        except ValueError as error:
            raise Refused(f"✗ {error}") from None
    if list(writes.final) != segs:
        key = ".".join(writes.final)
    terminal = paths.terminal_env(writes.final)
    if terminal and writes.final != ("terminal", "cwd"):
        _save_env(store, terminal, paths.env_text(writes.value))
    _touch_skin(p, writes.final, writes.value)
    print(f"✓ Set {key} = {_masked(key, writes.value)} in {store.config_path}")
    for line in writes.after:
        print(line)
    if not known and not force:
        for line in _unknown_notice(p, key, suggestion):
            print(line)


def _readable(store: ConfigStore) -> dict[str, Any]:
    try:
        return schema_copy(store.user())
    except Unreadable as error:
        raise Refused(
            f"✗ Refusing to write {store.config_path}: it could not be read ({error}). "
            "Fix or move the file first, then try again."
        ) from None


def schema_copy(tree: Any) -> Any:
    if isinstance(tree, dict):
        return {k: schema_copy(v) for k, v in tree.items()}
    if isinstance(tree, list):
        return [schema_copy(v) for v in tree]
    return tree


def _route_secret(store: ConfigStore, writes: paths.Writes, user: dict[str, Any]) -> paths.Stored:
    """A literal credential at a path `config set` stores by reference goes to `.env` first."""
    stored = paths.secret_reference(writes.final, writes.value, user)
    if stored.env_name is not None:
        name, value = stored.env_name, str(writes.value).strip()
        owner = nested(user, list(writes.final[:-1]))
        with FileLock.beside(store.env_path):
            if store.env().get(name) != value and other_endpoint_reads(user, name, owner):
                raise Refused(f"✗ Refusing to overwrite {name}. Another endpoint reads that key.")
            _save_env(store, name, value)
        writes.sets[-1] = (writes.sets[-1][0], stored.value)
        writes.value = stored.value
    return stored


def _masked(key: str, value: Any) -> Any:
    """The value as `config set` echoes it: a credential masked, a mapping's credentials masked."""
    text = maskable(value)
    if not text:
        return redact_value(value)
    if is_secret_key(key) and not (text.startswith("${") and text.endswith("}")):
        return mask_secret(text)
    return value


def _unknown_refusal(p: Profile, key: str, suggestion: str | None) -> str:
    lines = [p.paint(f"✗ '{key}' is not a recognized config key — nothing was written.", RED)]
    if suggestion:
        lines.append(p.paint(f"  Did you mean: {suggestion}", YELLOW))
    lines.append(p.paint("  (Custom top-level keys are supported; use --force to write this path anyway.)", DIM))
    return "\n".join(lines)


def _unknown_notice(p: Profile, key: str, suggestion: str | None) -> list[str]:
    lines = [
        p.paint(f"⚠ '{key}' is not a recognized config key — it was saved anyway, but Hermes may not read it.", YELLOW)
    ]
    if suggestion:
        lines.append(p.paint(f"  Did you mean: {suggestion}", YELLOW))
    if len(split_key(key)) == 1:
        lines.append(
            p.paint(
                "  (Custom top-level keys are supported and bridged to the environment for "
                "skills/external tools. Use --force to skip this notice.)",
                DIM,
            )
        )
    else:
        lines.append(p.paint("  (Use --force to skip this notice.)", DIM))
    return lines


def _touch_skin(p: Profile, path: tuple[str, ...], value: Any) -> None:
    """A running UI notices a skin change by the skin file's mtime, so setting the same name again
    still applies it now."""
    if path == ("display", "skin") and isinstance(value, str) and value:
        skin = p.home.path / "skins" / f"{value}.yaml"
        if skin.exists():
            skin.touch()


# --- .env ----------------------------------------------------------------------------------


def _save_env(store: ConfigStore, name: str, value: str, *, scrub_mirrors: bool = False) -> None:
    paths.check_env_name(name)
    old = store.env().get(name)
    store.update_env(lambda env: env.set(name, value))
    if scrub_mirrors and value and old and old != value:
        store.update(lambda doc: paths.replace_mirrors(doc, old, value))


def _drop_top_level_copies(store: ConfigStore, key: str) -> bool:
    """An environment setting lives in `.env` only: a top-level config.yaml copy (as typed or upper
    case) would make two readers disagree."""
    stale = [name for name in dict.fromkeys((key, key.upper())) if name in store.user()]
    if stale:
        store.update(lambda doc: [doc.delete((name,)) for name in stale])
    return bool(stale)


# --- unset ---------------------------------------------------------------------------------


def _unset(p: Profile, key: str) -> None:
    store = _store(p)
    if is_env_config_key(key) or is_env_setting_key(key):
        name = key.upper()  # removing a denied name is allowed: only writing one is refused
        old = store.env().get(name) if store.env_path.exists() else None
        removed = store.update_env(lambda env: env.delete(name)) if store.env_path.exists() else False
        if is_env_config_key(key):
            touched: list[str] = []
            if old:
                store.update(lambda doc: touched.extend(paths.replace_mirrors(doc, old, None)))
            removed = removed or bool(touched)
        else:
            removed = _drop_top_level_copies(store, key) or removed
        if not removed:
            raise Refused(f"Config key not set: {key}")
        print(f"✓ Unset {key} from {store.env_path}")
        return
    user = _readable(store)
    typed = split_key(key)
    segs, legacy, note = paths.canonical(typed)
    if segs != typed:
        key = ".".join(segs)
    if note:
        print(note.replace("saved as", "resolved as"))
    targets = [t for t in (paths.locate(user, segs), paths.locate(user, split_key(legacy)) if legacy else None) if t]
    terminal = paths.terminal_env(tuple(segs))
    env_removed = False
    if terminal and tuple(segs) != ("terminal", "cwd") and store.env_path.exists():
        env_removed = store.update_env(lambda env: env.delete(terminal))
    if not targets and not env_removed:
        raise Refused(f"Config key not set: {key}")
    if targets:
        store.update(lambda doc: [paths.delete(doc, target) for target in targets])
    print(f"✓ Unset {key} from {store.config_path}")


# --- edit ----------------------------------------------------------------------------------


def edit(ctx: Context) -> int:
    config = ctx.home.path / "config.yaml"
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        template = install_root() / "cli-config.yaml.example"
        if not template.exists():
            raise NotBuilt("hermes config edit (without cli-config.yaml.example beside the install)")
        shutil.copy2(template, config)
        os.chmod(config, 0o600)
        print(f"Created {config}")
    candidates = (
        ["notepad", "code", "vim", "vi", "nano"]
        if sys.platform == "win32"
        else ["nano", "vim", "vi", "code", "notepad"]
    )
    editor = (
        ctx.environ.get("EDITOR")
        or ctx.environ.get("VISUAL")
        or next((name for name in candidates if shutil.which(name, path=ctx.environ.get("PATH"))), None)
    )
    if not editor:
        print(f"No editor found. Config file is at:\n  {config}")
        return 0
    print(f"Opening {config} in {editor}...", flush=True)
    subprocess.run([editor, str(config)], check=False, env=dict(ctx.environ))
    return 0
