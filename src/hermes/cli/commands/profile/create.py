"""`hermes profile create NAME`: a fresh profile, built in a hidden staging directory and published
with one rename (`ProfileStore.create`), then announced as the old command announced it.

A fresh profile gets the home layout, the launch profile's model block (stamped with the current
config version), its provider keys (its `.env` without the messaging-channel lines), a placeholder
`.env` when there is nothing to copy, the default SOUL.md, the bundled skills (only the essential
ones with `--no-skills`), its description, and a `~/.local/bin` wrapper. Logins are shared: nothing
is copied, so the profile reads the default profile's `auth.json`.

The clones (`--clone`, `--clone-from`, `--clone-all`) are built by `profile.clone` and announced
here. Forms not built yet raise `NotBuilt` before anything is written: a copy of `auth.json`, voice
sections or a named endpoint carried with the model, a running gateway that would create it
instead, plugins of the launch profile, and homes a plugin runs elsewhere.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.profile import channels as channels
from hermes.cli.commands.profile import names as names
from hermes.cli.context import NotBuilt
from hermes.core import home as homes

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context

# Made by create, at the umask.
LAYOUT = ("memories", "sessions", "skills", "skins", "logs", "plans", "workspace", "cron", "home")
PLACEHOLDER_ENV = ("# Per-profile secrets for this Hermes profile.\n"
                   "# API keys and tokens set here override the shell environment.\n"
                   "# Behavioral settings belong in config.yaml, not here.\n")
_NO_SKILLS_NOTE = ("This profile opted out of bundled-skill seeding (`hermes profile create --no-skills`).\n"
                   "Delete this file to re-enable sync on the next `hermes update`.\n")


@dataclass
class _Made:
    """What the build did, for the announcement."""

    path: Path
    env_copied: bool = False
    skills: Any = None  # the sync's SyncResult, None when seeding failed
    warnings: list[str] = field(default_factory=list)
    cloned: list[str] | None = None  # a clone's lines in place of the skills lines


def create_profile(ctx: Context) -> int:
    args, store = ctx.args, ctx.home.store
    try:
        profile = _refuse(ctx)
    except names.Refused as refused:
        return refused.report()
    _not_built_anywhere(ctx)
    if args.clone or args.clone_from is not None or args.clone_all:
        return _create_clone(ctx, profile)
    _not_built_forms(ctx)
    launch = ctx.home
    seed = _model_seed(launch.path) if not args.no_credentials else None
    try:
        made = _Made(store.home(profile).path)
        store.create(profile, lambda staging: _build(staging, ctx, seed, made))
    except (homes.ProfileExists, OSError, ValueError) as error:
        return names.Refused(f"Error: {error}").report()
    _announce(ctx, profile, made)
    return 0


def _create_clone(ctx: Context, profile: homes.ProfileId) -> int:
    from hermes.agent.prompt import DEFAULT_IDENTITY
    from hermes.cli.commands.profile import clone as clone

    store = ctx.home.store
    made = _Made(store.home(profile).path)
    taken = (homes.ProfileState.LIVE, homes.ProfileState.DELETE_INCOMPLETE, homes.ProfileState.SHELL)
    try:
        source = None
        if store.state(profile) not in taken:  # a taken name is refused first, by the publish
            source = clone.resolve_source(ctx)
            clone.check(ctx, source)

        def build(staging: Path) -> None:
            assert source is not None
            made.env_copied = clone.build(staging, ctx, source, LAYOUT, DEFAULT_IDENTITY)

        store.create(profile, build)
    except names.Refused as refused:
        return refused.report()
    except (homes.ProfileExists, OSError, ValueError) as error:
        return names.Refused(f"Error: {error}").report()
    assert source is not None
    made.cloned = clone.lines(ctx, source, made.path)
    _announce(ctx, profile, made)
    return 0


def _refuse(ctx: Context) -> homes.ProfileId:
    """The old refusals, in the old order. Returns the name to create."""
    args, store = ctx.args, ctx.home.store
    cloned = bool(args.clone or args.clone_from is not None or args.clone_all)
    if args.clone_from is not None and not args.clone_from.strip():
        raise names.Refused("Error: profile name cannot be empty")
    if cloned and args.no_credentials:
        raise names.Refused("Error: --no-credentials cannot be combined with --clone / --clone-from / --clone-all "
                            "(a clone copies the source's keys); create without cloning instead.", stderr=True)
    if args.no_skills and cloned:
        raise names.Refused("Error: --no-skills is mutually exclusive with --clone / --clone-from / --clone-all "
                            "(cloning explicitly copies skills from the source profile).")
    if args.sync_imports and not (args.clone or args.clone_from is not None or args.clone_all):
        raise names.Refused("Error: --sync-imports requires --clone or --clone-from (there is no import manifest "
                            "to carry over without a source profile).")
    if args.clone_channels and not cloned:
        raise names.Refused("Error: --clone-channels only applies to a clone (--clone, --clone-from or --clone-all).")
    try:
        profile = names.parse(args.profile_name)
    except homes.InvalidProfileName as refused:
        raise names.Refused(f"Error: {refused}") from None
    if profile.is_default:
        raise names.Refused("Error: Cannot create a profile named 'default' — it is the built-in profile (~/.hermes).")
    if store.state(profile) is homes.ProfileState.RETIRED_SHELL and _lock_held(store.home(profile).path):
        raise names.Refused(f"Error: Cannot create profile '{profile}': a running gateway still owns "
                            f"{store.home(profile).path}")
    return profile


def _not_built_anywhere(ctx: Context) -> None:
    """What no create builds yet, fresh or cloned; checked before anything is written."""
    from hermes.cli.commands import profile as listing

    launch, root, environ = ctx.home.path, ctx.home.root, ctx.environ
    if environ.get("HERMES_TUI_GATEWAY_URL", "").strip():
        raise NotBuilt("hermes profile create (through the gateway serving this terminal)")
    if listing.gateway_pid(launch) is not None or listing.gateway_pid(root) is not None:
        raise NotBuilt("hermes profile create (with a running gateway)")
    if (root / "profiles_run_elsewhere").exists():
        raise NotBuilt("hermes profile create (plugins of the launch profile)")


def _not_built_forms(ctx: Context) -> None:
    """Fresh-profile forms whose outcome depends on parts not rebuilt; checked before anything is written."""
    launch, root = ctx.home.path, ctx.home.root
    if _has_entries(launch / "plugins"):
        raise NotBuilt("hermes profile create (plugins of the launch profile)")
    if not ctx.args.no_credentials:
        auth_home = launch if (launch / "auth.json").exists() else root
        if (auth_home / "auth.json").exists() and (ctx.args.isolated_auth or not _same(auth_home, root)):
            raise NotBuilt("hermes profile create (copying logins)")
        tree = _launch_tree(launch)
        if any(tree.get(k) for k in ("stt", "tts", "voice")):
            raise NotBuilt("hermes profile create (voice settings)")
        model = tree.get("model")
        if isinstance(model, dict) and model.get("provider") and ("providers" in tree or "custom_providers" in tree):
            raise NotBuilt("hermes profile create (a model on a named endpoint)")


def _has_entries(folder: Path) -> bool:
    try:
        return any(os.scandir(folder))
    except OSError:
        return False


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _lock_held(home: Path) -> bool:
    from hermes.cli.commands import profile as listing

    return (home / "gateway.lock").exists() and listing.lock_held(home / "gateway.lock")


def _launch_tree(launch: Path) -> Mapping[str, Any]:
    from hermes.core.config import yaml

    try:
        return yaml.parse((launch / "config.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def _model_seed(launch: Path) -> dict[str, Any] | None:
    """The launch profile's model block as written, or None when it has none."""
    model = _launch_tree(launch).get("model")
    return {"model": model} if model else None


# --- the build, inside the staging directory ----------------------------------------------------


def _build(staging: Path, ctx: Context, seed: dict[str, Any] | None, made: _Made) -> None:
    args, launch = ctx.args, ctx.home.path
    for part in LAYOUT:
        (staging / part).mkdir(parents=True, exist_ok=True)
    if seed is not None:
        _write_config(staging / "config.yaml", seed)
    made.env_copied = not args.no_credentials and _copy_env(launch / ".env", staging / ".env")
    if not made.env_copied:
        write_private(staging / ".env", PLACEHOLDER_ENV)
    from hermes.agent.prompt import DEFAULT_IDENTITY

    (staging / "SOUL.md").write_text(DEFAULT_IDENTITY, encoding="utf-8")
    if args.no_skills:
        (staging / ".no-bundled-skills").write_text(_NO_SKILLS_NOTE, encoding="utf-8")
    if args.description and args.description.strip():
        names.write_meta(staging, {"description": args.description.strip(), "description_auto": False})
    made.skills = _seed_skills(staging, ctx.environ, made)
    if seed is not None:  # the old create reached the home skeleton only by loading the seeded config
        names.initialize_home(staging)


def _write_config(path: Path, seed: dict[str, Any]) -> None:
    """The seed, migrated to the current schema (which stamps `_config_version`)."""
    from hermes.core.config import migrations, schema, yaml

    migrated = migrations.migrate(seed, migrations.Context(defaults=schema.defaults(), home_label=str(path.parent)))
    if migrated.effects or migrated.refusal:
        raise NotBuilt("hermes profile create (a launch model that needs migrating)")
    write_private(path, yaml.render(migrated.doc))


def write_private(path: Path, text: str) -> None:
    write_private_bytes(path, text.encode("utf-8"))


def write_private_bytes(path: Path, data: bytes) -> None:
    """*data* in *path*, owner-only when it is created (an existing file keeps its mode)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _copy_env(source: Path, target: Path) -> bool:
    """The launch `.env` without its messaging-channel lines, when it assigns anything."""
    from hermes.core.config.env import EnvFile

    try:
        raw = source.read_bytes()
    except OSError:
        return False
    if not any(a.value is not None for a in EnvFile.parse(raw).assignments):
        return False
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(channels.strip_env(raw))
    return True


def _seed_skills(staging: Path, environ: Mapping[str, str], made: _Made) -> Any:
    from hermes.tools.knowledge.skills import ensure_bundled

    # The repo's skills/ beside src/ (sync's own default looks one level too deep), unless a wrapper names one.
    override = environ.get("HERMES_BUNDLED_SKILLS", "").strip()
    bundled = Path(override) if override else Path(__file__).resolve().parents[5] / "skills"
    try:
        return ensure_bundled(homes.Home.at(staging), bundled_dir=bundled, environ=environ)
    except OSError as error:
        made.warnings.append(f"bundled skills: {error}")
        return None


# --- the announcement ------------------------------------------------------------------------------


def _announce(ctx: Context, profile: homes.ProfileId, made: _Made) -> None:
    args, environ = ctx.args, ctx.environ
    raw = args.profile_name
    out = [f"\nProfile '{raw}' created at {made.path}"]
    if made.cloned is not None:
        out += made.cloned
    elif args.no_skills:
        out.append("No bundled skills seeded (--no-skills). Delete .no-bundled-skills in the profile to opt back in.")
    elif made.skills is not None:
        out.append(f"{len(made.skills.copied)} bundled skills synced.")
    else:
        out.append(f"⚠ Skills could not be seeded. Run `{raw} update` to retry.")
    if not args.no_alias:
        out += _alias_lines(ctx, profile)
    if made.env_copied:
        out.append(f"Copied API keys from '{_launch_label(ctx.home)}' (bot tokens and allowlists left out).")
    hint = " (--isolated-auth copies them)" if not args.isolated_auth and not args.no_credentials else ""
    out.append(f"Logins and subscriptions are shared with the default profile{hint}.")
    out += [f"⚠ {w}" for w in made.warnings]
    shown = _display(made.path, environ)
    out += ["\nNext steps:", f"  {raw} setup              Configure API keys and model",
            f"  {raw} chat               Start chatting", f"  {raw} gateway start      Start the messaging gateway"]
    if made.env_copied or made.cloned is not None:
        out += [f"\n  Edit {shown}/.env for different API keys", f"  Edit {shown}/SOUL.md for different personality"]
    else:
        out += [f"\n  ⚠ This profile has no API keys yet. Run '{raw} setup' first,",
                "    or it will inherit keys from your shell environment.",
                f"  Edit {shown}/SOUL.md to customize personality"]
    sys.stdout.write("\n".join(out) + "\n\n")


def _alias_lines(ctx: Context, profile: homes.ProfileId) -> list[str]:
    raw, environ = ctx.args.profile_name, ctx.environ
    collision = names.alias_collision(raw, ctx.home, environ)
    if collision:
        return [f"\n⚠ Cannot create alias '{raw}' — {collision}",
                f"  Choose a custom alias:  hermes profile alias {raw} --name <custom>",
                f"  Or access via flag:     hermes -p {raw} chat"]
    lines: list[str] = []
    path = names.write_wrapper(profile.name, profile.name, environ)
    if path is not None:
        lines.append(f"Wrapper created: {path}")
        if not names.wrapper_dir_on_path(environ):
            lines += [f"\n⚠ {names.wrapper_dir(environ)} is not in your PATH.",
                      "  Add to your shell config (~/.bashrc or ~/.zshrc):", '    export PATH="$HOME/.local/bin:$PATH"']
    return lines


def _launch_label(home: homes.Home) -> str:
    from hermes.cli.commands import profile as listing

    return listing.active_name(home)


def _display(path: Path, environ: Mapping[str, str]) -> str:
    from hermes.core import paths

    account = paths.user_home(environ) or os.path.expanduser("~")
    try:
        return "~/" + path.relative_to(account).as_posix()
    except ValueError:
        return str(path)
