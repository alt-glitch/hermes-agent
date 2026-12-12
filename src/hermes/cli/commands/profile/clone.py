"""`hermes profile create NAME --clone | --clone-from SOURCE | --clone-all`: the command's side of
`hermes.core.profiles.clone`, which builds the clone. Here: the request from the arguments, each
refusal in the old command's words (a missing source as its error, a form not rebuilt as
`NotBuilt`), the description, and what the old command printed about the clone.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.profile.names import Refused, write_meta
from hermes.cli.context import NotBuilt
from hermes.core import home as homes
from hermes.core.profiles import clone as cloning
from hermes.core.profiles import names

if TYPE_CHECKING:
    from collections.abc import Callable

    from hermes.cli.context import Context

_WORDS = {
    cloning.Refusal.UNREADABLE_CONFIG: "a config.yaml this build cannot read",
    cloning.Refusal.SOURCE_LOGINS: "logins and vaults of the source",
    cloning.Refusal.COPIES_LOGINS: "copying logins",
    cloning.Refusal.NEEDS_EFFECTS: "a config.yaml that needs more than a migration",
}


@dataclass(frozen=True, slots=True)
class Source:
    """The clone as prepared, and the source as the old command named it."""

    label: str  # the name typed after --clone-from, else the launch profile's
    prepared: cloning.Prepared


def prepare(ctx: Context, *, copy_logins: Callable[[Path, Path], None]) -> Source:
    """Read the source and decide every refusal, in the old words, before anything is written."""
    from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS

    args, raw = ctx.args, ctx.args.clone_from
    if raw is None:
        source, label = ctx.home, _launch_label(ctx)
    else:
        try:
            profile = names.parse(raw)
        except homes.InvalidProfileName as refused:
            raise Refused(f"Error: {refused}") from None
        source, label = ctx.home.store.home(profile), raw
    request = cloning.CloneRequest(
        source=source, launch=ctx.home, mode=cloning.CloneMode.CLONE_ALL if args.clone_all else cloning.CloneMode.CLONE,
        keep_channels=bool(args.clone_channels), isolated_auth=bool(args.isolated_auth),
        recover_incomplete=raw is not None, copy_logins=copy_logins,
        sync_imports=bool(args.sync_imports), soul=DEFAULT_IDENTITY, seeded_souls=SEEDED_SOULS)
    try:
        return Source(label, cloning.prepare(request, ctx.environ))
    except cloning.CloneRefused as refused:
        if refused.reason is cloning.Refusal.SOURCE_MISSING:
            raise Refused(f"Error: Source profile '{source.profile}' does not exist at {source.path}") from None
        raise _refusal(ctx, refused) from None


def build(staging: Path, ctx: Context, source: Source) -> tuple[bool, bool]:
    """Fill *staging* with the clone. Report whether it took the launch keys and model."""
    from hermes.model.profile_seed import build_clone
    from hermes.services.setup.files import config_comments

    try:
        copied = build_clone(staging, source.prepared, ctx.environ, config_comments)
    except cloning.CloneRefused as refused:
        raise _refusal(ctx, refused) from None
    if ctx.args.description and ctx.args.description.strip():
        write_meta(staging, {"description": ctx.args.description.strip(), "description_auto": False})
    return copied


def _refusal(ctx: Context, refused: cloning.CloneRefused) -> NotBuilt | Refused:
    if refused.reason is cloning.Refusal.SOURCE_CHANGED:
        return Refused("Error: The source profile changed during creation. Try again.")
    if refused.reason is cloning.Refusal.PLUGIN_PATH:
        return Refused("Error: Cannot safely copy the source profile's plugins. Check plugins and plugins.lock.")
    what = "hermes profile create --clone-all" if ctx.args.clone_all else "hermes profile create --clone"
    return NotBuilt(f"{what} ({_WORDS[refused.reason]})")


# --- the announcement ------------------------------------------------------------------------------


def lines(ctx: Context, source: Source, path: Path) -> list[str]:
    """What the old command printed about the clone, between the path and the alias."""
    args, raw = ctx.args, ctx.args.profile_name
    out = [f"Full copy from {source.label} (excluding session history, cron jobs, backups, and snapshots)."
           if args.clone_all else f"Cloned config, .env, SOUL.md, and skills from {source.label}."]
    if not args.clone_all:
        try:
            plugins = sorted(p.name for p in (path / "plugins").iterdir()
                             if p.name.isprintable() and not p.name.startswith(".") and (p.is_symlink() or p.is_dir()))
        except OSError:
            plugins = []
        if plugins:
            out.append(f"Cloned installed plugins too: {', '.join(plugins)}.")
        provider = cloning.memory_provider(source.prepared.config)
        if provider and ((path / provider).is_dir() or (path / f"{provider}.json").is_file()):
            out.append(f"Cloned memory provider config ({provider}) too.")
    if args.sync_imports:
        out.append(f"Import sources carried over — `hermes -p {raw} import-agent --sync` keeps pulling the same "
                   "Claude Code / Codex trees.")
    if not args.clone_channels:
        left = source.prepared.channels_left()
        if left:
            flag = "--clone-all" if args.clone_all else "--clone"
            out += [f"Messaging channels were NOT cloned ({', '.join(left)}): a copied bot token or allowlist "
                    "would make two gateways fight over one bot.",
                    f"  Configure this profile's own bots:  hermes -p {raw} setup   (or the dashboard Messaging page)",
                    f"  To copy the source's channels anyway:  hermes profile create {raw} {flag} --clone-channels"]
        return out
    from hermes.cli.commands import profile as listing

    origin = source.prepared.request.source.path
    shared = listing.shared_credentials(ctx, path, origin)
    if shared:
        out.append(f"⚠ Profile '{raw}' shares its {', '.join(shared)} credential with {source.label}: the bot can "
                   f"only belong to one profile. Give '{raw}' its own bot (hermes -p {raw} setup, or the dashboard "
                   f"Messaging page) or remove the token from '{raw}'; a multiplexed gateway parks the duplicate and "
                   "`hermes gateway migrate --multiplex` refuses until it is gone.")
    return out


def _launch_label(ctx: Context) -> str:
    from hermes.cli.commands import profile as listing

    return listing.active_name(ctx.home)
